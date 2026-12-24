package com.tianmu.agent.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.adapters.storage.MemoryRunRepository;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.AnalysisContract.Source;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.faq.ClasspathFaqPort;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.hook.HookDispatcher;
import com.tianmu.agent.harness.hook.TransformDispatcher;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.query.VideoPagePort;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.CancellationToken;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.tool.ToolCatalog;
import io.opentelemetry.api.OpenTelemetry;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class Stage7bQuickChatNudgeTest {

    private static final LocalDate BUSINESS_DATE = LocalDate.of(2026, 11, 10);
    private static final Instant FIXED_AT = Instant.parse("2026-11-10T02:00:00Z");
    private static final Clock FIXED_CLOCK = Clock.fixed(FIXED_AT, DanmakuTypes.ZONE);
    private static final String O134_TURN1 = "咸蛋黄鲜虾豆腐10月14号到11月9号评论区到底有没有人吐槽不放咸蛋黄不行？翻两三条最赞原话告诉我大概情况就行。";
    private static final String VIDEO_10010_TITLE = "咸蛋黄鲜虾豆腐 | 软嫩咸香、鲜掉眉毛";

    @Test
    void quickChatAndExplicitDeclineAreProperlySeparated() {
        List<String> quickChats = List.of(
                "咸蛋黄鲜虾豆腐10月14号到11月9号评论区到底有没有人吐槽不放咸蛋黄不行？翻两三条最赞原话告诉我大概情况就行。",
                "佳能R5 Mark II最近一周大概有多少人提到过热关机这个问题？有说比我片里写的还严重吗，简单回我两句。",
                "iPhone 18 Pro那期过去7天评论区抽奖刷屏大概占了多少啊？里面是不是混了假冒送手机的骗子贴？",
                "红警第一集近一个月底下大家有没有觉得那个军官形象长得很像鲍里斯本人？用一两句话说说情况。"
        );
        for (String q : quickChats) {
            assertTrue(AnalysisSourceSelection.isQuickChatFeedback(q), q);
            assertFalse(AnalysisSourceSelection.explicitlyDeclinesReport(q), q);
        }

        // Thematic report requests (O133/O135/O137/O139) and oral reports (O001/O006/O018) must NOT enter quick chat
        for (String full : List.of(
                "咸蛋黄鲜虾豆腐从10月14号到11月9号，大伙儿按菜谱做都卡在哪些步骤、分别怎么避坑？结合做菜画面系统帮我盘一遍。",
                "最近一周佳能R5 Mark II大家集中在哪些地方踩坑不满意？对照着视频里的实测片段给我系统理清楚。",
                "帮我瞄一眼前7天佳能R5二代那期评论区和弹幕，大家到底都在杠什么呀？"
        )) {
            assertFalse(AnalysisSourceSelection.isQuickChatFeedback(full), full);
        }

        // O089 explicit decline must suppress nudge
        String o089 = "时间按10月25号到11月9号吧，对了也不用出大网页，直接聊天框里用几句话告诉我大家主要讨论什么就行。";
        assertTrue(AnalysisSourceSelection.explicitlyDeclinesReport(o089));
        assertTrue(AnalysisSourceSelection.isQuickChatFeedback(o089));
    }

    @Test
    void reportCandidateTurnsQuickChatIntoNoReportTaskAndNudgeUpgradesOnFollowup() {
        var meaning = TaskMeaning.defaults();
        var scope = new AccessScope("t", "u", Set.of(10005L, 10010L), "", Set.of(10005L, 10010L));
        var cAudience = new IntentCandidate("audience-report", "Report", "Audience report", "", "audience-report",
                Set.of("analyze_feedback"), List.of(), Intent.DANMAKU_REPORT);
        var cComment = new IntentCandidate("comment-analysis", "Comments", "Comment analysis", "", "comment-analysis",
                Set.of("analyze_feedback"), List.of(), Intent.DANMAKU_REPORT);

        String q134 = "视频10010 10月14号到11月9号评论区到底有没有人吐槽不放咸蛋黄不行？翻两三条最赞原话告诉我大概情况就行。";
        var spec134 = meaning.reportCandidate(
                new Input(q134, BUSINESS_DATE, scope, MemoryTypes.View.empty(), FIXED_AT, List.of(cAudience, cComment)),
                new IntentRecognition(Intent.DANMAKU_REPORT, "audience-report", List.of(), List.of(cAudience, cComment)),
                null, null).orElseThrow();
        assertFalse(spec134.reading().reportRequired());
        assertEquals(Set.of(Source.COMMENT), spec134.reading().sources());
        assertEquals("", spec134.reading().reportFocus());

        // User follows up with the nudge reply "好，帮我生成报告"
        var memory = MemoryTypes.View.empty().withContext(null, new MemoryTypes.Focus(q134, UUID.randomUUID(), "10010", spec134));
        var upgraded = meaning.resolve("好，帮我生成报告", BUSINESS_DATE, FIXED_AT, memory);
        assertEquals("audience.report", upgraded.type());
        assertTrue(upgraded.reading().reportRequired());
        assertEquals(10010L, ((TaskConditions.Report) upgraded.typed()).query().videoId());
    }

    @Test
    void deliveryServiceAppendsQuickChatNudgeOnlyWhenAllFiveConditionsHold() {
        var tracer = OpenTelemetry.noop().getTracer("test");
        var hooks = new HookDispatcher(List.of(), tracer);
        var transforms = new TransformDispatcher(List.of(), tracer, new ObjectMapper().findAndRegisterModules());
        try (var harness = new RuntimeHarness(tracer, hooks, transforms)) {
            var delivery = new DeliveryService(harness);
            var scope = new AccessScope("t", "u", Set.of(10010L), "", Set.of(10010L));
            var meaning = TaskMeaning.defaults();

            // 1. Positive case: quick chat comment analysis with real feedback evidence -> appends nudge
            String qQuick = "视频10010 从2026-11-01到2026-11-09 评论区到底有没有人吐槽不放咸蛋黄不行？翻两三条最赞原话告诉我大概情况就行。";
            var quickSpec = meaning.resolve("分析视频10010 从2026-11-01到2026-11-09 的评论，不用生成报告", BUSINESS_DATE, FIXED_AT);
            var run1 = bindSpecRun(scope, qQuick, quickSpec);
            var ev1 = registerFeedbackEvidence(run1, scope, 10010L, false);
            delivery.answer(run1, new Answer("有几位观众提到不放咸蛋黄味道差很多，建议按原方做。", List.of(ev1.id())), delivery.reserve(run1), StopReason.ANSWER);
            var ans1 = run1.snapshot().answer();
            assertTrue(ans1.text().contains("如果需要完整报告"));
            assertEquals(ans1.text().indexOf("帮我生成报告"), ans1.text().lastIndexOf("帮我生成报告"));
            assertTrue(ans1.text().endsWith(DeliveryService.QUICK_CHAT_REPORT_NUDGE));

            // 2. O089 explicit decline ("不用出大网页") -> NEVER appends nudge
            String qDecline = "视频10010 从2026-11-01到2026-11-09 不用出大网页，直接聊天框里用几句话告诉我大家主要讨论什么就行。";
            var declineSpec = meaning.resolve("视频10010 从2026-11-01到2026-11-09 观众报告，不用出大网页", BUSINESS_DATE, FIXED_AT);
            assertFalse(declineSpec.reading().reportRequired());
            var run2 = bindSpecRun(scope, qDecline, declineSpec);
            var ev2 = registerFeedbackEvidence(run2, scope, 10010L, false);
            delivery.answer(run2, new Answer("大家主要围绕调味咸淡和火候讨论。", List.of(ev2.id())), delivery.reserve(run2), StopReason.ANSWER);
            var ans2 = run2.snapshot().answer();
            assertFalse(ans2.text().contains("帮我生成报告"));

            // 3. Report already generated (artifact present) -> NEVER appends nudge
            var noReportSpec3 = new TaskTypes.Specification(declineSpec.type(), declineSpec.conditions(), declineSpec.provenance(), new AnalysisContract(Set.of(Source.COMMENT), false));
            var run3 = bindSpecRun(scope, "帮我快速看看视频10010 评论", noReportSpec3);
            var ev3 = registerFeedbackEvidence(run3, scope, 10010L, true);
            delivery.answer(run3, new Answer("已为你梳理好了反馈重点。", List.of(ev3.id())), delivery.reserve(run3), StopReason.ANSWER);
            var ans3 = run3.snapshot().answer();
            assertFalse(ans3.text().contains("帮我生成报告"));

            // 4. Text already contains nudge wording -> NEVER duplicates
            var run4 = bindSpecRun(scope, qQuick, quickSpec);
            var ev4 = registerFeedbackEvidence(run4, scope, 10010L, false);
            delivery.answer(run4, new Answer("有几位吐槽咸蛋黄，如需我可以帮你生成报告。", List.of(ev4.id())), delivery.reserve(run4), StopReason.ANSWER);
            var ans4 = run4.snapshot().answer();
            assertFalse(ans4.text().endsWith(DeliveryService.QUICK_CHAT_REPORT_NUDGE));

            // 5. Wrong task type (video.content) -> NEVER appends nudge
            var videoSpec = meaning.resolve("视频10010讲了什么", BUSINESS_DATE, FIXED_AT);
            var run5 = bindSpecRun(scope, "视频10010讲了什么", videoSpec);
            var evVideo = new Evidence("ev-v", run5.id, scope, null, null, new VideoContent.Facts(
                    "video-content-v1", 10010L, "s1", 0L, 60000L, "演示葱烧咸蛋黄虾仁豆腐制作过程。", List.of(), "", "SAMPLED_FRAMES", List.of(0L), "m", Instant.now()));
            run5.execution().evidence().put(evVideo);
            delivery.answer(run5, new Answer("这条视频展示了做菜流程。", List.of(evVideo.id())), delivery.reserve(run5), StopReason.ANSWER);
            var ans5 = run5.snapshot().answer();
            assertFalse(ans5.text().contains("帮我生成报告"));
        }
    }

    @Test
    void titleDiscoveredQuickChatBackfillsFocusVideoIdAndUpgradesToReportAtZeroPrepCalls() {
        var scope = new AccessScope("eval", "1001", Set.of(10005L, 10010L), "", Set.of(10005L, 10010L));
        var repo = new MemoryRunRepository();
        repo.businessClock(FIXED_CLOCK);
        var model = new CountingCommentPrepModel();
        var tracer = OpenTelemetry.noop().getTracer("stage8b-focus-test");
        try (var harness = new RuntimeHarness(tracer, new HookDispatcher(List.of(), tracer));
             var prep = newPreparationService(repo, model, harness, video10010PagePort(), video10010SearchPort())) {

            // Turn 1: O134 exact prompt by title only (no "视频10010", page = null)
            var run1 = repo.create(O134_TURN1, scope, null, null, null, null).run();
            run1.start();
            var res1 = prep.prepare(run1, run1.query());
            assertEquals(Route.HARNESS, res1.route());
            var spec1 = res1.request().specification();
            assertEquals("comments.analysis", spec1.type());
            assertEquals(10010L, spec1.conditions().get("video_id"));
            assertFalse(spec1.reading().reportRequired());
            assertEquals(Set.of(Source.COMMENT), spec1.reading().sources());
            assertNotNull(run1.memory().focus());
            assertEquals("10010", run1.memory().focus().referenceVideoId());
            run1.prepared(res1);
            run1.succeed(new Answer("评论区并非吐槽不放不行，反而有高赞建议不放咸蛋黄更好。", List.of()));

            // Turn 2: same-session upgrade "好，帮我生成报告" -> 0 prep LLM calls straight to HARNESS
            model.calls.set(0);
            var run2 = repo.create("好，帮我生成报告", scope, run1.sessionId, null, null, null).run();
            run2.start();
            var storedBeforeTurn2 = repo.memory(run2).focus();
            assertNotNull(storedBeforeTurn2);
            assertEquals("10010", storedBeforeTurn2.referenceVideoId());

            var res2 = prep.prepare(run2, run2.query());
            assertEquals(0, model.calls.get());
            assertEquals(Route.HARNESS, res2.route());
            var spec2 = res2.request().specification();
            assertEquals("audience.report", spec2.type());
            assertTrue(spec2.reading().reportRequired());
            assertEquals(10010L, spec2.conditions().get("video_id"));
            assertEquals("2026-10-14T00:00", spec2.conditions().get("start"));
            assertEquals("2026-11-10T00:00", spec2.conditions().get("end"));
            assertEquals(Set.of(Source.COMMENT), spec2.reading().sources());
        }
    }

    @Test
    void legacyNullReferenceVideoIdAndBareUpgradePhraseReachHarnessAtZeroPrepCalls() {
        var scope = new AccessScope("eval", "1001", Set.of(10010L), "", Set.of(10010L));
        var legacySpec = new TaskTypes.Specification(
                "comments.analysis",
                Map.of("video_id", 10010L, "start", "2026-10-14T00:00", "end", "2026-11-10T00:00"),
                Map.of("video_id", "video_discovery", "start", "server_parsed", "end", "server_parsed"),
                new AnalysisContract(Set.of(Source.COMMENT), false)
        );
        var tracer = OpenTelemetry.noop().getTracer("stage8b-legacy-focus-test");

        for (String followup : List.of("好，帮我生成报告", "帮我生成报告")) {
            var repo = new MemoryRunRepository();
            repo.businessClock(FIXED_CLOCK);
            var model = new CountingCommentPrepModel();
            try (var harness = new RuntimeHarness(tracer, new HookDispatcher(List.of(), tracer));
                 var prep = newPreparationService(repo, model, harness, video10010PagePort(), video10010SearchPort())) {

                var run1 = repo.create(O134_TURN1, scope, null, null, null, null).run();
                run1.start();
                // Simulate a pre-fix persisted Focus whose referenceVideoId is still null while task holds video_id=10010
                repo.focus(run1, new MemoryTypes.Focus(O134_TURN1, run1.id, null, legacySpec));
                run1.succeed(new Answer("评论区主要在讨论不放咸蛋黄是否更好。", List.of()));

                model.calls.set(0);
                var run2 = repo.create(followup, scope, run1.sessionId, null, null, null).run();
                run2.start();
                assertNull(repo.memory(run2).focus().referenceVideoId());

                var res2 = prep.prepare(run2, run2.query());
                assertEquals(0, model.calls.get(), followup);
                assertEquals(Route.HARNESS, res2.route(), followup);
                var spec2 = res2.request().specification();
                assertEquals("audience.report", spec2.type(), followup);
                assertTrue(spec2.reading().reportRequired(), followup);
                assertEquals(10010L, spec2.conditions().get("video_id"), followup);
                assertEquals("2026-10-14T00:00", spec2.conditions().get("start"), followup);
                assertEquals("2026-11-10T00:00", spec2.conditions().get("end"), followup);
                assertEquals(Set.of(Source.COMMENT), spec2.reading().sources(), followup);
                assertEquals("10010", run2.memory().focus().referenceVideoId(), followup);
            }
        }
    }

    @Test
    void backfilledFocusVideoIdEnablesPriorVideoTitleLookupForPureEpisodeFollowup() {
        var scope = new AccessScope("eval", "1001", Set.of(10010L), "", Set.of(10010L));
        var repo = new MemoryRunRepository();
        repo.businessClock(FIXED_CLOCK);
        var model = new CountingCommentPrepModel();
        var resolver = new PreparationContextResolver(video10010PagePort(), video10010SearchPort());
        var tracer = OpenTelemetry.noop().getTracer("stage8b-prior-title-test");
        try (var harness = new RuntimeHarness(tracer, new HookDispatcher(List.of(), tracer));
             var prep = newPreparationService(repo, model, harness, video10010PagePort(), video10010SearchPort())) {

            var run1 = repo.create(O134_TURN1, scope, null, null, null, null).run();
            run1.start();
            var res1 = prep.prepare(run1, run1.query());
            assertEquals(Route.HARNESS, res1.route());
            assertEquals("10010", run1.memory().focus().referenceVideoId());
            run1.prepared(res1);
            run1.succeed(new Answer("评论区讨论集中在咸蛋黄与虾仁搭配。", List.of()));

            var run2 = repo.create("顺手看看第2集评论", scope, run1.sessionId, null, null, null).run();
            run2.start();
            var mem2 = repo.memory(run2);
            assertEquals("10010", mem2.focus().referenceVideoId());

            PreparationContextResolver.Stages stages = new PreparationContextResolver.Stages() {
                @Override
                public <T> T call(String name, java.util.function.Supplier<T> action) {
                    return action.get();
                }
            };
            var resolved = resolver.resolve(
                    new PreparationContextResolver.Request(run2.id, run2.message, run2.query(), BUSINESS_DATE, scope, mem2, null, true),
                    () -> new CallControl(Instant.now().plusSeconds(8), new CancellationToken()),
                    stages
            );
            assertEquals(VIDEO_10010_TITLE, resolved.priorVideoTitle());
        }
    }

    @Test
    void bindFocusDoesNotFabricateMissingVideoIdAndPreservesExistingReferenceVideoId() {
        var scope = new AccessScope("eval", "1001", Set.of(10005L, 10010L), "", Set.of(10005L, 10010L));
        var repo = new MemoryRunRepository();
        repo.businessClock(FIXED_CLOCK);
        var tracer = OpenTelemetry.noop().getTracer("stage8b-focus-boundary-test");
        try (var harness = new RuntimeHarness(tracer, new HookDispatcher(List.of(), tracer))) {
            var lifecycle = new ContextLifecycle(repo, harness);

            // 1. resource.lookup & unclassified & null spec: must NOT fabricate a referenceVideoId
            for (var spec : Arrays.asList(
                    new TaskTypes.Specification("resource.lookup", Map.of("selection_required", true), Map.of()),
                    new TaskTypes.Specification("unclassified", Map.of(), Map.of()),
                    new TaskTypes.Specification("custom.invalid", Map.of("video_id", 0L), Map.of()),
                    new TaskTypes.Specification("custom.invalid", Map.of("video_id", "abc"), Map.of()),
                    null
            )) {
                var run = repo.create("帮我找条视频", scope, null, null, null, null).run();
                run.start();
                run.memory(MemoryTypes.View.empty().withContext(null, new MemoryTypes.Focus("帮我找条视频", run.id, null)));
                lifecycle.bindFocus(run, spec);
                assertNull(run.memory().focus().referenceVideoId());
            }

            // 2. Existing non-empty referenceVideoId must NOT be overwritten
            var runExisting = repo.create("分析评论", scope, null, null, null, null).run();
            runExisting.start();
            runExisting.memory(MemoryTypes.View.empty().withContext(null, new MemoryTypes.Focus("分析评论", runExisting.id, "10005")));
            var spec10010 = new TaskTypes.Specification(
                    "comments.analysis",
                    Map.of("video_id", 10010L, "start", "2026-10-14T00:00", "end", "2026-11-10T00:00"),
                    Map.of(),
                    new AnalysisContract(Set.of(Source.COMMENT), false)
            );
            lifecycle.bindFocus(runExisting, spec10010);
            assertEquals("10005", runExisting.memory().focus().referenceVideoId());

            // 3. Trimmed positive integer string video_id backfills cleanly when referenceVideoId is blank
            var runStringId = repo.create("查一下这个视频", scope, null, null, null, null).run();
            runStringId.start();
            runStringId.memory(MemoryTypes.View.empty().withContext(null, new MemoryTypes.Focus("查一下这个视频", runStringId.id, "  ")));
            lifecycle.bindFocus(runStringId, new TaskTypes.Specification("custom.task", Map.of("video_id", " 10010 "), Map.of()));
            assertEquals("10010", runStringId.memory().focus().referenceVideoId());
        }
    }

    private static PreparationService newPreparationService(
            MemoryRunRepository repo,
            PreparationModelPort model,
            RuntimeHarness harness,
            VideoPagePort pagePort,
            VideoSearchPort searchPort
    ) {
        var policy = new PreparationPolicy(Duration.ofMillis(300), Duration.ofSeconds(8), Duration.ofSeconds(8),
                Duration.ofSeconds(8), false, true, true);
        var faq = new ClasspathFaqPort(new ClassPathResource("faq/business.json"), null);
        List<QueryReadinessPolicy> validators = List.of(
                new MetricQueryReadiness(),
                new AudienceReportSpecificationResolver(),
                new DanmakuReportSpecificationResolver(),
                new CreatorInteractionTask(),
                new CommentAnalysisReadiness(),
                new VideoContentReadiness()
        );
        var prep = new PreparationService(faq, model, policy, harness, validators, TaskMeaning.defaults(), repo);
        prep.businessClock(FIXED_CLOCK);
        ReflectionTestUtils.setField(prep, "contextResolver", new PreparationContextResolver(pagePort, searchPort));
        ReflectionTestUtils.setField(prep, "intentCandidates", new IntentCandidateCatalog(new SkillCatalog(), new ToolCatalog()));
        return prep;
    }

    private static VideoPagePort video10010PagePort() {
        return (videoId, scope) -> {
            if (videoId == 10010L && scope.readableVideoIds().contains(10010L)) {
                return new VideoPagePort.Page("10010", VIDEO_10010_TITLE, 92_000L, "", "creator");
            }
            throw new AgentException("FORBIDDEN", "not found");
        };
    }

    private static VideoSearchPort video10010SearchPort() {
        return (search, scope, control) -> {
            if (control != null) control.checkpoint();
            String q = search.query() == null ? "" : search.query().strip();
            if (scope.readableVideoIds().contains(10010L) && (q.contains("咸蛋黄") || VIDEO_10010_TITLE.contains(q))) {
                return new VideoSearchPort.Page(
                        List.of(new VideoSearchPort.Candidate("10010", VIDEO_10010_TITLE, 92_000L,
                                LocalDate.of(2026, 10, 14).atStartOfDay(DanmakuTypes.ZONE).toInstant())),
                        1, false
                );
            }
            return new VideoSearchPort.Page(List.of(), 0, false);
        };
    }

    private static final class CountingCommentPrepModel implements PreparationModelPort {
        final AtomicInteger calls = new AtomicInteger();

        @Override
        public Intent intent(Input input, CallControl control) {
            calls.incrementAndGet();
            return Intent.DANMAKU_REPORT;
        }

        @Override
        public IntentRecognition recognizeIntent(Input input, CallControl control) {
            calls.incrementAndGet();
            return new IntentRecognition(Intent.DANMAKU_REPORT, "comment-analysis", List.of(), input.intentCandidates());
        }

        @Override
        public Understanding understand(Input input, CallControl control) {
            calls.incrementAndGet();
            return Understanding.proceed(Map.of(), null);
        }

        @Override
        public Emotion emotion(Input input, CallControl control) {
            calls.incrementAndGet();
            return Emotion.NEUTRAL;
        }
    }

    private static RunState bindSpecRun(AccessScope scope, String query, TaskTypes.Specification spec) {
        var run = new RunState(scope, query);
        run.bindControl(Duration.ofSeconds(30), 6);
        var prep = new PreparedRequest(query, query, Emotion.UNKNOWN, Set.of(), Set.of(), Intent.DANMAKU_REPORT, spec);
        run.prepared(new Result(Route.HARNESS, prep, null, null));
        run.task(new TaskTypes.PreparedTask(run.id, query, query, run.businessDate, "Asia/Shanghai", scope,
                prep, spec, Map.of(), Set.of("analyze_feedback", "analyze_comments", "analyze_video_content", "read_result"),
                run.deadline(), 6));
        return run;
    }

    private static Evidence registerFeedbackEvidence(RunState run, AccessScope scope, long videoId, boolean withReport) {
        var spec = run.task().specification();
        var req = FeedbackTaskPolicy.pipelineRequest(spec);
        var binding = new Binding(UUID.randomUUID(), req, new Counts(12, 0, 0, 0, 12), Instant.now(), "h", "m", "p");
        var ev = new Evidence("ev-1", run.id, scope, null, null, null, null, null, binding);
        run.execution().evidence().put(ev);
        run.execution().observe(
                new ToolCall("read_result", Map.of("result_id", ev.id(), "section", "topics", "offset", 0)),
                new ToolResult("read_result", Map.of("topics", List.of(), "next_offset", 0, "complete", true), ev.id()));
        if (withReport) {
            run.execution().reportReady(ev.id());
        }
        return ev;
    }
}
