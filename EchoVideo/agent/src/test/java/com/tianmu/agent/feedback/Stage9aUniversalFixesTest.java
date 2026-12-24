package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.adapters.storage.MemoryRunRepository;
import com.tianmu.agent.application.PreparationContextResolver;
import com.tianmu.agent.application.ResourceSelection;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.faq.ClasspathFaqPort;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.hook.HookDispatcher;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.query.VideoPagePort;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.tool.ToolCatalog;
import io.opentelemetry.api.OpenTelemetry;
import org.springframework.core.io.ClassPathResource;
import org.springframework.test.util.ReflectionTestUtils;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.AgentTypes.ToolCall;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.tool.ToolArguments;
import com.tianmu.agent.tool.ToolContext;
import com.tianmu.agent.tool.builtin.GenerateFeedbackReportTool;
import com.tianmu.agent.tool.builtin.ReadSkillTool;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Path;
import java.time.*;
import java.util.*;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class Stage9aUniversalFixesTest {
    private static final ZoneId ZONE = ZoneId.of("Asia/Shanghai");
    private static final LocalDate BUSINESS_DATE = LocalDate.of(2026, 11, 10);
    private static final Instant FIXED_AT = Instant.parse("2026-11-10T02:00:00Z");
    private static final ZonedDateTime FIXED_ZONE = FIXED_AT.atZone(ZONE);
    @TempDir Path tempDir;

    @Test
    void spokenDashAndChineseNumeralDatesStayExplicit() {
        var dotted = DanmakuReportTask.parse("视频10001 10.20-11.9 的评论和弹幕", BUSINESS_DATE, FIXED_ZONE);
        assertEquals(LocalDateTime.parse("2026-10-20T00:00"), dotted.start());
        assertEquals(LocalDateTime.parse("2026-11-10T00:00"), dotted.end());

        var dottedZero = DanmakuReportTask.parse("视频10001 10.02-10.09 的评论和弹幕", BUSINESS_DATE, FIXED_ZONE);
        assertEquals(LocalDateTime.parse("2026-10-02T00:00"), dottedZero.start());
        assertEquals(LocalDateTime.parse("2026-10-10T00:00"), dottedZero.end());
        assertThrows(IllegalArgumentException.class,
                () -> DanmakuReportTask.parse("视频10001 10.02-11.9 的评论和弹幕", BUSINESS_DATE, FIXED_ZONE));

        var chinese = DanmakuReportTask.parse("视频10001 十一月三号～十一月九号 的评论和弹幕", BUSINESS_DATE, FIXED_ZONE);
        assertEquals(LocalDateTime.parse("2026-11-03T00:00"), chinese.start());
        assertEquals(LocalDateTime.parse("2026-11-10T00:00"), chinese.end());
        assertThrows(IllegalArgumentException.class, () -> TaskTimeText.normalize("十一月三号"));

        assertTrue(TaskTimeText.hasTime("十一月三号到九号"));
        assertEquals("视频10001 的评论", TaskTimeText.withoutTime("视频10001 十一月三号到九号 的评论").replaceAll("\\s+", " "));
    }

    @Test
    void sourceGrammarStripsQuotesCostWordsAndMixedClausesWithoutOverReading() {
        var expected = Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.DANMAKU);
        for (String query : List.of(
                "视频10010 从2026-11-01到2026-11-09 只看评论弹幕，别花钱看视频画面，出一份观众报告",
                "视频10010 从2026-11-01到2026-11-09 光看评论弹幕，别看视频，出一份观众报告")) {
            var spec = TaskMeaning.defaults().resolve(query, BUSINESS_DATE, FIXED_AT);
            assertEquals(expected, spec.reading().sources(), query);
        }

        var all = TaskMeaning.defaults().resolve(
                "视频10010 从2026-11-01到2026-11-09 观众原话说“别看视频只看弹幕”，帮我按三来源分析",
                BUSINESS_DATE, FIXED_AT);
        assertEquals(EnumSet.allOf(AnalysisContract.Source.class), all.reading().sources());

        var positiveVision = TaskMeaning.defaults().resolve(
                "视频10010 从2026-11-01到2026-11-09 不是不让看视频画面，而是想结合画面配图对照评论",
                BUSINESS_DATE, FIXED_AT);
        assertTrue(positiveVision.reading().sources().contains(AnalysisContract.Source.VIDEO));

        assertEquals("AMBIGUOUS_ANALYSIS_SOURCES", assertThrows(AgentException.class,
                () -> TaskMeaning.defaults().resolve("视频10010 的观众报告，不是不看视频", BUSINESS_DATE, FIXED_AT)).code());

        var visualConflict = assertThrows(AgentException.class, () -> TaskMeaning.defaults().resolve(
                "《某个节目》近7天只要统计评论区和弹幕，万万别去读视频画面；顺便告诉我片尾出现的那个绿色怪物长啥样。",
                BUSINESS_DATE, FIXED_AT));
        assertEquals("AMBIGUOUS_ANALYSIS_SOURCES", visualConflict.code());
        assertTrue(visualConflict.getMessage().contains("片尾"), visualConflict.getMessage());
    }

    @Test
    void discoveryAndTitleSearchHandleSpokenOrderAndCurrencyGenerically() {
        assertEquals("小鸭", VideoDiscovery.request("分析我上周那个小鸭视频的评论", LocalDate.of(2026, 11, 3)).orElseThrow().query());
        assertEquals("第3期", VideoDiscovery.candidateSearch("顺道把第3期也找出来看看评价", BUSINESS_DATE).orElseThrow().query());
        assertEquals("苹果", VideoDiscovery.candidateSearch("这期苹果评测最近7天评价怎么样", BUSINESS_DATE).orElseThrow().query());
    }

    @Test
    void focusExtractorKeepsGenericPainPointsAndDropsShellWords() {
        String pain = ReportFocusExtractor.extract("视频10001 最近7天 重点说说大家到底卡在哪一步，除了抽奖水贴以外的真实翻车问题");
        assertTrue(pain.contains("卡在哪"), pain);
        assertTrue(pain.contains("翻车"), pain);
        assertFalse(pain.contains("视频10001"), pain);

        String filtered = ReportFocusExtractor.extract("视频10001 最近7天 别管抽奖水贴和广告，只看真实吐槽");
        assertTrue(filtered.contains("真实吐槽"), filtered);
        assertEquals("", ReportFocusExtractor.extract("视频10001 最近7天 全面一点，做一份综合报告"));
        assertEquals("", ReportFocusExtractor.extract(
                "某道菜近7天复盘报告，我不是说不看画面，只是想把评论和弹幕放在前面重点说，画面也帮我带上。"));
    }

    @Test
    void focusKeepsTheTimestampAfterRemovingCombinedSources() {
        String focus = ReportFocusExtractor.extract(
                "某设备近7天评论弹幕加画面的报告，另外必须帮我重点确认7分36秒画面上的过热数字是不是和大家吐槽的一致");
        assertFalse(focus.contains("加画"), focus);
        assertTrue(focus.contains("7分36秒"), focus);
    }

    @Test
    void videoNumbersAndMixedSecondaryRequestsAreHandledAsBoundaries() {
        assertTrue(DanmakuTarget.matcher("视频号12345").find());
        assertTrue(DanmakuTarget.matcher("视频编号为12345").find());
        assertTrue(DanmakuTarget.matcher("视频序号12345").find());
        assertFalse(DanmakuTarget.matcher("视频2026年11月3日的留言").find());

        String mixed = "视频10001 2026-11-01到2026-11-09 的评论出个报告，同时把点赞数、投币数也统计一下";
        var parsed = DanmakuReportTask.parse(mixed, BUSINESS_DATE, FIXED_ZONE);
        assertEquals(LocalDateTime.parse("2026-11-01T00:00"), parsed.start());
        assertFalse(AnalysisSourceSelection.stripMixedSecondaryClauses(mixed).contains("点赞数"));
        assertFalse(AnalysisSourceSelection.mixedBoundaryNotice(mixed).isBlank());
        assertTrue(AnalysisSourceSelection.mixedBoundaryNotice("视频10001 2026-11-01到2026-11-09 的评论出个报告").isBlank());
    }

    @Test
    void quickBatchesBalanceTheTailOnlyWhenEveryStoredInputFits() {
        var objects = new FeedbackObjects(new FileObjectStore(tempDir), new ObjectMapper().findAndRegisterModules());
        var policy = FeedbackPolicy.defaults();
        var planner = new FeedbackPlanner(objects, policy);
        var query = new DanmakuTypes.Query(10010L, BUSINESS_DATE.minusDays(7).atStartOfDay(), BUSINESS_DATE.atStartOfDay());
        var request = new Request(query, Set.of(FeedbackAnalysis.Source.COMMENT), Grounding.FEEDBACK_ONLY,
                null, null, FeedbackCompression.QUICK_CHAT_VERSION);
        for (int copies : List.of(1, 900)) {
            var units = new ArrayList<Unit>();
            for (int i = 0; i < copies + 80; i++) {
                String id = Long.toString(1_000_000_000_000_000_000L + i);
                units.add(new Unit("C:" + id, FeedbackAnalysis.Source.COMMENT, id, "独立观点" + Math.max(0, i - copies + 1),
                        "", false, null, "viewer", FIXED_AT.minusSeconds(86400), 1L));
            }
            var collector = planner.collector(UUID.randomUUID(), request);
            collector.accept(units);
            var planned = collector.finish(new FeedbackSnapshotPort.Receipt(FIXED_AT, new Counts(units.size(),0,0,0,1)));
            var parts = planned.inputs().stream().map(blob -> objects.get(blob, FeedbackModels.Input.class)).toList();
            assertEquals(2, parts.size());
            if (copies == 1) assertEquals(List.of(41,40), parts.stream().map(p -> p.groups().size()).toList());
            else assertTrue(parts.get(0).groups().size() < 41, "large first group prevents equal partition");
            for (var part : parts) assertTrue(objects.bytes(part) <= policy.batchBytes());
            assertEquals(units.stream().map(Unit::id).toList(), parts.stream().flatMap(p -> p.groups().stream())
                    .flatMap(g -> g.originalIds().stream()).toList());
        }
    }

    @Test
    void largeQuickChatGroupsAreSampledDeterministicallyButAllOriginalsRemain() {
        var json = new ObjectMapper().findAndRegisterModules();
        var objects = new FeedbackObjects(new FileObjectStore(tempDir), json);
        var planner = new FeedbackPlanner(objects, FeedbackPolicy.defaults());
        var query = new DanmakuTypes.Query(10010L, BUSINESS_DATE.minusDays(7).atStartOfDay(), BUSINESS_DATE.atStartOfDay());
        var request = new Request(query, Set.of(FeedbackAnalysis.Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null,
                FeedbackCompression.QUICK_CHAT_VERSION);
        var collector = planner.collector(UUID.randomUUID(), request);
        var at = BUSINESS_DATE.minusDays(1).atTime(12, 0).atZone(DANMAKU_ZONE()).toInstant();
        var units = new ArrayList<Unit>();
        for (int i = 1; i <= 400; i++) {
            units.add(new Unit("C:" + i, FeedbackAnalysis.Source.COMMENT, String.valueOf(i), "第" + i + "条独立观点评论内容", "",
                    false, null, "u" + i, at.plusSeconds(i), (long) (i == 400 ? 999 : i % 7)));
        }
        collector.accept(units);
        var planned = collector.finish(new FeedbackSnapshotPort.Receipt(FIXED_AT, new Counts(400, 0, 0, 0, 400)));
        assertEquals(400, planned.snapshot().counts().total());
        assertTrue(planned.inputs().size() <= 4, "groups must converge to at most four default batches");
        long plannedMessages = 0;
        boolean topLiked = false;
        for (var blob : planned.inputs()) {
            var input = objects.get(blob, FeedbackModels.Input.class);
            plannedMessages += input.groups().stream().mapToLong(FeedbackModels.Group::messages).sum();
            topLiked |= input.groups().stream().anyMatch(g -> g.text().contains("第400条"));
        }
        assertEquals(320, plannedMessages);
        assertTrue(topLiked, "highest-liked group must enter the first planned batch");
    }

    @Test
    void mixedQuickChatSamplesLaterPlaybackAndPublicationTimes() {
        var objects = new FeedbackObjects(new FileObjectStore(tempDir), new ObjectMapper().findAndRegisterModules());
        var planner = new FeedbackPlanner(objects, FeedbackPolicy.defaults());
        var query = new DanmakuTypes.Query(42L, BUSINESS_DATE.minusDays(7).atStartOfDay(), BUSINESS_DATE.atStartOfDay());
        var request = new Request(query, Set.of(FeedbackAnalysis.Source.COMMENT, FeedbackAnalysis.Source.DANMAKU),
                Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.QUICK_CHAT_VERSION);
        var collector = planner.collector(UUID.randomUUID(), request);
        Instant start = query.start().atZone(DANMAKU_ZONE()).toInstant();
        var units = new ArrayList<Unit>();
        var lateCommentIds = new HashSet<String>();
        for (int i = 0; i < 500; i++) {
            String originalId = String.valueOf(i + 1);
            String id = "C:" + originalId;
            Instant published = start.plusSeconds(i * 1_200L);
            units.add(new Unit(id, FeedbackAnalysis.Source.COMMENT, originalId,
                    "第" + i + "位观众给出了详细解释和自己的实际体验", "",
                    false, null, id, published, 500L - i));
            if (published.isAfter(start.plus(Duration.ofDays(6)))) lateCommentIds.add(id);
        }
        for (int i = 0; i < 120; i++) {
            String originalId = String.valueOf(i + 1);
            String id = "D:" + originalId;
            boolean repeated = i < 40;
            int group = repeated ? i / 2 : i;
            long playbackMs = repeated ? group * 20_000L : 430_000L + (i - 40) * 770_000L / 79;
            units.add(new Unit(id, FeedbackAnalysis.Source.DANMAKU, originalId,
                    "第" + group + "组弹幕", "", false, playbackMs, id, start, null));
        }

        collector.accept(units);
        var planned = collector.finish(new FeedbackSnapshotPort.Receipt(FIXED_AT, new Counts(500, 120, 0, 0, 620)));
        assertTrue(planned.inputs().size() <= 4);
        var groups = planned.inputs().stream().map(blob -> objects.get(blob, FeedbackModels.Input.class))
                .flatMap(input -> input.groups().stream()).toList();
        assertEquals(320, groups.size());
        var danmaku = groups.stream().filter(group -> group.source() == FeedbackAnalysis.Source.DANMAKU).toList();
        assertEquals(80, danmaku.size());
        assertTrue(danmaku.stream().anyMatch(group -> group.playbackMs() > 420_000L));
        assertTrue(groups.stream().filter(group -> group.source() == FeedbackAnalysis.Source.COMMENT)
                .flatMap(group -> group.originalIds().stream()).anyMatch(lateCommentIds::contains));
    }

    @Test
    void semanticSingleOwnedVideoPassesDirectlyWithHostAuthorization() {
        var scope = new AccessScope("t", "u", Set.of(10013L), "", Set.of(10013L));
        var model = new PreparationModelPort() {
            public Intent intent(Input input, CallControl control) { return Intent.UNKNOWN; }
            public IntentRecognition recognizeIntent(Input input, CallControl control) {
                return new IntentRecognition(Intent.UNKNOWN, null, List.of(), input.intentCandidates());
            }
            public Understanding understand(Input input, CallControl control) { return Understanding.proceed(Map.of(), null); }
            public List<Long> matchOwnedVideos(Input input, List<VideoSearchPort.Candidate> candidates, CallControl control) {
                assertEquals(List.of("10013"), candidates.stream().map(VideoSearchPort.Candidate::videoId).toList());
                return List.of(10013L);
            }
            public Emotion emotion(Input input, CallControl control) { return Emotion.NEUTRAL; }
        };
        VideoSearchPort search = (request, owner, control) -> request.query().isBlank()
                ? new VideoSearchPort.Page(List.of(new VideoSearchPort.Candidate("10013",
                        "葱烧豆腐家常做法教学", 61_000L, Instant.parse("2026-10-30T02:00:00Z"))), 1, false)
                : new VideoSearchPort.Page(List.of(), 0, false);
        VideoPagePort pages = (videoId, owner) -> new VideoPagePort.Page("10013", "葱烧豆腐家常做法教学", 61_000L, "", "u");
        var policy = new PreparationPolicy(Duration.ofMillis(300), Duration.ofSeconds(8), Duration.ofSeconds(8),
                Duration.ofSeconds(8), false, false, true);
        var tracer = OpenTelemetry.noop().getTracer("stage9a-semantic");
        var faq = new ClasspathFaqPort(new ClassPathResource("faq/business.json"), null);
        try (var harness = new RuntimeHarness(tracer, new HookDispatcher(List.of(), tracer));
             var prep = new PreparationService(faq, model, policy, harness,
                     List.of(new MetricQueryReadiness(), new AudienceReportSpecificationResolver(),
                             new DanmakuReportSpecificationResolver(), new CreatorInteractionTask(),
                             new CommentAnalysisReadiness(), new VideoContentReadiness()),
                     TaskMeaning.defaults(), null)) {
            prep.businessClock(Clock.fixed(FIXED_AT, ZONE));
            ReflectionTestUtils.setField(prep, "contextResolver", new PreparationContextResolver(pages, search));
            ReflectionTestUtils.setField(prep, "intentCandidates",
                    new IntentCandidateCatalog(new SkillCatalog(), new ToolCatalog()));
            var repo = new MemoryRunRepository();
            repo.businessClock(Clock.fixed(FIXED_AT, ZONE));
            var run = repo.create("分析小鸭的观众反馈，帮我捋个明白", scope, null, null, null, null).run();
            run.start();
            run.memory(repo.memory(run));
            var result = prep.prepare(run, run.query());
            assertEquals(Route.HARNESS, result.route());
            var spec = result.request().specification();
            assertEquals("audience.report", spec.type());
            assertEquals(10013L, ((Number) spec.conditions().get("video_id")).longValue());
            assertEquals("video_discovery", spec.provenance().get("video_id"));
            assertEquals("VIDEO_DISCOVERY", result.request().resolution().reason());
        }
    }

    @Test
    void toolPreflightsTurnRecoverableMistakesIntoCorrectableArguments() {
        var context = mock(ToolContext.class);
        when(context.skillResources("video-metrics")).thenReturn(List.of(Map.of("name", "metric-semantics")));
        var readSkill = new ReadSkillTool();
        var bad = readSkill.preflight(new ToolCall("read_skill", Map.of("name", "video-metrics", "resource", "missing-reference")), context);
        assertFalse(bad.valid());
        assertEquals(ToolArguments.Problem.SKILL_RESOURCE, bad.issues().get(0).code());
        assertTrue(readSkill.preflight(new ToolCall("read_skill", Map.of("name", "video-metrics", "resource", "metric-semantics")), context).valid());

        var report = new GenerateFeedbackReportTool();
        var commentOnly = new AnalysisContract(Set.of(AnalysisContract.Source.COMMENT), true);
        when(context.analysisContract()).thenReturn(commentOnly);
        when(context.feedbackVisionFallbackAvailable()).thenReturn(false);
        var mismatch = report.preflight(new ToolCall("generate_feedback_report",
                Map.of("materials_id", "m1", "video_evidence_id", "v1")), context);
        assertFalse(mismatch.valid());
        assertEquals(ToolArguments.Problem.EVIDENCE_SELECTION, mismatch.issues().get(0).code());
        when(context.feedbackVisionFallbackAvailable()).thenReturn(true);
        assertTrue(report.preflight(new ToolCall("generate_feedback_report",
                Map.of("materials_id", "m1", "video_evidence_id", "v1")), context).valid());
        when(context.feedbackVisionFallbackAvailable()).thenReturn(false);
        var videoContract = new AnalysisContract(Set.of(AnalysisContract.Source.VIDEO, AnalysisContract.Source.COMMENT), true);
        when(context.analysisContract()).thenReturn(videoContract);
        assertTrue(report.preflight(new ToolCall("generate_feedback_report", Map.of("materials_id", "m1")), context).valid());
    }

    private static ZoneId DANMAKU_ZONE() { return DanmakuTypes.ZONE; }
}
