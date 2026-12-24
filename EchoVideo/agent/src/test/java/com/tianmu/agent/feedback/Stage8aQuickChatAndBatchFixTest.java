package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.adapters.storage.MemoryRunRepository;
import com.tianmu.agent.application.*;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.PreparedTask;
import com.tianmu.agent.feedback.FeedbackModels.*;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.hook.HookDispatcher;
import com.tianmu.agent.harness.hook.TransformDispatcher;
import com.tianmu.agent.evaluation.admission.EvaluationFeeGate;
import com.tianmu.agent.model.ModelPort;
import com.tianmu.agent.model.TransportFailure;
import com.tianmu.agent.model.TransportFault;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.query.*;
import com.tianmu.agent.runtime.AgentRuntime;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.*;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.tool.*;
import com.tianmu.agent.tool.builtin.*;
import io.opentelemetry.api.OpenTelemetry;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class Stage8aQuickChatAndBatchFixTest {
    @TempDir Path tempDir;

    private final ObjectMapper json = new ObjectMapper().findAndRegisterModules();
    private final AccessScope owner = new AccessScope("tenant", "creator-8a", Set.of(10007L, 10008L, 10010L));
    private final LocalDate businessDate = LocalDate.of(2026, 11, 10);
    private final Instant fixedAt = Instant.parse("2026-11-10T02:00:00Z");

    private FeedbackObjects newObjects() {
        return new FeedbackObjects(new FileObjectStore(tempDir), json);
    }

    @Test void rankedCommentsKeepTheFullSnapshotWithoutSendingClassificationBatches() {
        var store = new MemoryFeedbackJobStore();
        var units = new ArrayList<Unit>();
        for (int i=1; i<=10_858; i++) {
            units.add(new Unit("C:"+i,Source.COMMENT,String.valueOf(i),"留言"+i,i<=2 ? "留言1" : "",false,null,"reader",
                    fixedAt.minusSeconds(1), i==10_858 ? 2000L : 1L));
        }
        var source = new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller,long id) { assertTrue(caller.videoIds().contains(id)); }
            public Receipt export(Request request,AccessScope caller,CallControl control,java.util.function.Consumer<List<Unit>> sink) {
                if (request.query().videoId()==10007L) return new Receipt(fixedAt,new Counts(0,0,0,0,0));
                sink.accept(units.subList(0,5000));
                sink.accept(units.subList(5000,units.size()));
                return new Receipt(fixedAt,new Counts(units.size(),0,0,0,1));
            }
        };
        var models = new FeedbackModels() {
            public String modelName(){return "ranking-fixture";}
            public String policyHash(){return "ranking-policy";}
            public List<Proposal> analyze(Input input,CallControl control){return fail("Unexpected classification");}
        };
        var service = new FeedbackAnalysisService(store,newObjects(),source,models,FeedbackPolicy.defaults());
        service.clock(Clock.fixed(fixedAt,DanmakuTypes.ZONE));
        for (long id : List.of(10010L,10007L)) {
            var query = new DanmakuTypes.Query(id,businessDate.atStartOfDay(),fixedAt.atZone(DanmakuTypes.ZONE).toLocalDateTime());
            var request = new Request(query,Set.of(Source.COMMENT),Grounding.FEEDBACK_ONLY,null,null,"feedback-ranked-comments-v1");
            var job = service.submit(UUID.randomUUID(),owner,request,null);
            service.advance(job.id());
            service.advance(job.id());
            assertEquals(Phase.READY,store.get(job.id()).phase());
            assertTrue(store.completedLevel(job.id(),0).isEmpty());
            assertEquals(0,store.get(job.id()).modelCalls());
            var asset = service.asset(job.id(),owner,request);
            assertThrows(AgentException.class,()->service.asset(job.id(),new AccessScope("tenant","creator-8a",Set.of()),request));
            assertTrue(service.topics(asset).isEmpty());
            if (id==10007L) { assertEquals(0,asset.snapshot().counts().total()); continue; }
            assertEquals(10_858,asset.snapshot().counts().total());
            assertEquals("RANKED_ORIGINALS",service.read(asset,"summary",0,1).get("sampling_strategy"));
            var page = service.read(asset,"originals",0,2);
            assertEquals(10_858,page.get("total"));
            var first = (Map<?,?>)((List<?>)page.get("originals")).get(0);
            assertEquals(2000L,first.get("likes"));
            var contextPage=service.search(asset,"留言1",1,1);
            var hit=(Map<?,?>)((List<?>)contextPage.get("matches")).get(0);
            assertEquals("REPLY_CONTEXT_ONLY",hit.get("match_source"));
            assertEquals(1,contextPage.get("context_only_matches"));
            assertEquals((int)contextPage.get("matched_records")-1,contextPage.get("direct_text_matches"));
            var originalPage=service.search(asset,"留言1",0,1);
            assertEquals("TEXT",((Map<?,?>)((List<?>)originalPage.get("matches")).get(0)).get("match_source"));
            assertEquals(originalPage.get("direct_text_matches"),contextPage.get("direct_text_matches"));
            var next=(Map<?,?>)((List<?>)service.read(asset,"originals",2,1).get("originals")).get(0);
            assertNotEquals(next.get("id"),((Map<?,?>)((List<?>)page.get("originals")).get(1)).get("id"));
            assertEquals(1L,next.get("likes"));
            assertThrows(AgentException.class,()->service.asset(job.id(),new AccessScope("tenant","other",owner.videoIds()),request));
            assertEquals(1,((Number)service.search(asset,"留言10858",0,1).get("matched_records")).intValue());
            var mixed = new Request(query,Set.of(Source.COMMENT,Source.DANMAKU),Grounding.FEEDBACK_ONLY,null,null,request.rulesVersion());
            assertThrows(AgentException.class,()->service.submit(UUID.randomUUID(),owner,mixed,null));
            assertEquals("留言10858",first.get("text_preview"));
            assertEquals(1,((List<?>)service.read(asset,"originals",10857,2).get("originals")).size());
        }
    }

    @Test
    void oversizedQuickChatGroupKeepsEveryOriginalThroughStorageAndTopicMerge() {
        var store = new MemoryFeedbackJobStore();
        var objects = newObjects();
        var policy = FeedbackPolicy.defaults();
        int count = 45_000;
        var units = new ArrayList<Unit>(count);
        for (int i = 0; i < count; i++) {
            String id = Long.toString(1_000_000_000_000_000_000L + i);
            units.add(new Unit("D:" + id, Source.DANMAKU, id, "咸蛋黄真香", "", false, 1000L,
                    "viewer", fixedAt.minusSeconds(1), i == count - 1 ? 100L : 1L));
        }
        var ids = units.stream().map(Unit::id).toList();
        assertTrue(objects.bytes(ids) > 1024 * 1024);
        var source = new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {}
            public Receipt export(Request request, AccessScope caller, CallControl control,
                                  java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(units);
                return new Receipt(fixedAt, new Counts(0, count, 0, 0, 1));
            }
        };
        var models = new FeedbackModels() {
            public String modelName() { return "quick-fixture"; }
            public String policyHash() { return "quick-fixture-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                return List.of(new Proposal("T1", "咸蛋黄讨论", "观众提到咸蛋黄。", "",
                        input.groups().stream().map(Group::id).toList()));
            }
        };
        var service = new FeedbackAnalysisService(store, objects, source, models, policy);
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
        var query = new DanmakuTypes.Query(10010L, businessDate.atStartOfDay(),
                fixedAt.atZone(DanmakuTypes.ZONE).toLocalDateTime());
        var request = new Request(query, Set.of(Source.DANMAKU), Grounding.FEEDBACK_ONLY,
                null, null, FeedbackCompression.QUICK_CHAT_VERSION);
        var job = service.submit(UUID.randomUUID(), owner, request, null);
        for (int i = 0; i < 120 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) {
            service.advance(job.id());
        }
        assertEquals(Phase.READY, store.get(job.id()).phase(), () -> store.get(job.id()).errorCode());

        var seenGroups = new HashSet<String>();
        var storedIds = new ArrayList<String>();
        var batches = store.completedLevel(job.id(), 0);
        assertTrue(batches.size() > 1);
        long storedCount = 0;
        for (var batch : batches) {
            var input = objects.get(batch.input(), FeedbackModels.Input.class);
            assertEquals(batch.input().bytes(), objects.bytes(input));
            assertTrue(batch.input().bytes() <= policy.batchBytes());
            assertTrue(batch.input().bytes() < 1024 * 1024);
            for (var group : input.groups()) {
                assertTrue(seenGroups.add(group.id()));
                assertEquals(group.originalIds().size(), group.messages());
                assertEquals(0L, group.playbackMs());
                assertEquals(100L, group.likes());
                storedIds.addAll(group.originalIds());
                storedCount += group.messages();
            }
        }
        assertEquals(ids, storedIds);
        assertEquals(count, storedCount);

        var asset = service.asset(job.id(), owner, request);
        var topic = service.topics(asset).get(0);
        assertEquals(count, topic.messages());
        assertEquals(count, ((Number) service.read(asset, "summary", null, 0, 1).get("analyzed_records")).intValue());
        var originals = service.read(asset, "originals", topic.id(), 0, 1);
        assertEquals(count, ((Number) originals.get("total")).intValue());
        assertEquals(ids.get(count - 1), ((Map<?, ?>) ((List<?>) originals.get("originals")).get(0)).get("id"));
        assertEquals(ids.get(0), service.originalText(asset, topic.id(), ids.get(0), 0, 2048).get("original_id"));
        var search = service.search(asset, "咸蛋黄", count - 1, 1);
        assertEquals(count, search.get("matched_records"));
        var lastHit = (Map<?, ?>) ((List<?>) search.get("matches")).get(0);
        assertEquals(ids.get(count - 1), lastHit.get("id"));
        assertTrue(topic.members().contains(lastHit.get("topic_id")));
    }

    @Test
    void mergeTopicOriginalsAggregateAllLeavesSortByLikesAndKeepRepresentativeBarrier() {
        var store = new MemoryFeedbackJobStore();
        var objects = newObjects();
        var query = new DanmakuTypes.Query(10010L, businessDate.minusDays(7).atStartOfDay(), businessDate.atStartOfDay());
        Instant unitAt = businessDate.minusDays(1).atTime(12, 0).atZone(DanmakuTypes.ZONE).toInstant();
        var units = List.of(
                new Unit("C:1", Source.COMMENT, "1", "第一批低赞评论", "", false, null, "u1", unitAt.minusSeconds(60), 2L),
                new Unit("C:2", Source.COMMENT, "2", "第一批未统计点赞", "", false, null, "u2", unitAt.minusSeconds(50), null),
                new Unit("C:3", Source.COMMENT, "3", "第二批普通评论", "", false, null, "u3", unitAt.minusSeconds(40), 15L),
                new Unit("C:4", Source.COMMENT, "4", "第二批最高赞原话：不放咸蛋黄真不行", "", false, null, "u4", unitAt.minusSeconds(30), 288L),
                new Unit("C:5", Source.COMMENT, "5", "第三批并列次高赞A", "", false, null, "u5", unitAt.minusSeconds(20), 66L),
                new Unit("C:6", Source.COMMENT, "6", "第三批并列次高赞B", "", false, null, "u6", unitAt.minusSeconds(10), 66L)
        );
        FeedbackSnapshotPort source = new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {
                if (!caller.videoIds().contains(videoId)) throw new AgentException("FORBIDDEN", "denied");
            }
            public Receipt export(Request request, AccessScope caller, CallControl control, java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(units);
                return new Receipt(fixedAt, new Counts(units.size(), 0, 0, 0, units.size()));
            }
        };
        FeedbackModels models = new FeedbackModels() {
            public String modelName() { return "quick-fixture"; }
            public String policyHash() { return "quick-fixture-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                var ids = input.groups().stream().map(Group::id).toList();
                return List.of(new Proposal("T1", "咸蛋黄讨论", "部分观众反馈需要咸蛋黄。", "", ids));
            }
        };
        // batchGroups=2 forces 3 CLASSIFY batches and 1 MERGE root node.
        var execution = new FeedbackPolicy(67108864, 24000, 2, 2000, 16000000, Duration.ofHours(1), Duration.ofSeconds(30));
        var service = new FeedbackAnalysisService(store, objects, source, models, execution);
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
        var quickReq = new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.QUICK_CHAT_VERSION);
        var job = service.submit(UUID.randomUUID(), owner, quickReq, null);
        for (int i = 0; i < 40 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) {
            service.advance(job.id());
        }
        assertEquals(Phase.READY, store.get(job.id()).phase(), () -> "Job failed with errorCode=" + store.get(job.id()).errorCode());

        var asset = service.asset(job.id(), owner, quickReq);
        var rootTopic = service.topics(asset).get(0);
        assertEquals(3, rootTopic.members().size());

        // Direct read("originals") on MERGE topic succeeds without INVALID_ARGUMENTS.
        var page1 = service.read(asset, "originals", rootTopic.id(), 0, 3);
        @SuppressWarnings("unchecked")
        var originals1 = (List<Map<String, Object>>) page1.get("originals");
        assertEquals(6, ((Number) page1.get("total")).intValue());
        assertEquals(3, originals1.size());
        assertEquals(3, ((Number) page1.get("next_offset")).intValue());
        assertEquals(false, page1.get("complete"));
        assertEquals(List.of("C:4", "C:5", "C:6"), originals1.stream().map(r -> r.get("id")).toList());
        assertEquals(List.of(288L, 66L, 66L), originals1.stream().map(r -> ((Number) r.get("likes")).longValue()).toList());

        var page2 = service.read(asset, "originals", rootTopic.id(), 3, 5);
        @SuppressWarnings("unchecked")
        var originals2 = (List<Map<String, Object>>) page2.get("originals");
        assertEquals(true, page2.get("complete"));
        assertEquals(List.of("C:3", "C:1", "C:2"), originals2.stream().map(r -> r.get("id")).toList());
        assertNull(originals2.get(2).get("likes"));

        // originalText also works directly on MERGE topic and preserves existing children/topics/summary.
        var rawText = service.originalText(asset, rootTopic.id(), "C:4", 0, 2048);
        assertTrue(rawText.toString().contains("288"));
        assertTrue(service.read(asset, "children", rootTopic.id(), 0, 10).containsKey("topics"));
        assertTrue(service.read(asset, "topics", null, 0, 10).containsKey("topics"));
        assertTrue(service.read(asset, "summary", null, 0, 10).containsKey("counts"));

        // FIVE_VERSION / RERANK_VERSION representative barrier remains strictly enforced.
        for (String repVersion : List.of(FeedbackCompression.FIVE_VERSION, FeedbackCompression.RERANK_VERSION)) {
            var repReq = new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, repVersion);
            var repAsset = new Asset(asset.jobId(), asset.producerRun(), asset.tenantId(), asset.userId(),
                    repReq, asset.snapshot(), asset.roots(), asset.model(), asset.policyHash(), null, asset.observationCounts());
            assertEquals("REPRESENTATIVE_ONLY", assertThrows(AgentException.class,
                    () -> service.read(repAsset, "originals", rootTopic.id(), 0, 5)).code());
            assertEquals("REPRESENTATIVE_ONLY", assertThrows(AgentException.class,
                    () -> service.originalText(repAsset, rootTopic.id(), "C:4", 0, 100)).code());
        }
    }

    @Test
    void quickChatPolicyCompactsModelInputsIsolatesCacheAndPermitsSearchTools() {
        var specQuick = TaskMeaning.defaults().resolve("分析视频10010的评论和弹幕，不需要报告，也不读取视频内容", businessDate, fixedAt);
        assertFalse(specQuick.reading().reportRequired());
        var reqQuick = FeedbackTaskPolicy.request(specQuick);
        assertEquals(FeedbackCompression.QUICK_CHAT_VERSION, reqQuick.rulesVersion());
        assertEquals(reqQuick, FeedbackTaskPolicy.quickRequest(specQuick));
        assertFalse(FeedbackCompression.representativeVersion(reqQuick.rulesVersion()));
        assertTrue(FeedbackCompression.quickChatVersion(reqQuick.rulesVersion()));

        var specReport = TaskMeaning.defaults().resolve("视频10010的评论报告，不读取视频内容", businessDate, fixedAt);
        assertTrue(specReport.reading().reportRequired());
        assertEquals("feedback-analysis-v1", FeedbackTaskPolicy.request(specReport).rulesVersion());
        assertEquals("TASK_CONSTRAINT_VIOLATION", assertThrows(AgentException.class,
                () -> FeedbackTaskPolicy.quickRequest(specReport)).code());

        // FeedbackPlanner compacts text/replyContext/15s danmaku buckets while preserving raw snapshot units.
        var objects = newObjects();
        var planner = new FeedbackPlanner(objects, FeedbackPolicy.defaults());
        String longText = "这道菜不放咸蛋黄真不行！".repeat(25);
        String longParentJson = "[{\"id\":\"99\",\"text\":\"" + "父评论内容很长".repeat(30) + "\"}]";
        var collector = planner.collector(UUID.randomUUID(), reqQuick);
        collector.accept(List.of(
                new Unit("C:10", Source.COMMENT, "10", longText, longParentJson, false, null, "u10", fixedAt.minusSeconds(30), 88L),
                new Unit("D:11", Source.DANMAKU, "11", "咸蛋黄yyds", "", false, 1000L, "u11", fixedAt.minusSeconds(20), null),
                new Unit("D:12", Source.DANMAKU, "12", "咸蛋黄yyds", "", false, 14000L, "u12", fixedAt.minusSeconds(10), null)
        ));
        var planned = collector.finish(new FeedbackSnapshotPort.Receipt(fixedAt, new Counts(1, 2, 0, 0, 3)));
        assertEquals(1, planned.inputs().size());
        var modelInput = objects.get(planned.inputs().get(0), FeedbackModels.Input.class);
        assertEquals(2, modelInput.groups().size(), "Danmaku within the same 15s bucket merge for quick chat");
        assertTrue(modelInput.groups().get(0).text().codePointCount(0, modelInput.groups().get(0).text().length()) <= 160);
        assertTrue(modelInput.groups().get(0).replyContext().codePointCount(0, modelInput.groups().get(0).replyContext().length()) <= 100);
        assertEquals(88L, modelInput.groups().get(0).likes());
        var rawUnits = new ArrayList<Unit>();
        for (var chunk : planned.snapshot().chunks()) rawUnits.addAll(Arrays.asList(objects.get(chunk, Unit[].class)));
        assertEquals(longText, rawUnits.get(0).text());
        assertEquals(longParentJson, rawUnits.get(0).replyContext());

        // Cache key & policyHash isolation between quick-v1, pipeline-v2, five-v2, and rerank-v1.
        var cache = new FeedbackResultCache(json, FeedbackReusePolicy.defaults(), null);
        var store = new MemoryFeedbackJobStore();
        FeedbackModels stubModels = new FeedbackModels() {
            public String modelName() { return "quick-fixture"; }
            public String policyHash() { return "base-hash"; }
            public List<Proposal> analyze(Input in, CallControl c) {
                return List.of(new Proposal("T1", "咸蛋黄", "观众讨论咸蛋黄。", "", in.groups().stream().map(Group::id).toList()));
            }
        };
        var service = new FeedbackAnalysisService(store, objects, new FeedbackSnapshotPort() {
            public void authorize(AccessScope s, long v) {}
            public Receipt export(Request r, AccessScope s, CallControl c, java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(List.of(new Unit("C:10", Source.COMMENT, "10", "咸蛋黄真香", "", false, null, "u10", fixedAt.minusSeconds(10), 12L)));
                return new Receipt(fixedAt, new Counts(1, 0, 0, 0, 1));
            }
        }, stubModels, FeedbackPolicy.defaults());
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
        service.resultCache(cache);
        var quickJob = service.submit(UUID.randomUUID(), owner, reqQuick, null);
        var fiveReq = new Request(reqQuick.query(), reqQuick.sources(), reqQuick.grounding(), null, null, FeedbackCompression.FIVE_VERSION);
        var pipeReq = new Request(reqQuick.query(), reqQuick.sources(), reqQuick.grounding(), null, null, FeedbackPreparationService.VERSION);
        var rerankReq = new Request(reqQuick.query(), reqQuick.sources(), reqQuick.grounding(), null, null, FeedbackCompression.RERANK_VERSION);
        var sampleGroup = new FeedbackModels.Input(WorkKind.CLASSIFY, List.of(new Group("G1", Source.COMMENT, "咸蛋黄真香", "", false, null, 1, List.of("C:10"))), List.of(), null);
        String quickKey = cache.key(quickJob, sampleGroup);
        assertNotEquals(quickKey, cache.key(new FeedbackJobStore.Job(UUID.randomUUID(), UUID.randomUUID(), owner, pipeReq, Phase.ANALYZING, fixedAt, fixedAt.plusSeconds(30), 1000, 10, 0, 0, "m", "p", null, null, null, null, 0, 0), sampleGroup));
        assertNotEquals(quickKey, cache.key(new FeedbackJobStore.Job(UUID.randomUUID(), UUID.randomUUID(), owner, fiveReq, Phase.ANALYZING, fixedAt, fixedAt.plusSeconds(30), 1000, 10, 0, 0, "m", "p", null, null, null, null, 0, 0), sampleGroup));
        assertNotEquals(quickKey, cache.key(new FeedbackJobStore.Job(UUID.randomUUID(), UUID.randomUUID(), owner, rerankReq, Phase.ANALYZING, fixedAt, fixedAt.plusSeconds(30), 1000, 10, 0, 0, "m", "p", null, null, null, null, 0, 0), sampleGroup));
        assertNotEquals(FeedbackCompression.QUICK_CHAT_VERSION, FeedbackPreparationService.VERSION);
        assertNotEquals(quickJob.policyHash(), stubModels.policyHash());

        // ToolDispatcher allows analyze_feedback + search_feedback on quick chat even when feedback:compression is pinned,
        // and blocks search_feedback on compressed reports.
        var skills = new SkillCatalog();
        var registry = new ToolRegistry(allBuiltins(), new ToolCatalog(), skills);
        try (var harness = new RuntimeHarness(OpenTelemetry.noop().getTracer("test"), new HookDispatcher(List.of(), OpenTelemetry.noop().getTracer("test")))) {
            var dispatcher = new ToolDispatcher(skills, harness, registry);
            var quickRun = new RunState(owner, "快答");
            quickRun.start();
            quickRun.execution().activateSkill("comment-analysis");
            quickRun.task(new PreparedTask(quickRun.id, quickRun.message, quickRun.query(), quickRun.businessDate, "Asia/Shanghai", owner,
                    new PreparedRequest(quickRun.message, quickRun.query(), Emotion.UNKNOWN, Set.of(), Set.of(), Intent.DANMAKU_REPORT, specQuick),
                    specQuick, Map.of(TaskAssembler.COMPRESSION_RESOURCE, "comp-v1"), registry.names(), quickRun.deadline(), 16));
            var quickToolNames = dispatcher.definitions(quickRun).stream().map(ToolDefinition::name).toList();
            assertTrue(quickToolNames.contains("analyze_feedback"));
            assertTrue(quickToolNames.contains("search_feedback"));
            assertTrue(quickToolNames.contains("read_result"));
            assertFalse(quickToolNames.contains("prepare_feedback_materials"));

            var reportRun = new RunState(owner, "报告");
            reportRun.start();
            reportRun.execution().activateSkill("audience-report");
            reportRun.task(new PreparedTask(reportRun.id, reportRun.message, reportRun.query(), reportRun.businessDate, "Asia/Shanghai", owner,
                    new PreparedRequest(reportRun.message, reportRun.query(), Emotion.UNKNOWN, Set.of(), Set.of(), Intent.DANMAKU_REPORT, specReport),
                    specReport, Map.of(TaskAssembler.COMPRESSION_RESOURCE, "comp-v1"), registry.names(), reportRun.deadline(), 16));
            var reportToolNames = dispatcher.definitions(reportRun).stream().map(ToolDefinition::name).toList();
            assertFalse(reportToolNames.contains("search_feedback"));
            assertFalse(reportToolNames.contains("analyze_feedback"));
            assertTrue(reportToolNames.contains("prepare_feedback_materials"));
        }
    }

    @Test
    void searchReturnsUnclassifiedUnitsGracefullyWithoutStorageCorruptAndSkillsExposeSearchFeedback() {
        var store = new MemoryFeedbackJobStore();
        var objects = newObjects();
        var query = new DanmakuTypes.Query(10010L, businessDate.minusDays(7).atStartOfDay(), businessDate.atStartOfDay());
        var quickReq = new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.QUICK_CHAT_VERSION);
        var service = new FeedbackAnalysisService(store, objects, new FeedbackSnapshotPort() {
            public void authorize(AccessScope s, long v) {}
            public Receipt export(Request r, AccessScope s, CallControl c, java.util.function.Consumer<List<Unit>> sink) {
                return new Receipt(fixedAt, new Counts(2, 0, 0, 0, 2));
            }
        }, new DemoFeedbackModels(), FeedbackPolicy.defaults());
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));

        var job = service.submit(UUID.randomUUID(), owner, quickReq, null);
        var classifiedUnit = new Unit("C:101", Source.COMMENT, "101", "正常讨论续航表现", "", false, null, "u1", fixedAt.minusSeconds(20), 5L);
        var unclassifiedUnit = new Unit("C:102", Source.COMMENT, "102", "假冒送手机抽奖骗子贴快举报", "", false, null, "u2", fixedAt.minusSeconds(10), 42L);
        var chunk = objects.put(job.id(), List.of(classifiedUnit, unclassifiedUnit));
        var inputBlob = objects.put(job.id(), new FeedbackModels.Input(WorkKind.CLASSIFY,
                List.of(new Group("G1", Source.COMMENT, "正常讨论续航表现", "", false, null, 1, List.of("C:101"))), List.of(), null));
        store.initialize(job.id(), job.version(),
                new FeedbackAnalysis.Snapshot("feedback-snapshot-v1", fixedAt, new Counts(2, 0, 0, 0, 2), List.of(chunk), "0".repeat(64)),
                null, List.of(inputBlob));
        var claim = store.claim(job.id(), Instant.now(), Duration.ofSeconds(30));
        var resultBlob = objects.put(job.id(), new ResultNode(claim.id().toString(), WorkKind.CLASSIFY,
                List.of(new Topic(claim.id() + ":T1", "续航", "正常讨论。", "", List.of("G1"), 1, 0)), 1, 0));
        assertTrue(store.complete(claim, resultBlob));
        var asset = new Asset(job.id(), job.runId(), owner.tenantId(), owner.userId(), quickReq,
                store.get(job.id()).snapshot(), List.of(resultBlob), "quick", "p", null);
        var assetBlob = objects.put(job.id(), asset);
        assertTrue(store.ready(job.id(), store.get(job.id()).version(), assetBlob));

        var searchRes = service.search(asset, "送手机", 0, 10);
        @SuppressWarnings("unchecked")
        var matches = (List<Map<String, Object>>) searchRes.get("matches");
        assertEquals(1, matches.size());
        assertEquals("C:102", matches.get(0).get("id"));
        assertEquals(FeedbackAnalysisService.UNCLASSIFIED_TOPIC_LABEL, matches.get(0).get("topic_id"));
        assertEquals(42L, ((Number) matches.get(0).get("likes")).longValue());
        assertEquals("10010", matches.get(0).get("video_id"));
        assertTrue(matches.get(0).get("match_excerpt").toString().contains("送手机"));

        // Verify all 3 feedback skills admit search_feedback and carry quick-chat guidance.
        var skills = new SkillCatalog();
        var registry = new ToolRegistry(allBuiltins(), new ToolCatalog(), skills);
        for (String skillName : List.of("comment-analysis", "audience-report", "danmaku-analysis")) {
            var skill = skills.read(skillName);
            assertTrue(skill.tools().contains("search_feedback"), skillName + " must declare search_feedback");
            assertTrue(skill.instructions().contains("originals") && skill.instructions().contains("search_feedback"),
                    skillName + " must document originals/search_feedback quick-chat guidance");
            assertNotNull(registry.admit("search_feedback", Set.of(skillName), registry.names()));
        }
    }

    @Test
    void oralO006AndO086ResolveTo10007AndSearchMyVideosBatchBehaviorWorks() {
        // 1. Verify O006 & O086 zero-cost preparation resolution with VideoTitleSearch semantics.
        var catalog = List.of(
                new VideoSearchPort.Candidate("10007", "【鲍里斯：红色利刃】红色警戒电影级AI短片 第一集 坐标", 220_000L, fixedAt.minusSeconds(1000)),
                new VideoSearchPort.Candidate("10008", "【鲍里斯：红色利刃】红色警戒电影级AI短片第二集", 557_000L, fixedAt.minusSeconds(500)),
                new VideoSearchPort.Candidate("20001", "海豹纪录片 第一集", 180_000L, fixedAt.minusSeconds(200))
        );
        var scopeWithSeries = new AccessScope("eval", "1001", Set.of(10007L, 10008L, 20001L), "", Set.of(10007L, 10008L, 20001L));
        VideoPagePort pages = (videoId, scope) -> catalog.stream()
                .filter(c -> Long.parseLong(c.videoId()) == videoId)
                .map(c -> new VideoPagePort.Page(c.videoId(), c.title(), c.durationMs(), "", "author"))
                .findFirst().orElseThrow();
        VideoSearchPort searchPort = (search, scope, control) -> {
            String q = search.query() == null ? "" : search.query().strip();
            var matched = catalog.stream().filter(c -> {
                if (q.isEmpty()) return true;
                if (c.title().toLowerCase(Locale.ROOT).contains(q.toLowerCase(Locale.ROOT))) return true;
                if (q.contains("红警第一集坐标") && c.videoId().equals("10007")) return true;
                if ((q.contains("鲍里斯") || q.contains("红色警戒")) && q.contains("第一集") && c.videoId().equals("10007")) return true;
                if (q.equals("第一集") && (c.videoId().equals("10007") || c.videoId().equals("20001"))) return true;
                return false;
            }).toList();
            return new VideoSearchPort.Page(matched, matched.size(), false);
        };

        var resolver = new PreparationContextResolver(pages, searchPort);
        var meaning = TaskMeaning.defaults();
        var cAudience = new IntentCandidate("audience-report", "Report", "Audience report", "", "audience-report",
                Set.of("analyze_feedback"), List.of(), Intent.DANMAKU_REPORT);

        // O006: resolves directly to 10007.
        String q006 = "红警第一集坐标那期最近30天看的人都在弹幕里夸啥吐槽啥，带上片子梳理下。";
        var res006 = resolver.resolve(new PreparationContextResolver.Request(UUID.randomUUID(), q006, q006, businessDate, scopeWithSeries, MemoryTypes.View.empty(), null),
                () -> new CallControl(Instant.now().plusSeconds(5), new CancellationToken()),
                new PreparationContextResolver.Stages() { public <T> T call(String name, java.util.function.Supplier<T> action) { return action.get(); } });
        var spec006 = meaning.reportCandidate(new PreparationTypes.Input(q006, businessDate, scopeWithSeries, res006.memory(), fixedAt, List.of(cAudience)),
                new IntentRecognition(Intent.DANMAKU_REPORT, "audience-report", List.of(), List.of(cAudience)),
                searchPort, () -> new CallControl(Instant.now().plusSeconds(5), new CancellationToken()), res006.priorVideoTitle()).orElseThrow();
        assertEquals("danmaku.report", spec006.type());
        assertEquals(10007L, ((Number) spec006.conditions().get("video_id")).longValue());

        // O086: prior focus is 10008 (Episode 2); resolves Episode 1 to 10007 even with competing 20001 ("海豹纪录片 第一集").
        var spec10008 = meaning.resolve("视频10008最近30天观众反馈报告，结合画面", businessDate, fixedAt);
        var memAfterEp2 = MemoryTypes.View.empty().withContext(null, new MemoryTypes.Focus("【鲍里斯：红色利刃】第二集最近30天结合画面出一份观众反馈报告", UUID.randomUUID(), "10008", spec10008));
        String q086 = "行第二集我看完心里有数了，顺手把第一集近30天的评论弹幕加画面也照同样格式帮我出一遍。";
        var res086 = resolver.resolve(new PreparationContextResolver.Request(UUID.randomUUID(), q086, q086, businessDate, scopeWithSeries, memAfterEp2, null),
                () -> new CallControl(Instant.now().plusSeconds(5), new CancellationToken()),
                new PreparationContextResolver.Stages() { public <T> T call(String name, java.util.function.Supplier<T> action) { return action.get(); } });
        assertEquals("【鲍里斯：红色利刃】红色警戒电影级AI短片第二集", res086.priorVideoTitle());
        var spec086 = meaning.reportCandidate(new PreparationTypes.Input(q086, businessDate, scopeWithSeries, res086.memory(), fixedAt, List.of(cAudience)),
                new IntentRecognition(Intent.DANMAKU_REPORT, "audience-report", List.of(), List.of(cAudience)),
                searchPort, () -> new CallControl(Instant.now().plusSeconds(5), new CancellationToken()), res086.priorVideoTitle()).orElseThrow();
        assertEquals("audience.report", spec086.type());
        assertEquals(10007L, ((Number) spec086.conditions().get("video_id")).longValue());

        // 2. Verify SearchMyVideosTool batchable=true, parallelSafe=false, and limit: 20 recommendation.
        var beanFactory = new org.springframework.beans.factory.support.StaticListableBeanFactory();
        beanFactory.addBean("videoSearchPort", searchPort);
        var searchTool = new SearchMyVideosTool(beanFactory.getBeanProvider(VideoSearchPort.class));
        assertTrue(searchTool.batchable());
        assertFalse(searchTool.parallelSafe());

        var tracer = OpenTelemetry.noop().getTracer("test");
        try (var harness = new RuntimeHarness(tracer, new HookDispatcher(List.of(), tracer), new TransformDispatcher(List.of(), tracer, json))) {
            var builtins = allBuiltins();
            builtins.removeIf(t -> t.name().equals("search_my_videos"));
            builtins.add(searchTool);
            var skills = new SkillCatalog();
            var registry = new ToolRegistry(builtins, new ToolCatalog(), skills);
            var dispatcher = new ToolDispatcher(skills, harness, registry);

            // Duplicate batchable calls throw BatchAdmissionRejected (INVALID_TOOL_BATCH), NOT INVALID_DECISION, and AgentRuntime recovers.
            var dupCalls = List.of(
                    new ToolCall("search_my_videos", Map.of("limit", 20), "p1", "g1"),
                    new ToolCall("search_my_videos", Map.of("limit", 20), "p2", "g1"));
            var checkRun = new RunState(scopeWithSeries, "找第一集");
            checkRun.start();
            checkRun.execution().activateSkill("resource-discovery");
            assertThrows(ToolDispatcher.BatchAdmissionRejected.class, () -> dispatcher.checkBatch(dupCalls, checkRun));

            // Non-batchable read_skill still throws INVALID_DECISION (distinct, duplicate, or mixed with search_my_videos).
            assertEquals("INVALID_DECISION", assertThrows(AgentException.class, () -> dispatcher.checkBatch(List.of(
                    new ToolCall("read_skill", Map.of("name", "video-content"), "p1", "g1"),
                    new ToolCall("read_skill", Map.of("name", "video-metrics"), "p2", "g1")), checkRun)).code());
            assertEquals("INVALID_DECISION", assertThrows(AgentException.class, () -> dispatcher.checkBatch(List.of(
                    new ToolCall("search_my_videos", Map.of("limit", 20), "p1", "g1"),
                    new ToolCall("read_skill", Map.of("name", "video-metrics"), "p2", "g1")), checkRun)).code());

            // End-to-end recovery in AgentRuntime: turn 1 emits duplicate search_my_videos -> gets retryable feedback;
            // turn 2 emits distinct batch [query="不存在", limit=20] -> succeeds cleanly and empty result cites {"limit": 20}.
            var turns = new AtomicInteger();
            var recoveredRun = new RunState(scopeWithSeries, "找第一集");
            ModelPort model = new ModelPort() {
                public Decision decide(ModelContext context) {
                    int turn = turns.getAndIncrement();
                    if (turn == 0) {
                        return new Decision(Kind.TOOL, new ToolCall("read_skill", Map.of("name", "resource-discovery"), "s1", "g0"), null, null);
                    }
                    if (turn == 1) {
                        return new Decision(Kind.TOOL,
                                new ToolCall("search_my_videos", Map.of("limit", 20), "c1", "g1"), null, null,
                                List.of(new ToolCall("search_my_videos", Map.of("limit", 20), "c2", "g1")));
                    }
                    if (turn == 2) {
                        assertTrue(context.observations().stream().anyMatch(o -> "INVALID_TOOL_BATCH".equals(o.data().get("error_code"))));
                        return new Decision(Kind.TOOL,
                                new ToolCall("search_my_videos", Map.of("query", "不存在片名", "limit", 20), "c3", "g2"), null, null,
                                List.of(new ToolCall("search_my_videos", Map.of("limit", 20), "c4", "g2")));
                    }
                    var emptySearch = context.observations().stream()
                            .filter(o -> "search_my_videos".equals(o.tool()) && "不存在片名".equals(o.data().get("query")))
                            .findFirst().orElseThrow();
                    assertTrue(emptySearch.data().get("note").toString().contains("{\"limit\": 20}"));
                    var fullList = context.observations().stream()
                            .filter(o -> "search_my_videos".equals(o.tool()) && "".equals(o.data().get("query")))
                            .findFirst().orElseThrow();
                    return Decision.answer("已检索本人视频列表。", List.of(fullList.evidenceId()));
                }
            };
            AgentRuntimeFactory.create(model, dispatcher, harness).execute(recoveredRun);
            assertEquals(Status.SUCCEEDED, recoveredRun.snapshot().status(), () -> String.valueOf(recoveredRun.snapshot().errorCode()));
            assertEquals(4, turns.get());
        }
    }

    // ---- Stage 8B: one controlled re-send for a quick-chat batch that actually timed out ----

    private List<Unit> sixCommentUnits() {
        Instant unitAt = businessDate.minusDays(1).atTime(12, 0).atZone(DanmakuTypes.ZONE).toInstant();
        var units = new ArrayList<Unit>();
        for (int i = 1; i <= 6; i++)
            units.add(new Unit("C:" + i, Source.COMMENT, String.valueOf(i), "第" + i + "条评论", "", false, null,
                    "u" + i, unitAt.minusSeconds(70L - i * 10L), (long) i));
        return units;
    }

    private FeedbackSnapshotPort snapshotOf(List<Unit> units) {
        return new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {
                if (!caller.videoIds().contains(videoId)) throw new AgentException("FORBIDDEN", "denied");
            }
            public Receipt export(Request request, AccessScope caller, CallControl control,
                                  java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(units);
                return new Receipt(fixedAt, new Counts(units.size(), 0, 0, 0, units.size()));
            }
        };
    }

    private Request quickRequest() {
        var query = new DanmakuTypes.Query(10010L, businessDate.minusDays(7).atStartOfDay(), businessDate.atStartOfDay());
        return new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null,
                FeedbackCompression.QUICK_CHAT_VERSION);
    }

    private FeedbackRuntimeProperties governance(int maxAttempts, int retryStepSeconds) {
        return new FeedbackRuntimeProperties(90, 60, 30, maxAttempts, retryStepSeconds, 30, 600, 2, 4, 30, 500, 8192, 32,
                3600, 5000, 100, 5, 5, 30, 5, 100);
    }

    private static TransportFailure waitTimeoutFailure() {
        return new TransportFailure("MODEL_UNAVAILABLE", "Timed out",
                TransportFault.of(TransportFault.Kind.WAIT_TIMEOUT, 120000));
    }

    private FeedbackModels stallingModel(AtomicInteger calls) {
        return new FeedbackModels() {
            public String modelName() { return "quick-stall"; }
            public String policyHash() { return "quick-stall-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                calls.incrementAndGet();
                throw waitTimeoutFailure();
            }
        };
    }

    @Test
    void quickChatWaitTimeoutResendsOnlyTheStalledBatchAndKeepsCompletedBatches() {
        var store = new MemoryFeedbackJobStore();
        var objects = newObjects();
        var calls = new LinkedHashMap<String, Integer>();
        var modelCalls = new AtomicInteger();
        FeedbackModels models = new FeedbackModels() {
            public String modelName() { return "quick-fixture"; }
            public String policyHash() { return "quick-fixture-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                modelCalls.incrementAndGet();
                String key = input.groups().stream().map(Group::text).sorted().toList().toString();
                if (calls.merge(key, 1, Integer::sum) == 1 && key.contains("第3条评论")) throw waitTimeoutFailure();
                return List.of(new Proposal("T1", "咸蛋黄讨论", "部分观众反馈需要咸蛋黄。", "",
                        input.groups().stream().map(Group::id).toList()));
            }
        };
        var gateFlags = new java.util.concurrent.CopyOnWriteArrayList<Boolean>();
        var gateReasons = new java.util.concurrent.CopyOnWriteArrayList<String>();
        EvaluationFeeGate.install(new EvaluationFeeGate.Admission() {
            public EvaluationFeeGate.Reservation admitChat(String model, String host, long bytes, int max) { return null; }
            public EvaluationFeeGate.Reservation admitVideo(String provider, String path) { return null; }
            public void feedbackFailed(String code, String reason, String stage, boolean compensated) {
                gateFlags.add(compensated);
                gateReasons.add(reason);
            }
        });
        try {
            var execution = new FeedbackPolicy(67108864, 24000, 2, 2000, 16000000, Duration.ofHours(1), Duration.ofSeconds(30));
            var service = new FeedbackAnalysisService(store, objects, snapshotOf(sixCommentUnits()), models, execution,
                    governance(2, 0));
            service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
            var request = quickRequest();
            var job = service.submit(UUID.randomUUID(), owner, request, null);
            for (int i = 0; i < 60 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) service.advance(job.id());
            assertEquals(Phase.READY, store.get(job.id()).phase(),
                    () -> "Job stopped with errorCode=" + store.get(job.id()).errorCode());

            // Three CLASSIFY batches: only the timed-out middle one is re-sent, exactly once.
            assertEquals(4, modelCalls.get(), "three batches plus one controlled re-send");
            assertEquals(1, batchCalls(calls, "第1条评论"), "completed batch 0 must never be re-run");
            assertEquals(2, batchCalls(calls, "第3条评论"), "stalled batch 1 is re-sent once");
            assertEquals(1, batchCalls(calls, "第5条评论"), "batch 2 keeps its single call");

            // The timed-out attempt is recorded as compensated (non-terminal), never sealed.
            assertEquals(List.of(true), gateFlags, "exactly one compensated record for the stalled batch");
            assertFalse(gateReasons.get(0).isBlank());

            var asset = service.asset(job.id(), owner, request);
            assertEquals(1, service.topics(asset).size());
            var root = service.topics(asset).get(0);
            var page = service.read(asset, "originals", root.id(), 0, 10);
            @SuppressWarnings("unchecked")
            var originals = (List<Map<String, Object>>) page.get("originals");
            assertEquals(6, ((Number) page.get("total")).intValue());
            assertEquals(6, originals.size());
            assertEquals(List.of("C:6", "C:5", "C:4", "C:3", "C:2", "C:1"),
                    originals.stream().map(r -> r.get("id")).toList());
        } finally {
            EvaluationFeeGate.clear();
        }
        assertFalse(EvaluationFeeGate.armed());
    }

    private static int batchCalls(Map<String, Integer> calls, String marker) {
        return calls.entrySet().stream().filter(e -> e.getKey().contains(marker)).findFirst().orElseThrow().getValue();
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {"corrected", "still_undeclared", "new_validation_error"})
    void unknownTopicReceivesOneCorrectionWithoutRepeatingAcceptedBatches(String outcome) {
        var store = new MemoryFeedbackJobStore();
        var calls = new LinkedHashMap<String, Integer>();
        var models = new FeedbackModels() {
            public String modelName() { return "correction-fixture"; }
            public String policyHash() { return "correction-fixture-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                String key = input.groups().stream().map(Group::text).sorted().toList().toString();
                int attempt = calls.merge(key, 1, Integer::sum);
                if (key.contains("第3条评论")) {
                    if (attempt == 1) {
                        assertNull(input.correction());
                        throw FeedbackPlanner.assignmentUnknownTopic();
                    }
                    assertEquals(FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC, input.correction().issue());
                    assertEquals(1, input.correction().round());
                    if (outcome.equals("still_undeclared")) throw FeedbackPlanner.assignmentUnknownTopic();
                    if (outcome.equals("new_validation_error")) throw new AgentException("INVALID_ANALYSIS", "fixture");
                }
                return List.of(new Proposal("T1", "原料建议", "观众讨论原料。", "",
                        input.groups().stream().map(Group::id).toList()));
            }
        };
        var execution = new FeedbackPolicy(67108864, 24000, 2, 2000, 16000000, Duration.ofHours(1), Duration.ofSeconds(30));
        var service = new FeedbackAnalysisService(store, newObjects(), snapshotOf(sixCommentUnits()), models,
                execution, governance(3, 0));
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
        var request = quickRequest();
        var job = service.submit(UUID.randomUUID(), owner, request, null);
        for (int i = 0; i < 60 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) service.advance(job.id());

        assertEquals(1, batchCalls(calls, "第1条评论"));
        assertEquals(2, batchCalls(calls, "第3条评论"));
        if (outcome.equals("corrected")) {
            assertEquals(Phase.READY, store.get(job.id()).phase());
            assertEquals(1, batchCalls(calls, "第5条评论"));
            var asset = service.asset(job.id(), owner, request);
            var topic = service.topics(asset).get(0);
            var originals = service.read(asset, "originals", topic.id(), 0, 10);
            assertEquals(6, ((Number) originals.get("total")).intValue());
        } else {
            assertEquals(Phase.FAILED, store.get(job.id()).phase());
            assertEquals(2, calls.size());
        }
    }

    @Test
    void quickChatWaitTimeoutStopsAtTwoAttemptsEvenWhenRuntimeAllowsThree() {
        var store = new MemoryFeedbackJobStore();
        var modelCalls = new AtomicInteger();
        var service = new FeedbackAnalysisService(store, newObjects(), snapshotOf(sixCommentUnits()),
                stallingModel(modelCalls),
                new FeedbackPolicy(67108864, 24000, 2, 2000, 16000000, Duration.ofHours(1), Duration.ofSeconds(30)),
                governance(3, 0));
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
        var job = service.submit(UUID.randomUUID(), owner, quickRequest(), null);
        for (int i = 0; i < 60 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) service.advance(job.id());

        assertEquals(2, modelCalls.get(), "quick chat never exceeds two dispatches for one batch");
        assertEquals(Phase.FAILED, store.get(job.id()).phase());
        assertEquals("ATTEMPTS_EXHAUSTED", store.get(job.id()).errorCode());
    }

    private record Stall(Phase phase, String errorCode, int calls) {}

    private Stall runQuickTimeout(String version, FeedbackRuntimeProperties governance, Instant deadline,
                                  AtomicInteger calls, FeedbackModels models, CancellationToken parent) {
        var store = new MemoryFeedbackJobStore();
        var service = new FeedbackAnalysisService(store, newObjects(), snapshotOf(sixCommentUnits()), models,
                new FeedbackPolicy(67108864, 24000, 80, 2000, 16000000, Duration.ofHours(1), Duration.ofSeconds(30)),
                governance);
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
        var request = new Request(quickRequest().query(), Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY,
                null, null, version);
        var job = service.submit(UUID.randomUUID(), owner, request, null, deadline);
        for (int i = 0; i < 60 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) {
            if (parent == null) service.advance(job.id()); else service.advance(job.id(), parent);
        }
        return new Stall(store.get(job.id()).phase(), store.get(job.id()).errorCode(), calls.get());
    }

    @Test
    void quickChatWaitTimeoutHonoursEveryRefusalAndLeavesLegacyVersionsFrozen() {
        // (1) Runtime allows a single attempt: one call, exhausted, no re-send.
        var calls1 = new AtomicInteger();
        var one = runQuickTimeout(FeedbackCompression.QUICK_CHAT_VERSION, governance(1, 0),
                Instant.now().plusSeconds(60), calls1, stallingModel(calls1), null);
        assertEquals(1, one.calls());
        assertEquals(Phase.FAILED, one.phase());
        assertEquals("ATTEMPTS_EXHAUSTED", one.errorCode());

        // (2) The fee admission explicitly refuses automatic retries: the refusal is reported verbatim.
        var calls2 = new AtomicInteger();
        var gateRows = new java.util.concurrent.CopyOnWriteArrayList<String>();
        EvaluationFeeGate.install(new EvaluationFeeGate.Admission() {
            public EvaluationFeeGate.Reservation admitChat(String model, String host, long bytes, int max) { return null; }
            public EvaluationFeeGate.Reservation admitVideo(String provider, String path) { return null; }
            public EvaluationFeeGate.AnalysisRetry planAnalysisRetry(TransportFault fault,
                    com.tianmu.agent.model.ModelRecovery.CallAttempt attempt, int durableAttempt,
                    int productionMaxAttempts, long remainingMillis) {
                return new EvaluationFeeGate.AnalysisRetry(1, 0, "AUTOMATIC_RETRY_DISABLED", false);
            }
            public void feedbackFailed(String code, String reason, String stage, boolean compensated) {
                gateRows.add(reason + "|" + compensated);
            }
        });
        Stall two;
        try {
            two = runQuickTimeout(FeedbackCompression.QUICK_CHAT_VERSION, governance(2, 0),
                    Instant.now().plusSeconds(60), calls2, stallingModel(calls2), null);
        } finally {
            EvaluationFeeGate.clear();
        }
        assertEquals(1, two.calls(), "a refused compensation must not dispatch twice");
        assertEquals(Phase.FAILED, two.phase());
        assertEquals("AUTOMATIC_RETRY_DISABLED", two.errorCode());
        assertEquals(List.of("AUTOMATIC_RETRY_DISABLED|false"), gateRows);
        assertFalse(EvaluationFeeGate.armed());

        // (3) The backoff no longer fits the remaining deadline: refused by name, not shortened.
        var calls3 = new AtomicInteger();
        var three = runQuickTimeout(FeedbackCompression.QUICK_CHAT_VERSION, governance(2, 10),
                Instant.now().plusSeconds(5), calls3, stallingModel(calls3), null);
        assertEquals(1, three.calls());
        assertEquals(Phase.FAILED, three.phase());
        assertEquals("RETRY_AFTER_BEYOND_WAIT_BUDGET", three.errorCode());

        // (4) A cancelled job is cancelled: no re-send is even considered.
        var calls4 = new AtomicInteger();
        var parent = new CancellationToken();
        FeedbackModels cancelling = new FeedbackModels() {
            public String modelName() { return "quick-stall"; }
            public String policyHash() { return "quick-stall-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                calls4.incrementAndGet();
                parent.cancel(StopReason.USER_CANCELLED);
                throw waitTimeoutFailure();
            }
        };
        var four = runQuickTimeout(FeedbackCompression.QUICK_CHAT_VERSION, governance(2, 0),
                Instant.now().plusSeconds(60), calls4, cancelling, parent);
        assertEquals(1, four.calls());
        assertEquals(Phase.CANCELLED, four.phase());

        // (5) Legacy feedback-v1 keeps its frozen single-attempt behaviour.
        var calls5 = new AtomicInteger();
        var five = runQuickTimeout("feedback-v1", governance(2, 0),
                Instant.now().plusSeconds(60), calls5, stallingModel(calls5), null);
        assertEquals(1, five.calls());
        assertEquals(Phase.FAILED, five.phase());
        assertEquals("NOT_RECOVERABLE_WAIT_TIMEOUT", five.errorCode());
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
                new ReadVideoTranscriptTool(new org.springframework.beans.factory.support.StaticListableBeanFactory().getBeanProvider(TranscriptChatService.class)),
                new AnalyzeVideoContentTool(null, json),
                new QueryDanmakuTool((q, s, c) -> { throw new AssertionError("Unexpected"); }),
                new CreateVideoReportTool(),
                new QueryVideoMetricsTool((q, s) -> { throw new AssertionError("Unexpected"); })
        ));
    }

    @Test
    @SuppressWarnings("unchecked")
    void slice5_quickChatSearchCountsGuidanceOriginalTextAndBatchTiming(@TempDir Path tempDir) {
        var store = new MemoryFeedbackJobStore();
        var objects = new FeedbackObjects(new FileObjectStore(tempDir), new ObjectMapper().findAndRegisterModules());
        var policy = new FeedbackPolicy(67108864, 24000, 10, 2000, 16000000, Duration.ofHours(1), Duration.ofSeconds(30));
        var owner = new AccessScope("t", "u", Set.of(10010L));
        var fixedAt = Instant.parse("2026-11-10T02:00:00Z");
        Instant unitAt = businessDate.minusDays(1).atTime(12, 0).atZone(DanmakuTypes.ZONE).toInstant();
        var units = new ArrayList<Unit>();
        for (int i = 1; i <= 25; i++) {
            String text = i == 1 ? "主评论吐槽折叠寿命，很多人点赞" : "普通评论内容 " + i;
            units.add(new Unit("C:" + i, Source.COMMENT, "" + i, text, "", false, null, "user" + i,
                    unitAt.minusSeconds(100L - i), 100L - i));
        }
        units.add(new Unit("C:101", Source.COMMENT, "101", "直接回复1：我也关心折叠次数",
                "[{\"id\":\"1\",\"text\":\"主评论吐槽折叠寿命，很多人点赞\"}]", false, null, "r1",
                unitAt.minusSeconds(10), 5L));
        units.add(new Unit("C:102", Source.COMMENT, "102", "直接回复2：楼上说得对",
                "[{\"id\":\"1\",\"text\":\"主评论吐槽折叠寿命，很多人点赞\"}]", false, null, "r2",
                unitAt.minusSeconds(9), 4L));
        units.add(new Unit("C:103", Source.COMMENT, "103", "楼中楼三层讨论展开",
                "[{\"id\":\"101\",\"text\":\"直接回复1：我也关心折叠次数\"},{\"id\":\"1\",\"text\":\"主评论吐槽折叠寿命，很多人点赞\"}]",
                false, null, "r3", unitAt.minusSeconds(8), 3L));

        var source = new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {}
            public Receipt export(Request request, AccessScope caller, CallControl control,
                                  java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(units);
                return new Receipt(fixedAt, new Counts(units.size(), 0, 0, 0, units.size()));
            }
        };
        var batchCalls = new java.util.concurrent.atomic.AtomicInteger();
        var models = new FeedbackModels() {
            public String modelName() { return "quick-fixture"; }
            public String policyHash() { return "quick-fixture-h2"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                batchCalls.incrementAndGet();
                return List.of(new Proposal("T1", "折叠讨论", "观众讨论折叠寿命。", "", input.groups().stream().map(Group::id).toList()));
            }
        };
        var service = new FeedbackAnalysisService(store, objects, source, models, policy);
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));
        var req = new Request(new DanmakuTypes.Query(10010L, businessDate.minusDays(1).atStartOfDay(), businessDate.atStartOfDay()),
                Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.QUICK_CHAT_VERSION);
        long t0 = System.nanoTime();
        var job = service.submit(UUID.randomUUID(), owner, req, null);
        for (int i = 0; i < 60 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) {
            service.advance(job.id());
        }
        long elapsedMs = (System.nanoTime() - t0) / 1_000_000L;
        assertEquals(Phase.READY, store.get(job.id()).phase(), () -> store.get(job.id()).errorCode());
        assertTrue(batchCalls.get() >= 2 && elapsedMs < 30_000L);

        var asset = service.asset(job.id(), owner, req);
        var page0 = service.search(asset, "折叠", 0, 10);
        assertTrue(page0.containsKey("top_direct_matches"));
        assertTrue(page0.containsKey("top_context_only_matches"));
        var parentHit = ((List<Map<String, Object>>) page0.get("matches")).stream()
                .filter(m -> "C:1".equals(m.get("id"))).findFirst().orElseThrow();
        assertEquals(2, ((Number) parentHit.get("direct_reply_count")).intValue());
        assertEquals(3, ((Number) parentHit.get("thread_reply_count")).intValue());

        var page1 = service.search(asset, "折叠", 1, 10);
        assertFalse(page1.containsKey("top_direct_matches"));
        assertFalse(page1.containsKey("top_context_only_matches"));

        var orig0 = service.read(asset, "originals", null, 0, 5);
        assertFalse(orig0.containsKey("reading_guidance"));
        var firstOrig = ((List<Map<String, Object>>) orig0.get("originals")).get(0);
        assertEquals(2, ((Number) firstOrig.get("direct_reply_count")).intValue());
        assertEquals(3, ((Number) firstOrig.get("thread_reply_count")).intValue());

        var orig20 = service.read(asset, "originals", null, 20, 5);
        assertTrue(orig20.containsKey("reading_guidance"));

        var origText = service.originalText(asset, null, "C:1", 0, 2048);
        assertEquals("C:1", origText.get("original_id"));
        assertTrue(String.valueOf(origText.get("page")).contains("主评论吐槽折叠寿命，很多人点赞"));
        assertEquals("RESULT_NOT_FOUND", assertThrows(AgentException.class,
                () -> service.originalText(asset, null, "C:99999", 0, 2048)).code());

        var fullReq = new Request(req.query(), req.sources(), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.RERANK_VERSION);
        var fullAsset = new Asset(asset.jobId(), asset.producerRun(), asset.tenantId(), asset.userId(), fullReq,
                asset.snapshot(), asset.roots(), asset.model(), asset.policyHash(), asset.video(), asset.observationCounts());
        assertEquals("REPRESENTATIVE_ONLY", assertThrows(AgentException.class,
                () -> service.originalText(fullAsset, null, "C:1", 0, 2048)).code());
    }

    @Test
    @SuppressWarnings("unchecked")
    void structuredReplyContextSearchIgnoresJsonMetadataExtractsParentProseAndUsesBoundedQueues(@TempDir Path tempDir) {
        var store = new MemoryFeedbackJobStore();
        var objects = new FeedbackObjects(new FileObjectStore(tempDir), new ObjectMapper().findAndRegisterModules());
        var query = new DanmakuTypes.Query(10010L, businessDate.minusDays(1).atStartOfDay(), businessDate.atStartOfDay());
        var req = new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null,
                FeedbackCompression.RANKED_COMMENTS_VERSION);
        Instant unitAt = businessDate.minusDays(1).atTime(12, 0).atZone(DanmakuTypes.ZONE).toInstant();

        var units = new ArrayList<Unit>();
        // C:1 matches reviewer's exact example: reply="同意", ancestor=[{"id":"12345","author":false,"text":"这个视频不错"}]
        units.add(new Unit("C:1", Source.COMMENT, "1", "同意",
                "[{\"id\":\"12345\",\"author\":false,\"text\":\"这个视频不错\"}]",
                false, null, "u1", unitAt.minusSeconds(10), 15L));
        // C:2 has two ancestors both containing "视频" -> must still count as ONE context-only match.
        units.add(new Unit("C:2", Source.COMMENT, "2", "完全赞同",
                "[{\"id\":\"201\",\"author\":false,\"text\":\"前排夸这个视频\"},{\"id\":\"12345\",\"author\":false,\"text\":\"这个视频不错\"}]",
                false, null, "u2", unitAt.minusSeconds(9), 40L));
        // C:3 matches in BOTH own body and ancestor text -> counts once as TEXT (direct), never double-counted.
        units.add(new Unit("C:3", Source.COMMENT, "3", "确实这个视频不错！",
                "[{\"id\":\"12345\",\"author\":false,\"text\":\"这个视频不错\"}]",
                false, null, "u3", unitAt.minusSeconds(8), 25L));
        // C:4 has parentUnavailable=true -> ancestor entry must be ignored.
        units.add(new Unit("C:4", Source.COMMENT, "4", "路过看看",
                "[{\"id\":\"12345\",\"author\":false,\"text\":\"这个视频不错\",\"parentUnavailable\":true}]",
                false, null, "u4", unitAt.minusSeconds(7), 99L));
        // C:5 is legacy plain text context (starting with '[') -> remains searchable.
        units.add(new Unit("C:5", Source.COMMENT, "5", "支持楼上",
                "[旧格式] 这个视频配乐太好了",
                false, null, "u5", unitAt.minusSeconds(6), 30L));

        // Add direct & context units with ties and null likes to test bounded top-8 / top-5 equivalence.
        var allDirect = new ArrayList<Unit>();
        allDirect.add(units.get(2)); // C:3 (likes=25)
        for (int i = 10; i < 35; i++) {
            long likes = (i == 10 || i == 11) ? 500L : (i == 12 ? 300L : (i % 2 == 0 ? 10L + i : -1L));
            Unit u = new Unit("C:" + i, Source.COMMENT, Integer.toString(i), "视频评测片段#" + i, "",
                    false, null, "ud" + i, unitAt.minusSeconds(2), likes < 0 ? null : likes);
            units.add(u);
            allDirect.add(u);
        }
        var allContext = new ArrayList<Unit>();
        allContext.add(units.get(0)); // C:1 (15)
        allContext.add(units.get(1)); // C:2 (40)
        allContext.add(units.get(4)); // C:5 (30)
        for (int i = 50; i < 66; i++) {
            long likes = (i == 50 || i == 51) ? 450L : (i % 3 == 0 ? -1L : 5L + i);
            Unit u = new Unit("C:" + i, Source.COMMENT, Integer.toString(i), "顶楼上 #" + i,
                    "[{\"id\":\"999\",\"author\":true,\"text\":\"这条视频第" + i + "分钟亮眼\"}]",
                    false, null, "uc" + i, unitAt.minusSeconds(1), likes < 0 ? null : likes);
            units.add(u);
            allContext.add(u);
        }

        var service = new FeedbackAnalysisService(store, objects, new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {}
            public Receipt export(Request request, AccessScope caller, CallControl control,
                                  java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(units);
                return new Receipt(fixedAt, new Counts(units.size(), 0, 0, 0, units.size()));
            }
        }, new DemoFeedbackModels(), FeedbackPolicy.defaults());
        service.clock(Clock.fixed(fixedAt, DanmakuTypes.ZONE));

        var job = service.submit(UUID.randomUUID(), owner, req, null);
        service.advance(job.id());
        service.advance(job.id());
        var asset = service.asset(job.id(), owner, req);

        // JSON field names, IDs, booleans, and parentUnavailable text must yield ZERO matches.
        for (String metadataQuery : List.of("author", "12345", "false", "text", "parentUnavailable", "999", "true")) {
            var metaRes = service.search(asset, metadataQuery, 0, 10);
            assertEquals(0, metaRes.get("matched_records"), metadataQuery);
            assertEquals(0, metaRes.get("context_only_matches"), metadataQuery);
            assertTrue(((List<?>) metaRes.get("top_context_only_matches")).isEmpty(), metadataQuery);
        }

        // Exact check on C:1 ("这个视频不错" vs body="同意") via search_feedback(offset=0)
        var niceRes = service.search(asset, "这个视频不错", 0, 10);
        // C:1 (context), C:2 (context), C:3 (direct TEXT + context -> direct only!). C:4 is parentUnavailable -> excluded.
        assertEquals(3, niceRes.get("matched_records"));
        assertEquals(1, niceRes.get("direct_text_matches"));
        assertEquals(2, niceRes.get("context_only_matches"));
        var niceMatches = (List<Map<String, Object>>) niceRes.get("matches");
        var c1Row = niceMatches.stream().filter(m -> "C:1".equals(m.get("id"))).findFirst().orElseThrow();
        assertEquals("REPLY_CONTEXT_ONLY", c1Row.get("match_source"));
        assertEquals("这个视频不错", c1Row.get("match_excerpt"));
        assertFalse(String.valueOf(c1Row.get("match_excerpt")).contains("author"));
        assertFalse(String.valueOf(c1Row.get("match_excerpt")).contains("12345"));
        var c3Row = niceMatches.stream().filter(m -> "C:3".equals(m.get("id"))).findFirst().orElseThrow();
        assertEquals("TEXT", c3Row.get("match_source"));
        assertEquals("确实这个视频不错！", c3Row.get("match_excerpt"));

        // Verify legacy plain-text starting with '[' still matches cleanly.
        var legacyRes = service.search(asset, "配乐太好了", 0, 10);
        assertEquals(1, legacyRes.get("matched_records"));
        var legacyRow = ((List<Map<String, Object>>) legacyRes.get("matches")).get(0);
        assertEquals("C:5", legacyRow.get("id"));
        assertEquals("REPLY_CONTEXT_ONLY", legacyRow.get("match_source"));
        assertTrue(String.valueOf(legacyRow.get("match_excerpt")).contains("配乐太好了"));

        // Verify bounded priority queues match full sorting by (likes desc nulls-last, id asc) across 26 direct / 19 context.
        var videoRes = service.search(asset, "视频", 0, 10);
        var comparator = Comparator.comparing(Unit::likeCount, Comparator.nullsLast(Comparator.reverseOrder()))
                .thenComparing(Unit::id);
        var expectedTopDirectIds = allDirect.stream().sorted(comparator).limit(8).map(Unit::id).toList();
        var expectedTopContextIds = allContext.stream().sorted(comparator).limit(5).map(Unit::id).toList();
        var actualTopDirectIds = ((List<Map<String, Object>>) videoRes.get("top_direct_matches")).stream()
                .map(m -> String.valueOf(m.get("id"))).toList();
        var actualTopContextIds = ((List<Map<String, Object>>) videoRes.get("top_context_only_matches")).stream()
                .map(m -> String.valueOf(m.get("id"))).toList();
        assertEquals(expectedTopDirectIds, actualTopDirectIds);
        assertEquals(expectedTopContextIds, actualTopContextIds);
        assertEquals(allDirect.size(), videoRes.get("direct_text_matches"));
        assertEquals(allContext.size(), videoRes.get("context_only_matches"));
        assertEquals(allDirect.size() + allContext.size(), videoRes.get("matched_records"));
    }
}
