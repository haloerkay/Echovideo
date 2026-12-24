package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.application.*;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.hook.HookDispatcher;
import com.tianmu.agent.harness.hook.TransformDispatcher;
import com.tianmu.agent.model.ContextPolicy;
import com.tianmu.agent.model.ModelRecovery;
import com.tianmu.agent.model.deepseek.*;
import com.tianmu.agent.preparation.TaskMeaning;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.query.VideoPagePort;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.*;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.tool.*;
import com.tianmu.agent.tool.builtin.*;
import com.tianmu.agent.video.*;
import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.sdk.OpenTelemetrySdk;
import io.opentelemetry.sdk.trace.SdkTracerProvider;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.export.SimpleSpanProcessor;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import io.opentelemetry.sdk.common.CompletableResultCode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.beans.factory.support.StaticListableBeanFactory;

import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class Stage8bCombinedFixesTest {
    @TempDir Path tempDir;

    private final ObjectMapper json = new ObjectMapper().findAndRegisterModules();
    private final AccessScope owner = new AccessScope("tenant", "creator-8b", Set.of(10007L, 10008L, 10010L));
    private final LocalDate businessDate = LocalDate.of(2026, 11, 10);
    private final Instant fixedAt = Instant.parse("2026-11-10T02:00:00Z");

    private String sampleJpegBase64() throws Exception {
        var bytes = new ByteArrayOutputStream();
        javax.imageio.ImageIO.write(new BufferedImage(24, 24, BufferedImage.TYPE_INT_RGB), "jpeg", bytes);
        return Base64.getEncoder().encodeToString(bytes.toByteArray());
    }

    private FeedbackRuntimeProperties fastRuntime(int maxAttempts) {
        return new FeedbackRuntimeProperties(
                90, 60, 30, maxAttempts, 0, 0,
                600, 2, 4, 30, 500, 8192, 32, 3600, 5000, 100, 5, 5, 30, 5, 100);
    }

    // -------------------------------------------------------------------------
    // Package 1: VideoModelClient sampledAtMs prompt, VideoFactsValidator first-frame repair,
    //            and ToolDispatcher preserving INVALID_VIDEO_ANALYSIS over INVALID_EVIDENCE
    // -------------------------------------------------------------------------

    @Test
    void package1PromptIncludesSampledTimestampsValidatorRepairsOnlyZeroedFirstFrameAndToolDispatcherPreservesFailure() throws Exception {
        String jpeg = sampleJpegBase64();
        List<Long> expectedFrames = List.of(13756L, 41268L, 68780L);
        var capturedOpenAiPrompts = new CopyOnWriteArrayList<String>();
        var capturedMiniMaxPrompts = new CopyOnWriteArrayList<String>();
        var mode = new AtomicReference<>("FIRST_FRAME_ZERO");
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/chat/completions", exchange -> {
            try (exchange) {
                var req = json.readTree(exchange.getRequestBody());
                capturedOpenAiPrompts.add(req.path("messages").get(0).path("content").get(0).path("text").asText());
                String content = switch (mode.get()) {
                    case "FIRST_FRAME_ZERO" -> "{\"summary\":\"片头字卡与后续实机画面。\",\"moments\":[{\"atMs\":0,\"observation\":\"片头字幕介绍主题\"},{\"atMs\":41268,\"observation\":\"第二帧实机操作\"},{\"atMs\":68780,\"observation\":\"第三帧总结画面\"}]}";
                    case "SECOND_FRAME_MISMATCH" -> "{\"summary\":\"错帧测试。\",\"moments\":[{\"atMs\":0,\"observation\":\"首帧\"},{\"atMs\":41269,\"observation\":\"第二帧错位\"},{\"atMs\":68780,\"observation\":\"第三帧\"}]}";
                    case "MISSING_FRAME" -> "{\"summary\":\"缺帧测试。\",\"moments\":[{\"atMs\":0,\"observation\":\"首帧\"},{\"atMs\":41268,\"observation\":\"第二帧\"}]}";
                    default -> "{\"summary\":\"越界测试。\",\"moments\":[{\"atMs\":-1,\"observation\":\"负时间戳\"},{\"atMs\":41268,\"observation\":\"第二帧\"},{\"atMs\":68780,\"observation\":\"第三帧\"}]}";
                };
                byte[] resp = json.writeValueAsBytes(Map.of("choices", List.of(Map.of("finish_reason", "stop", "message", Map.of("content", content))),
                        "usage", Map.of("prompt_tokens", 10, "completion_tokens", 10)));
                exchange.sendResponseHeaders(200, resp.length);
                exchange.getResponseBody().write(resp);
            }
        });
        server.createContext("/v1/coding_plan/vlm", exchange -> {
            try (exchange) {
                var req = json.readTree(exchange.getRequestBody());
                capturedMiniMaxPrompts.add(req.path("prompt").asText());
                String content = "{\"summary\":\"拼图概览\",\"moments\":[{\"atMs\":0,\"observation\":\"片头字幕\"},{\"atMs\":41268,\"observation\":\"第二格\"},{\"atMs\":68780,\"observation\":\"第三格\"}]}";
                byte[] resp = json.writeValueAsBytes(Map.of("base_resp", Map.of("status_code", 0), "content", content));
                exchange.sendResponseHeaders(200, resp.length);
                exchange.getResponseBody().write(resp);
            }
        });
        server.start();
        try {
            var spans = new CopyOnWriteArrayList<SpanData>();
            SpanExporter exporter = new SpanExporter() {
                public CompletableResultCode export(Collection<SpanData> data) { spans.addAll(data); return CompletableResultCode.ofSuccess(); }
                public CompletableResultCode flush() { return CompletableResultCode.ofSuccess(); }
                public CompletableResultCode shutdown() { return CompletableResultCode.ofSuccess(); }
            };
            var tracerProvider = SdkTracerProvider.builder().addSpanProcessor(SimpleSpanProcessor.create(exporter)).build();
            var tracer = tracerProvider.get("stage8b-test");

            var beans = new StaticListableBeanFactory();
            beans.addBean("video", new VideoContentPort() {
                public VideoContent.Source source(long id, AccessScope s, CallControl c) {
                    return new VideoContent.Source(id, "a".repeat(64), 90_000L);
                }
                public VideoContent.Media media(long id, String v, long start, long end, AccessScope s, CallControl c) {
                    var frames = expectedFrames.stream().map(at -> new VideoContent.Frame(at, jpeg)).toList();
                    return new VideoContent.Media(new VideoContent.Source(id, v, 90_000L), start, end, frames, "");
                }
            });

            URI base = URI.create("http://127.0.0.1:" + server.getAddress().getPort());
            var openAiProps = new VideoModelProperties(true, "compatible", base, "key", "vision-compat", "");
            var openAiService = new VideoAnalysisService(openAiProps, beans.getBeanProvider(VideoContentPort.class),
                    new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), json), json, tracer);

            var parentSpan = tracer.spanBuilder("test.video.analyze").startSpan();
            VideoContent.Facts facts;
            try (var ignored = parentSpan.makeCurrent()) {
                facts = openAiService.analyze(10007L, 0L, 90_000L, "看片头和画面", owner, new CallControl(Instant.now().plusSeconds(10), new CancellationToken()));
            } finally {
                parentSpan.end();
            }
            assertEquals(13756L, facts.moments().get(0).atMs());
            assertEquals("片头字幕介绍主题", facts.moments().get(0).observation());
            assertEquals(expectedFrames, facts.moments().stream().map(VideoContent.Moment::atMs).toList());
            assertTrue(capturedOpenAiPrompts.get(0).contains("sampledAtMs=[13756, 41268, 68780]"));
            assertTrue(capturedOpenAiPrompts.get(0).contains("不得写成0"));
            assertTrue(spans.stream().anyMatch(s -> Boolean.TRUE.equals(s.getAttributes().get(AttributeKey.booleanKey("model.response_repaired")))));

            // MiniMax VLM prompt also embeds sampledAtMs list and repairs zeroed first frame cleanly.
            var miniProps = new VideoModelProperties(true, "minimax", base, "key", "minimax-vlm", "");
            var miniService = new VideoAnalysisService(miniProps, beans.getBeanProvider(VideoContentPort.class),
                    new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), json), json, tracer);
            var miniFacts = miniService.analyze(10007L, 0L, 90_000L, "看拼图", owner, new CallControl(Instant.now().plusSeconds(10), new CancellationToken()));
            assertEquals(13756L, miniFacts.moments().get(0).atMs());
            assertTrue(capturedMiniMaxPrompts.get(0).contains("sampledAtMs=[13756, 41268, 68780]"));
            assertTrue(capturedMiniMaxPrompts.get(0).contains("25～40字"));

            // Strict rejections on second-frame mismatch, frame count mismatch, and negative timestamp.
            for (String badMode : List.of("SECOND_FRAME_MISMATCH", "MISSING_FRAME", "NEGATIVE_FIRST")) {
                mode.set(badMode);
                long vid = badMode.equals("SECOND_FRAME_MISMATCH") ? 10008L : badMode.equals("MISSING_FRAME") ? 10010L : 10007L;
                var badScope = new AccessScope("tenant", "creator-bad-" + badMode, Set.of(10007L, 10008L, 10010L));
                var freshBeans = new StaticListableBeanFactory();
                freshBeans.addBean("video", new VideoContentPort() {
                    public VideoContent.Source source(long id, AccessScope s, CallControl c) {
                        return new VideoContent.Source(id, "b".repeat(64), 90_000L);
                    }
                    public VideoContent.Media media(long id, String v, long start, long end, AccessScope s, CallControl c) {
                        var frames = expectedFrames.stream().map(at -> new VideoContent.Frame(at, jpeg)).toList();
                        return new VideoContent.Media(new VideoContent.Source(id, v, 90_000L), start, end, frames, "");
                    }
                });
                var badService = new VideoAnalysisService(openAiProps, freshBeans.getBeanProvider(VideoContentPort.class),
                        new VideoContentCache(freshBeans.getBeanProvider(javax.sql.DataSource.class), json), json, tracer);
                assertEquals("INVALID_VIDEO_ANALYSIS", assertThrows(AgentException.class,
                        () -> badService.analyze(vid, 0L, 90_000L, "测试", badScope,
                                new CallControl(Instant.now().plusSeconds(10), new CancellationToken()))).code(),
                        "Expected INVALID_VIDEO_ANALYSIS for " + badMode);
            }

            // ToolDispatcher preserves INVALID_VIDEO_ANALYSIS when generate_feedback_report omits video_evidence_id after failed vision.
            var objects = new FeedbackObjects(new FileObjectStore(tempDir.resolve("pkg1-obj")), json);
            var jobStore = new MemoryFeedbackJobStore();
            var prepStore = new MemoryFeedbackPreparationStore();
            FeedbackSnapshotPort snapshotPort = new FeedbackSnapshotPort() {
                public void authorize(AccessScope caller, long videoId) {}
                public Receipt export(Request request, AccessScope caller, CallControl control, java.util.function.Consumer<List<Unit>> sink) {
                    var units = List.of(new Unit("C:1", Source.COMMENT, "1", "片子画面很清晰想看第一集细节", "", false, null, "u1", fixedAt.minusSeconds(60), 10L));
                    sink.accept(units);
                    return new Receipt(fixedAt, new Counts(1, 0, 0, 0, 1));
                }
            };
            FeedbackModels noopModels = new FeedbackModels() {
                public String modelName() { return "noop"; }
                public String policyHash() { return "noop"; }
                public List<Proposal> analyze(Input input, CallControl control) { return List.of(); }
            };
            var analysisSvc = new FeedbackAnalysisService(jobStore, objects, snapshotPort, noopModels, FeedbackPolicy.defaults());
            analysisSvc.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
            var embedding = new FeedbackEmbedding() {
                public String version() { return "e"; }
                public int dimension() { return 2; }
                public List<List<Float>> embed(List<String> text, CallControl c) { return text.stream().map(t -> List.of(1f, 0f)).toList(); }
            };
            var compression = new FeedbackCompression(embedding, new MemoryFeedbackVectorIndex(2),
                    new FeedbackCompressionProperties(true, 3, 15000, .90, 32, .75, 2, 3, 60, .96, 300, 600, 32768, 67108864, 512), json);
            compression.tieredPolicy(new FeedbackTieredProperties(true, 32768));
            var prepSvc = new FeedbackPreparationService(analysisSvc, prepStore, objects, FeedbackPolicy.defaults(),
                    new FeedbackClusters(null, null), fastRuntime(2), compression);
            prepSvc.configureRerank(true, (q, docs, c) -> new FeedbackReranker.Result(List.of(1.0), 10L), FeedbackReusePolicy.defaults());

            var skills = new SkillCatalog();
            var registry = new ToolRegistry(allBuiltins(), new ToolCatalog(), skills);
            try (var harness = new RuntimeHarness(OpenTelemetry.noop().getTracer("test"), new HookDispatcher(List.of(), OpenTelemetry.noop().getTracer("test")))) {
                var dispatcher = new ToolDispatcher(skills, harness, registry);
                var fbField = ToolDispatcher.class.getDeclaredField("feedback");
                fbField.setAccessible(true);
                fbField.set(dispatcher, analysisSvc);
                var prepField = ToolDispatcher.class.getDeclaredField("preparation");
                prepField.setAccessible(true);
                prepField.set(dispatcher, prepSvc);

                var spec = TaskMeaning.defaults().resolve("分析视频10007最近30天的评论和弹幕并结合画面出观众反馈报告", businessDate, fixedAt);
                var run = new RunState(owner, "O086");
                run.start();
                run.execution().activateSkill("audience-report");
                run.task(new TaskTypes.PreparedTask(run.id, run.message, run.query(), run.businessDate, "Asia/Shanghai", owner,
                        new PreparationTypes.PreparedRequest(run.message, run.query(), PreparationTypes.Emotion.UNKNOWN, Set.of(), Set.of(), PreparationTypes.Intent.DANMAKU_REPORT, spec),
                        spec, Map.of(TaskAssembler.COMPRESSION_RESOURCE, "comp-v1"), registry.names(), run.deadline(), 16));

                // Prepare materials cleanly
                var request = FeedbackTaskPolicy.compressedRequest(spec, prepSvc.reportRulesVersion(run.id));
                var prepJob = prepSvc.requestMaterials(run.id, owner, request, run.deadline());
                for (int i = 0; i < 8 && !prepSvc.materialsReady(prepJob.id()); i++) {
                    for (var step : prepSvc.pending(prepJob.id())) prepSvc.advance(prepJob.id(), step, new CancellationToken());
                }
                var prepResult = FeedbackMaterialEvidence.bind(run, prepJob, prepSvc.materials(prepJob.id(), owner, run.callControl()));
                String matId = prepResult.evidenceId();

                // Simulate failed analyze_video_content returning INVALID_VIDEO_ANALYSIS
                run.execution().observe(
                        new ToolCall("analyze_video_content", Map.of("video_id", 10007L)),
                        new ToolResult("analyze_video_content", Map.of("error_code", "INVALID_VIDEO_ANALYSIS", "retryable", true), null));

                var thrown = assertThrows(AgentException.class, () -> dispatcher.dispatch(
                        new ToolCall("generate_feedback_report", Map.of("materials_id", matId)), run));
                assertEquals("INVALID_VIDEO_ANALYSIS", thrown.code());

                // Verify audience-report skill reminder was updated to 5.1.6 with guidance.
                var skill = skills.read("audience-report");
                assertEquals("5.1.6", skill.version());
                assertTrue(skill.instructions().contains("generate_feedback_report") && skill.instructions().contains("VISION_UNAVAILABLE_FALLBACK"));
            }
            tracerProvider.shutdown();
        } finally {
            server.stop(0);
        }
    }

    // -------------------------------------------------------------------------
    // Package 2: Quick chat knownTopics <= 12 & combine <= 15 buckets preserving full leaf coverage
    // -------------------------------------------------------------------------

    @Test
    void package2QuickChatCapsKnownTopicsAt12AndCombinesTailIntoOtherBucketWithFullLeafCoverage() {
        var known = new ArrayList<KnownTopic>();
        for (int i = 1; i <= 20; i++) {
            known.add(new KnownTopic("T" + i, "话题" + i, i * 10L));
        }
        var selectedKnown = FeedbackAnalysisService.selectQuickKnownTopics(known);
        assertEquals(12, selectedKnown.size());
        assertEquals(List.of("T20", "T19", "T18", "T17", "T16", "T15", "T14", "T13", "T12", "T11", "T10", "T9"),
                selectedKnown.stream().map(KnownTopic::key).toList());

        var store = new MemoryFeedbackJobStore();
        var objects = new FeedbackObjects(new FileObjectStore(tempDir.resolve("pkg2-obj")), json);
        var query = new DanmakuTypes.Query(10010L, businessDate.minusDays(7).atStartOfDay(), businessDate.atStartOfDay());
        Instant unitAt = businessDate.minusDays(1).atTime(12, 0).atZone(DanmakuTypes.ZONE).toInstant();
        var units = new ArrayList<Unit>();
        for (int i = 1; i <= 20; i++) {
            int repeats = (21 - i);
            for (int r = 1; r <= repeats; r++) {
                int idNum = i * 100 + r;
                units.add(new Unit("C:" + idNum, Source.COMMENT, Integer.toString(idNum),
                        "主题" + i + "_内容" + r + (i == 19 ? "_咸蛋黄" : ""), "", false, null, "u" + idNum, unitAt.minusSeconds(idNum), (long) idNum));
            }
        }
        FeedbackSnapshotPort source = new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {}
            public Receipt export(Request request, AccessScope caller, CallControl control, java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(units);
                return new Receipt(fixedAt, new Counts(units.size(), 0, 0, 0, units.size()));
            }
        };
        var batchSeq = new AtomicInteger();
        var seenKnownSizes = new CopyOnWriteArrayList<Integer>();
        FeedbackModels models = new FeedbackModels() {
            public String modelName() { return "quick-8b"; }
            public String policyHash() { return "quick-8b-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                seenKnownSizes.add(input.knownTopics().size());
                int b = batchSeq.incrementAndGet();
                var proposals = new ArrayList<Proposal>();
                int startTopic = (b - 1) * 10 + 1;
                for (int t = startTopic; t < startTopic + 10; t++) {
                    String prefix = "主题" + t + "_";
                    var ids = input.groups().stream().filter(g -> g.text().startsWith(prefix)).map(Group::id).toList();
                    if (!ids.isEmpty()) {
                        proposals.add(new Proposal("T" + t, "话题标题" + t, "观察" + t, "", ids));
                    }
                }
                return proposals;
            }
        };
        var smallBatchPolicy = new FeedbackPolicy(67108864, 48000, 65, 2000, 16000000, Duration.ofHours(1), Duration.ofSeconds(30));
        var directLeaves = new ArrayList<Topic>();
        for (int i = 1; i <= 20; i++) {
            directLeaves.add(new Topic("w1:T" + i, "话题" + i, "观察" + i, "建议" + i, List.of("G" + i), 21L - i, 0));
        }
        var combined = FeedbackAnalysisService.combine(directLeaves, true);
        assertEquals(15, combined.size());
        assertEquals("其他零散反馈", combined.get(14).title());
        assertEquals(6, combined.get(14).members().size());
        assertEquals(210L, combined.stream().mapToLong(Topic::messages).sum());

        // End-to-end service execution where batch 1 emits T1..T10 (high weight) and batch 2 emits T11..T20 (tail)
        var twoBatchUnits = new ArrayList<Unit>();
        for (int i = 1; i <= 10; i++) {
            for (int r = 1; r <= 12 - i; r++) {
                int idNum = i * 100 + r;
                twoBatchUnits.add(new Unit("C:" + idNum, Source.COMMENT, Integer.toString(idNum),
                        "主题" + i + "_内容" + r, "", false, null, "u" + idNum, unitAt, (long) idNum));
            }
        }
        // Give each simulated ten-topic response exactly 65 groups after balancing.
        // The six least frequent topics must still have one searchable original each.
        for (int i = 11; i <= 20; i++) {
            int count = i >= 15 ? 1 : (i == 14 ? 14 : 15);
            for (int r = 1; r <= count; r++) {
                int idNum = i * 100 + r;
                String tag = i >= 15 ? "_咸蛋黄尾部原话" : "_长尾补充" + r;
                twoBatchUnits.add(new Unit("C:" + idNum, Source.COMMENT, Integer.toString(idNum),
                        "主题" + i + tag, "", false, null, "u" + idNum, unitAt, 999L));
            }
        }
        FeedbackSnapshotPort twoBatchSource = new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {}
            public Receipt export(Request request, AccessScope caller, CallControl control, java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(twoBatchUnits);
                return new Receipt(fixedAt, new Counts(twoBatchUnits.size(), 0, 0, 0, twoBatchUnits.size()));
            }
        };
        var svc = new FeedbackAnalysisService(store, objects, twoBatchSource, models, smallBatchPolicy);
        svc.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
        var quickReq = new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.QUICK_CHAT_VERSION);
        var job = svc.submit(UUID.randomUUID(), owner, quickReq, null);
        for (int i = 0; i < 40 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) {
            svc.advance(job.id());
        }
        assertEquals(Phase.READY, store.get(job.id()).phase(), () -> String.valueOf(store.get(job.id()).errorCode()));
        assertEquals(2, batchSeq.get());
        assertTrue(seenKnownSizes.stream().allMatch(sz -> sz <= 12));

        var asset = svc.asset(job.id(), owner, quickReq);
        var topTopics = svc.topics(asset);
        assertEquals(15, topTopics.size());
        var otherBucket = topTopics.get(14);
        assertEquals(FeedbackAnalysisService.QUICK_CHAT_OTHER_TITLE, otherBucket.title());
        assertEquals(6, otherBucket.members().size());
        assertEquals(twoBatchUnits.size(), topTopics.stream().mapToLong(Topic::messages).sum());

        // Can read all originals in the collapsed 15th bucket and search tail keywords without loss.
        var origPage = svc.read(asset, "originals", otherBucket.id(), 0, 10);
        assertEquals(6, ((Number) origPage.get("total")).intValue());
        assertEquals(true, origPage.get("complete"));
        var searchRes = svc.search(asset, "咸蛋黄尾部原话", 0, 10);
        assertEquals(6, ((Number) searchRes.get("matched_records")).intValue());
    }

    // -------------------------------------------------------------------------
    // Package 3: SearchFeedbackTool.batchable() == true and ToolDispatcher batch admission
    // -------------------------------------------------------------------------

    @Test
    void package3SearchFeedbackBatchableAllowsSameTurnReadResultBatchAndKeepsReadSkillRejected() {
        var searchTool = new SearchFeedbackTool();
        assertTrue(searchTool.batchable());
        assertFalse(searchTool.parallelSafe());

        var skills = new SkillCatalog();
        var registry = new ToolRegistry(allBuiltins(), new ToolCatalog(), skills);
        try (var harness = new RuntimeHarness(OpenTelemetry.noop().getTracer("test"),
                new HookDispatcher(List.of(), OpenTelemetry.noop().getTracer("test")),
                new TransformDispatcher(List.of(), OpenTelemetry.noop().getTracer("test"), json))) {
            var dispatcher = new ToolDispatcher(skills, harness, registry);
            var run = new RunState(owner, "快答搜原话");
            run.start();
            run.execution().activateSkill("comment-analysis");
            var specQuick = TaskMeaning.defaults().resolve("分析视频10010的评论，不需要报告，也不读取视频内容", businessDate, fixedAt);
            run.task(new TaskTypes.PreparedTask(run.id, run.message, run.query(), run.businessDate, "Asia/Shanghai", owner,
                    new PreparationTypes.PreparedRequest(run.message, run.query(), PreparationTypes.Emotion.UNKNOWN, Set.of(), Set.of(), PreparationTypes.Intent.DANMAKU_REPORT, specQuick),
                    specQuick, Map.of(TaskAssembler.COMPRESSION_RESOURCE, "comp-v1"), registry.names(), run.deadline(), 16));

            assertDoesNotThrow(() -> dispatcher.checkBatch(List.of(
                    new ToolCall("read_result", Map.of("result_id", "ev_1", "section", "topics", "offset", 0), "c1", "g1"),
                    new ToolCall("search_feedback", Map.of("result_id", "ev_1", "query", "咸蛋黄"), "c2", "g1")), run));

            assertEquals("INVALID_DECISION", assertThrows(AgentException.class, () -> dispatcher.checkBatch(List.of(
                    new ToolCall("read_skill", Map.of("name", "comment-analysis"), "c1", "g1"),
                    new ToolCall("search_feedback", Map.of("result_id", "ev_1", "query", "咸蛋黄"), "c2", "g1")), run)).code());
        }
    }

    // -------------------------------------------------------------------------
    // Package 4: Filter unassigned known_topics before maxTopics check + TOPIC_LIMIT_EXCEEDED correction
    // -------------------------------------------------------------------------

    @Test
    void package4FiltersUnassignedKnownTopicsBeforeMaxCheckAndRetriesRealTopicLimitExceeded() throws Exception {
        var requests = new CopyOnWriteArrayList<JsonNode>();
        var scenario = new AtomicReference<>("ECHO_9_UNUSED_PLUS_2_USED");
        var attemptCounter = new AtomicInteger();
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/chat/completions", exchange -> {
            try (exchange) {
                var body = json.readTree(exchange.getRequestBody());
                requests.add(body);
                String content;
                if ("ECHO_9_UNUSED_PLUS_2_USED".equals(scenario.get())) {
                    var topics = new ArrayList<Map<String, String>>();
                    for (int i = 1; i <= 11; i++) {
                        topics.add(Map.of("key", "T" + i, "title", "话题" + i, "observation", "观察" + i, "recommendation", ""));
                    }
                    content = json.writeValueAsString(Map.of("topics", topics, "assignments", Map.of("G1", "T10", "G2", "T11")));
                } else {
                    int call = attemptCounter.incrementAndGet();
                    if (call == 1) {
                        var topics = new ArrayList<Map<String, String>>();
                        var assignments = new LinkedHashMap<String, String>();
                        for (int i = 1; i <= 11; i++) {
                            topics.add(Map.of("key", "T" + i, "title", "过碎话题" + i, "observation", "观察" + i, "recommendation", ""));
                            assignments.put("G" + i, "T" + i);
                        }
                        content = json.writeValueAsString(Map.of("topics", topics, "assignments", assignments));
                    } else {
                        var topics = new ArrayList<Map<String, Object>>();
                        for (int i = 1; i <= 10; i++) {
                            topics.add(Map.of("key", "T" + i, "title", "合并话题" + i, "observation", "观察" + i,
                                    "recommendation", "", "members", i == 10 ? List.of("G10","G11") : List.of("G" + i)));
                        }
                        content = json.writeValueAsString(Map.of("topics", topics));
                    }
                }
                byte[] resp = json.writeValueAsBytes(Map.of("choices", List.of(Map.of("finish_reason", "stop", "message", Map.of("content", content))),
                        "usage", Map.of("prompt_tokens", 50, "completion_tokens", 30)));
                exchange.sendResponseHeaders(200, resp.length);
                exchange.getResponseBody().write(resp);
            }
        });
        server.start();
        try {
            var props = new DeepSeekProperties(URI.create("http://127.0.0.1:" + server.getAddress().getPort()),
                    "test-key", "fixture", "fixture", Duration.ofSeconds(3), 384, 4096, "fixture", false);
            var catalog = new PromptCatalog();
            assertEquals("1.1.0", catalog.get("feedback.analysis").version());
            assertTrue(catalog.text("feedback.analysis").contains("TOPIC_LIMIT_EXCEEDED"));
            var dsModels = new DeepSeekFeedbackModels(new DeepSeekClient(props, json), props, json, catalog);

            // 1. 9 unused known_topics + 2 actually assigned topics (raw array length 11) -> passes cleanly!
            var twoGroups = List.of(
                    new Group("G1", Source.COMMENT, "第一句", "", false, null, 1, List.of("C:1")),
                    new Group("G2", Source.COMMENT, "第二句", "", false, null, 1, List.of("C:2")));
            var filtered = dsModels.analyze(new Input(WorkKind.CLASSIFY, twoGroups, List.of(), null),
                    new CallControl(Instant.now().plusSeconds(10), new CancellationToken()));
            assertEquals(2, filtered.size());
            assertEquals(List.of("T10", "T11"), filtered.stream().map(Proposal::key).toList());

            // 2. 11 real assigned topics -> throws FeedbackCorrectionException(TOPIC_LIMIT_EXCEEDED), retries with instruction, succeeds on 2nd try.
            scenario.set("REAL_11_THEN_10");
            requests.clear();
            Instant unitAt = businessDate.minusDays(1).atTime(12, 0).atZone(DanmakuTypes.ZONE).toInstant();
            var elevenUnits = new ArrayList<Unit>();
            for (int i = 1; i <= 11; i++) {
                elevenUnits.add(new Unit("C:" + i, Source.COMMENT, Integer.toString(i), "反馈意见" + i, "", false, null, "u" + i, unitAt.minusSeconds(i), 1L));
            }
            FeedbackSnapshotPort elevenSource = new FeedbackSnapshotPort() {
                public void authorize(AccessScope caller, long videoId) {}
                public Receipt export(Request request, AccessScope caller, CallControl control, java.util.function.Consumer<List<Unit>> sink) {
                    sink.accept(elevenUnits);
                    return new Receipt(fixedAt, new Counts(11, 0, 0, 0, 11));
                }
            };
            var query = new DanmakuTypes.Query(10010L, businessDate.minusDays(7).atStartOfDay(), businessDate.atStartOfDay());
            var quickReq = new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.QUICK_CHAT_VERSION);
            var store = new MemoryFeedbackJobStore();
            var objects = new FeedbackObjects(new FileObjectStore(tempDir.resolve("pkg4-obj")), json);
            var service = new FeedbackAnalysisService(store, objects, elevenSource, dsModels, FeedbackPolicy.defaults(), fastRuntime(3));
            service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
            var job = service.submit(UUID.randomUUID(), owner, quickReq, null);
            for (int i = 0; i < 20 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) {
                service.advance(job.id());
            }
            assertEquals(Phase.READY, store.get(job.id()).phase(), () -> String.valueOf(store.get(job.id()).errorCode()));
            assertEquals(2, attemptCounter.get());
            assertEquals(2, requests.size());
            var retryPayload = json.readTree(requests.get(1).path("messages").get(1).path("content").asText());
            assertEquals("TOPIC_LIMIT_EXCEEDED", retryPayload.path("correction").path("issue").asText());
            assertFalse(retryPayload.path("correction").has("previous_assignments"));
            assertEquals(11, retryPayload.path("groups").size());
            assertEquals(10, retryPayload.path("max_topics").asInt());
            assertEquals(5, retryPayload.path("correction").path("target_topics").asInt());
            assertTrue(retryPayload.path("correction").path("instruction").asText().contains("不超过 10 个"));

            // 3. With maxAttempts=1, stops immediately after 1 call without retry.
            attemptCounter.set(0);
            var store1 = new MemoryFeedbackJobStore();
            var objects1 = new FeedbackObjects(new FileObjectStore(tempDir.resolve("pkg4-one")), json);
            var service1 = new FeedbackAnalysisService(store1, objects1, elevenSource, dsModels, FeedbackPolicy.defaults(), fastRuntime(1));
            service1.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
            var job1 = service1.submit(UUID.randomUUID(), owner, quickReq, null);
            for (int i = 0; i < 10 && MemoryFeedbackJobStore.active(store1.get(job1.id()).phase()); i++) {
                service1.advance(job1.id());
            }
            assertEquals(Phase.FAILED, store1.get(job1.id()).phase());
            assertEquals("INVALID_ANALYSIS", store1.get(job1.id()).errorCode());
            assertEquals(1, attemptCounter.get());
        } finally {
            server.stop(0);
        }
    }

    // -------------------------------------------------------------------------
    // Package 5 & Package 6: kind=null handling, O057 confirmation 1-retry with error reason,
    //                        O054 video_title propagation & prompt/hash upgrades
    // -------------------------------------------------------------------------

    @Test
    void package5And6HandleKindNullRetryO057ConfirmationOnceAndPropagateVideoTitleInO054() throws Exception {
        var sentPayloads = new CopyOnWriteArrayList<JsonNode>();
        var confirmAttempt = new AtomicInteger();
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/chat/completions", exchange -> {
            try (exchange) {
                var body = json.readTree(exchange.getRequestBody());
                var payload = json.readTree(body.path("messages").get(1).path("content").asText());
                sentPayloads.add(payload);
                String content;
                if (payload.has("topics")) {
                    // WRITE_REPORT stage (Package 6)
                    var topics = new ArrayList<Map<String, Object>>();
                    for (var t : payload.path("topics")) {
                        topics.add(Map.of("topicId", t.path("topicId").asText(),
                                "observation", "观众针对本期视频第二集内容反馈明确，未发现明显引流广告并期待后续第三集内容。",
                                "recommendation", "后续视频可结合本期观众建议规划第三集细节。",
                                "recommendationEvidence", List.of(t.path("evidence").get(0).path("expressionId").asText()),
                                "tone", "纠结"));
                    }
                    content = json.writeValueAsString(Map.of("overallSummary", List.of("观众对本期视频第二集核查清晰，期待第三集展开。"), "topics", topics));
                } else {
                    int call = confirmAttempt.incrementAndGet();
                    if (call == 1) {
                        // First confirmation fails with invalid kind -> must trigger bounded 1 retry with CONFIRMATION_KIND_INVALID
                        var e1 = payload.path("evidence").get(0);
                        var e2 = payload.path("evidence").get(1);
                        content = json.writeValueAsString(Map.of("topics", List.of(Map.of(
                                "title", "疑似广告核查",
                                "observation", "核查广告与节奏情况。",
                                "kind", "BOGUS_KIND",
                                "evidence", List.of(
                                        Map.of("groupId", e1.path("groupId").asText(), "expressionId", e1.path("expressionId").asText()),
                                        Map.of("groupId", e2.path("groupId").asText(), "expressionId", e2.path("expressionId").asText())),
                                "quotes", List.of(e1.path("expressionId").asText())))));
                    } else {
                        // Second confirmation uses explicit "kind": null (must NOT be silently skipped!)
                        var e1 = payload.path("evidence").get(0);
                        var e2 = payload.path("evidence").get(1);
                        var topic = new LinkedHashMap<String, Object>();
                        topic.put("title", "未发现明显引流广告");
                        topic.put("observation", "核查观众原话，讨论集中在第二集战斗节奏与期待第三集单位，未见引流广告。");
                        topic.put("kind", null);
                        topic.put("evidence", List.of(
                                Map.of("groupId", e1.path("groupId").asText(), "expressionId", e1.path("expressionId").asText()),
                                Map.of("groupId", e2.path("groupId").asText(), "expressionId", e2.path("expressionId").asText())));
                        topic.put("quotes", List.of(e1.path("expressionId").asText(), e2.path("expressionId").asText()));
                        topic.put("frameMs", List.of());
                        content = json.writeValueAsString(Map.of("topics", List.of(topic)));
                    }
                }
                byte[] resp = json.writeValueAsBytes(Map.of("choices", List.of(Map.of("finish_reason", "stop", "message", Map.of("content", content))),
                        "usage", Map.of("prompt_tokens", 120, "completion_tokens", 60)));
                exchange.sendResponseHeaders(200, resp.length);
                exchange.getResponseBody().write(resp);
            }
        });
        server.start();
        try {
            var catalog = new PromptCatalog();
            assertEquals("1.4.0", catalog.get("feedback.confirm-reranked").version());
            assertEquals("1.5.0", catalog.get("feedback.write-report").version());
            assertTrue(catalog.text("feedback.confirm-reranked").contains("未发现明显引流广告"));
            assertTrue(catalog.text("feedback.write-report").contains("video_title"));

            var props = new DeepSeekProperties(URI.create("http://127.0.0.1:" + server.getAddress().getPort()),
                    "fixture", "fixture", "fixture", Duration.ofSeconds(3), 384, 4096, "fixture", false);
            var dsModels = new DeepSeekFeedbackModels(new DeepSeekClient(props, json), props, json, catalog);
            String expectedHash = FeedbackObjects.sha((catalog.text("feedback.confirm-reranked") + "\n"
                    + catalog.text("feedback.write-report") + "|two-stage-v7|" + props.analysisProtocolRevision()).getBytes(StandardCharsets.UTF_8));
            assertEquals(expectedHash, dsModels.rerankConfirmationHash());

            // Direct confirmReranked test with "kind": null directly verifies no silent drop.
            var twoGroups = List.of(
                    new Group("C:1", Source.COMMENT, "这一段没有广告，都在讨论第二集单位设计", "", false, null, 1, List.of("C:1"), "D1"),
                    new Group("C:2", Source.COMMENT, "第三集想看什么单位呢，第二集节奏挺稳的", "", false, null, 1, List.of("C:2"), "D2"));
            confirmAttempt.set(1); // so first call takes branch 2 returning kind: null
            var nullKindConfirmed = dsModels.confirmReranked(new Input(WorkKind.CLASSIFY, twoGroups, List.of(), null, null, null, false, "查查有没有打广告带节奏"),
                    new CallControl(Instant.now().plusSeconds(10), new CancellationToken()));
            assertEquals(1, nullKindConfirmed.size());
            assertNull(nullKindConfirmed.get(0).kind());

            // Full FeedbackAnalysisService rerank pipeline end-to-end test for O057 (1 retry) + O054 (video_title) + HTML generation
            confirmAttempt.set(0);
            sentPayloads.clear();
            var jobs = new MemoryFeedbackJobStore();
            var prepStore = new MemoryFeedbackPreparationStore();
            var objects = new FeedbackObjects(new FileObjectStore(tempDir.resolve("pkg56-obj")), json);
            Instant unitAt = businessDate.minusDays(1).atTime(12, 0).atZone(DanmakuTypes.ZONE).toInstant();
            var rows = new ArrayList<Unit>();
            for (int i = 1; i <= 16; i++) {
                rows.add(new Unit("C:" + i, Source.COMMENT, Integer.toString(i),
                        "第二集内容质量不错，第三集想看什么单位？完全没看到打广告" + i, "", false, null, "viewer" + i, unitAt.minusSeconds(i * 10L), 20L));
            }
            FeedbackSnapshotPort snapshotPort = new FeedbackSnapshotPort() {
                public void authorize(AccessScope scope, long videoId) {}
                public Receipt export(Request request, AccessScope scope, CallControl control, java.util.function.Consumer<List<Unit>> sink) {
                    sink.accept(rows);
                    return new Receipt(fixedAt, new Counts(rows.size(), 0, 0, 0, rows.size()));
                }
            };
            var service = new FeedbackAnalysisService(jobs, objects, snapshotPort, dsModels, FeedbackPolicy.defaults(), fastRuntime(3));
            service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
            String realTitle = "【鲍里斯：红色利刃】红色警戒电影级AI短片第二集";
            VideoPagePort pages = (videoId, caller) -> new VideoPagePort.Page(Long.toString(videoId), realTitle, 557_000L, "", "测试UP");
            service.reportPages(pages);

            FeedbackEmbedding embedding = new FeedbackEmbedding() {
                public String version() { return "e"; }
                public int dimension() { return 5; }
                public List<List<Float>> embed(List<String> text, CallControl c) {
                    return text.stream().map(t -> List.of(1f, 0f, 0f, 0f, 0f)).toList();
                }
            };
            var compression = new FeedbackCompression(embedding, new MemoryFeedbackVectorIndex(5),
                    new FeedbackCompressionProperties(true, 3, 15000, .90, 32, .75, 2, 3, 60, .96, 300, 600, 32768, 67108864, 512), json);
            compression.tieredPolicy(new FeedbackTieredProperties(true, 32768));
            var prep = new FeedbackPreparationService(service, prepStore, objects, FeedbackPolicy.defaults(),
                    new FeedbackClusters(null, null), fastRuntime(3), compression);
            prep.configureRerank(true, (q, d, c) -> new FeedbackReranker.Result(Collections.nCopies(d.size(), 1.0), 10L), FeedbackReusePolicy.defaults());

            var run = UUID.randomUUID();
            var req = new Request(new DanmakuTypes.Query(10008L, businessDate.minusDays(7).atStartOfDay(), businessDate.atStartOfDay()),
                    Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, prep.reportRulesVersion(run), false, "查查有没有打广告带节奏，顺便看看第三集想看什么单位");
            var control = new CallControl(Instant.now().plusSeconds(20), new CancellationToken());
            var job = prep.requestMaterials(run, owner, req, control.deadline());
            for (int i = 0; i < 10 && !prep.materialsReady(job.id()); i++) {
                for (var step : prep.pending(job.id())) prep.advance(job.id(), step, control.cancellation());
            }
            prep.startCompressedReport(job.id(), owner, null, control);
            for (int i = 0; i < 15 && MemoryFeedbackJobStore.active(jobs.get(job.id()).phase()); i++) {
                service.advance(job.id());
            }
            assertEquals(Phase.READY, jobs.get(job.id()).phase(), () -> String.valueOf(jobs.get(job.id()).errorCode()));
            assertEquals(2, confirmAttempt.get(), "Confirmation must retry exactly once on recoverable rejection");
            assertEquals(3, sentPayloads.size());
            assertEquals(FeedbackRerankConfirmation.CONFIRMATION_KIND_INVALID, sentPayloads.get(1).path("correction").path("issue").asText());
            assertTrue(sentPayloads.get(1).path("correction").path("instruction").asText().contains("kind"));
            assertEquals(realTitle, sentPayloads.get(2).path("video_title").asText());

            var reportJson = prep.reportJson(job.id(), owner, control);
            assertEquals(1, reportJson.topics().size());
            assertTrue(new String(reportJson.html(), StandardCharsets.UTF_8).contains("未发现明显引流广告"));

            // Verify missing / mismatched reportPages falls back cleanly to empty video_title without failing writeReportDraft.
            sentPayloads.clear();
            var mismatchedInput = new Input(WorkKind.MERGE, twoGroups,
                    List.of(new Topic("T1", "讨论", "观察", "", List.of("C:1"), 1, 0)), null);
            assertEquals("", mismatchedInput.videoTitle());
            dsModels.writeReportDraft(mismatchedInput, control);
            assertFalse(sentPayloads.get(0).has("video_title"));

            // Verify 2 consecutive confirmation failures stop at 2 attempts (never 3) and maxAttempts=1 stops at 1.
            var alwaysBadModels = new FeedbackModels() {
                final AtomicInteger calls = new AtomicInteger();
                public String modelName() { return "bad"; }
                public String policyHash() { return "bad"; }
                public String rerankConfirmationHash() { return "bad"; }
                public List<Proposal> analyze(Input in, CallControl c) { return List.of(); }
                public List<Proposal> confirmReranked(Input in, CallControl c) {
                    calls.incrementAndGet();
                    throw FeedbackRerankConfirmation.correction(FeedbackRerankConfirmation.CONFIRMATION_VALIDATION_EMPTY);
                }
            };
            var jobs2 = new MemoryFeedbackJobStore();
            var obj2 = new FeedbackObjects(new FileObjectStore(tempDir.resolve("pkg5-ceil")), json);
            var svc2 = new FeedbackAnalysisService(jobs2, obj2, snapshotPort, alwaysBadModels, FeedbackPolicy.defaults(), fastRuntime(3));
            svc2.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
            svc2.rerankCompressionRevision("rev");
            var req2 = new Request(req.query(), Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.RERANK_VERSION);
            var job2 = svc2.submit(UUID.randomUUID(), owner, req2, null);
            var blob2 = obj2.put(job2.id(), new Input(WorkKind.CLASSIFY, twoGroups, List.of(), null));
            svc2.initializeCompressed(job2, new FeedbackAnalysis.Snapshot("feedback-snapshot-v1", fixedAt, new Counts(2, 0, 0, 0, 2), List.of(), "c".repeat(64)), null, List.of(blob2));
            for (int i = 0; i < 10 && MemoryFeedbackJobStore.active(jobs2.get(job2.id()).phase()); i++) svc2.advance(job2.id());
            assertEquals(Phase.FAILED, jobs2.get(job2.id()).phase());
            assertEquals("INVALID_ANALYSIS", jobs2.get(job2.id()).errorCode());
            assertEquals(2, alwaysBadModels.calls.get());

            alwaysBadModels.calls.set(0);
            var jobs1 = new MemoryFeedbackJobStore();
            var obj1 = new FeedbackObjects(new FileObjectStore(tempDir.resolve("pkg5-one")), json);
            var svc1 = new FeedbackAnalysisService(jobs1, obj1, snapshotPort, alwaysBadModels, FeedbackPolicy.defaults(), fastRuntime(1));
            svc1.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
            svc1.rerankCompressionRevision("rev");
            var job1 = svc1.submit(UUID.randomUUID(), owner, req2, null);
            var blob1 = obj1.put(job1.id(), new Input(WorkKind.CLASSIFY, twoGroups, List.of(), null));
            svc1.initializeCompressed(job1, new FeedbackAnalysis.Snapshot("feedback-snapshot-v1", fixedAt, new Counts(2, 0, 0, 0, 2), List.of(), "d".repeat(64)), null, List.of(blob1));
            for (int i = 0; i < 10 && MemoryFeedbackJobStore.active(jobs1.get(job1.id()).phase()); i++) svc1.advance(job1.id());
            assertEquals(Phase.FAILED, jobs1.get(job1.id()).phase());
            assertEquals(1, alwaysBadModels.calls.get());
        } finally {
            server.stop(0);
        }
    }

    private List<AgentTool> allBuiltins() {
        return new ArrayList<>(List.of(
                new ReadSkillTool(),
                new ReadResultTool(),
                new ReadHistoryTool(),
                new AskClarificationTool(),
                new SearchMyVideosTool(null),
                new SearchFeedbackTool(),
                new ReadReportTool(),
                new PrepareFeedbackMaterialsTool(),
                new GenerateFeedbackReportTool(),
                new AnalyzeFeedbackTool(),
                new AnalyzeCommentsTool(),
                new AnalyzeDanmakuTool(),
                new CreateFeedbackReportTool(null),
                new PrepareCommentDraftTool(new com.tianmu.agent.interaction.MemoryCreatorDraftStore()),
                new PrepareDanmakuDraftTool(new com.tianmu.agent.interaction.MemoryCreatorDraftStore()),
                new PrepareCreatorInteractionsTool(new com.tianmu.agent.interaction.MemoryCreatorDraftStore()),
                new ReadVideoTranscriptTool(new StaticListableBeanFactory().getBeanProvider(TranscriptChatService.class)),
                new AnalyzeVideoContentTool(null, json),
                new QueryDanmakuTool((q, s, c) -> { throw new AssertionError("Unexpected"); }),
                new CreateVideoReportTool(),
                new QueryVideoMetricsTool((q, s) -> { throw new AssertionError("Unexpected"); })
        ));
    }
}
