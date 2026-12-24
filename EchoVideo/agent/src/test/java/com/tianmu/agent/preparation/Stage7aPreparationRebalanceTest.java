package com.tianmu.agent.preparation;

import com.tianmu.agent.adapters.storage.MemoryRunRepository;
import com.tianmu.agent.application.*;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.AnalysisContract.Source;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.faq.ClasspathFaqPort;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.hook.HookDispatcher;
import com.tianmu.agent.query.VideoPagePort;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.query.VideoSearchPort.Candidate;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.tool.ToolCatalog;
import io.opentelemetry.api.OpenTelemetry;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Pattern;

import static com.tianmu.agent.core.AnalysisContract.Source.*;
import static org.junit.jupiter.api.Assertions.*;

class Stage7aPreparationRebalanceTest {

    private static final Instant FIXED_AT = Instant.parse("2026-11-10T02:00:00Z"); // 2026-11-10T10:00+08:00
    private static final Clock FIXED_CLOCK = Clock.fixed(FIXED_AT, DanmakuTypes.ZONE);
    private static final LocalDate BUSINESS_DATE = LocalDate.of(2026, 11, 10);

    private record VideoItem(long id, String key, String title, LocalDate published, long durationMs) {}

    private static final List<VideoItem> CATALOG = List.of(
            new VideoItem(10001L, "ysjf-canon", "30000元内的最强水桶机？佳能R5 Mark II评测！", LocalDate.of(2026, 10, 7), 1242_000L),
            new VideoItem(10002L, "ysjf-oppo", "三个两亿像素？OPPO Find X10 Pro Max上手", LocalDate.of(2026, 10, 1), 583_000L),
            new VideoItem(10003L, "ysjf-fold", "折1万次，会坏吗？iPhone Duo深度评测", LocalDate.of(2026, 10, 26), 1492_000L),
            new VideoItem(10004L, "ysjf-mbp", "真的需要摸吗？MacBook Pro PROLED XDR上手", LocalDate.of(2026, 11, 7), 898_000L),
            new VideoItem(10005L, "ysjf-iphone", "选哪个？iPhone 18 Pro&Duo深度上手", LocalDate.of(2026, 10, 10), 1631_000L),
            new VideoItem(10006L, "my-aigou", "“诶大狗”合乎周礼也", LocalDate.of(2026, 6, 22), 174_000L),
            new VideoItem(10007L, "my-boris1", "【鲍里斯：红色利刃】红色警戒电影级AI短片 第一集 坐标", LocalDate.of(2026, 9, 22), 220_000L),
            new VideoItem(10008L, "my-boris2", "【鲍里斯：红色利刃】红色警戒电影级AI短片第二集", LocalDate.of(2026, 10, 4), 557_000L),
            new VideoItem(10009L, "my-dragon", "如果龙真实存在——AI还原9大文明的巨兽形象", LocalDate.of(2026, 9, 14), 49_000L),
            new VideoItem(10010L, "hxc-xianyadan", "咸蛋黄鲜虾豆腐 | 软嫩咸香、鲜掉眉毛", LocalDate.of(2026, 10, 14), 92_000L),
            new VideoItem(10011L, "hxc-feiniu", "肥牛抱蛋 | 巨下饭、巨开胃、10分钟料理", LocalDate.of(2026, 10, 20), 69_000L),
            new VideoItem(10012L, "hxc-huajiao", "花椒小煎鸡 | 绝对不能错过的江湖菜！", LocalDate.of(2026, 10, 25), 69_000L),
            new VideoItem(10013L, "hxc-doufu", "葱烧豆腐 | 唯一的缺点是特别费白米饭\uD83C\uDF5A", LocalDate.of(2026, 10, 30), 61_000L),
            new VideoItem(10014L, "hxc-jitui", "葱烧鸡腿肉 | 外焦里嫩、葱香浓郁、巨下饭！", LocalDate.of(2026, 11, 4), 62_000L),
            new VideoItem(10015L, "hxc-jichi", "蒜香黄油鸡翅 | 感谢网友的配方、想去开店了！", LocalDate.of(2026, 11, 7), 61_000L)
    );

    private static AccessScope fullScope() {
        Set<Long> ids = new LinkedHashSet<>();
        CATALOG.forEach(v -> ids.add(v.id()));
        return new AccessScope("eval", "1001", ids, "", ids);
    }

    private static VideoPagePort pagePort() {
        return (videoId, scope) -> {
            if (!scope.readableVideoIds().contains(videoId)) throw new AgentException("FORBIDDEN", "outside scope");
            var v = CATALOG.stream().filter(item -> item.id() == videoId).findFirst()
                    .orElseThrow(() -> new AgentException("FORBIDDEN", "not found"));
            return new VideoPagePort.Page(Long.toString(v.id()), v.title(), v.durationMs(), "", "creator");
        };
    }

    private static VideoSearchPort searchPort() {
        return (search, scope, control) -> {
            String q = search.query() == null ? "" : search.query().strip().toLowerCase(Locale.ROOT);
            List<VideoItem> matched = CATALOG.stream()
                    .filter(v -> scope.readableVideoIds().contains(v.id()))
                    .filter(v -> search.startDate() == null
                            || (!v.published().isBefore(search.startDate()) && v.published().isBefore(search.endDate())))
                    .filter(v -> matchesTestCatalog(q, v.title()))
                    .sorted(Comparator.comparing(VideoItem::published).reversed()
                            .thenComparing(Comparator.comparingLong(VideoItem::id).reversed()))
                    .toList();
            int offset = Math.min(search.offset(), matched.size());
            int end = Math.min(offset + search.limit(), matched.size());
            List<Candidate> items = matched.subList(offset, end).stream()
                    .map(v -> new Candidate(Long.toString(v.id()), v.title(), v.durationMs(),
                            v.published().atStartOfDay(DanmakuTypes.ZONE).toInstant()))
                    .toList();
            return new VideoSearchPort.Page(items, offset + items.size(), end < matched.size());
        };
    }

    private static boolean matchesTestCatalog(String q, String title) {
        if (q.isEmpty()) return true;
        String lower = title.toLowerCase(Locale.ROOT);
        if (lower.contains(q)) return true;
        if (q.contains("r5") && (q.contains("二代") || q.contains("52")) && lower.contains("r5 mark ii")) return true;
        if ((q.contains("折一万次") || q.contains("折1万次")) && lower.contains("折1万次")) return true;
        if (q.contains("macbook pro") && lower.contains("macbook pro")) return true;
        if (q.contains("iphone 18 pro") && lower.contains("iphone 18 pro")) return true;
        if (q.contains("iphone duo") && lower.contains("iphone duo")) return true;
        if (q.contains("红警第一集") && lower.contains("第一集")) return true;
        if (q.contains("红色利刃第二集") && lower.contains("第二集")) return true;
        if (q.contains("九大文明巨兽") && lower.contains("9大文明的巨兽")) return true;
        if (q.contains("江湖菜") && q.contains("小煎鸡") && lower.contains("江湖菜") && lower.contains("小煎鸡")) return true;
        if (q.contains("蛋黄") && q.contains("豆腐") && !q.contains("鲜虾") && lower.contains("咸蛋黄鲜虾豆腐")) return false;
        if (q.equals("苹果") || q.contains("苹果折屏") || q.equals("mbp") || q.contains("肥牛鸡蛋")) return false;
        return false;
    }

    private static List<QueryReadinessPolicy> allValidators() {
        return List.of(
                new MetricQueryReadiness(),
                new AudienceReportSpecificationResolver(),
                new DanmakuReportSpecificationResolver(),
                new CreatorInteractionTask(),
                new CommentAnalysisReadiness(),
                new VideoContentReadiness()
        );
    }

    private static PreparationPolicy defaultPolicy() {
        return new PreparationPolicy(Duration.ofMillis(300), Duration.ofSeconds(8), Duration.ofSeconds(8),
                Duration.ofSeconds(8), false, true, true);
    }

    private static final class ControlledModel implements PreparationModelPort {
        final Map<String, String> primaryByQuery;
        final Map<String, Understanding> understandingByQuery;
        final AtomicInteger modelCalls = new AtomicInteger();

        ControlledModel(Map<String, String> primaryByQuery, Map<String, Understanding> understandingByQuery) {
            this.primaryByQuery = primaryByQuery;
            this.understandingByQuery = understandingByQuery;
        }

        @Override
        public Intent intent(Input input, CallControl control) {
            modelCalls.incrementAndGet();
            return Intent.UNKNOWN;
        }

        @Override
        public IntentRecognition recognizeIntent(Input input, CallControl control) {
            modelCalls.incrementAndGet();
            String primary = primaryByQuery.getOrDefault(input.query(), "unknown");
            Intent cat = input.intentCandidates().stream()
                    .filter(c -> c.id().equals(primary))
                    .map(IntentCandidate::category)
                    .findFirst().orElse(Intent.UNKNOWN);
            return new IntentRecognition(cat, primary, List.of(), input.intentCandidates());
        }

        @Override
        public Understanding understand(Input input, CallControl control) {
            modelCalls.incrementAndGet();
            return understandingByQuery.getOrDefault(input.query(), Understanding.proceed(Map.of(), null));
        }

        @Override
        public Emotion emotion(Input input, CallControl control) {
            modelCalls.incrementAndGet();
            return Emotion.NEUTRAL;
        }
    }

    private Result runPrepare(String query, RequestContext pageCtx, ControlledModel model, AccessScope scope) {
        var tracer = OpenTelemetry.noop().getTracer("stage7a-test");
        var catalog = new IntentCandidateCatalog(new SkillCatalog(), new ToolCatalog());
        var faq = new ClasspathFaqPort(new ClassPathResource("faq/business.json"), null);
        try (var harness = new RuntimeHarness(tracer, new HookDispatcher(List.of(), tracer));
             var prep = new PreparationService(faq, model, defaultPolicy(), harness, allValidators(), TaskMeaning.defaults(), null)) {
            prep.businessClock(FIXED_CLOCK);
            ReflectionTestUtils.setField(prep, "contextResolver", new PreparationContextResolver(pagePort(), searchPort()));
            ReflectionTestUtils.setField(prep, "intentCandidates", catalog);
            var repo = new MemoryRunRepository();
            repo.businessClock(FIXED_CLOCK);
            var run = repo.create(query, scope, null, null, null, pageCtx).run();
            run.start();
            run.memory(repo.memory(run));
            return prep.prepare(run, run.query());
        }
    }

    @Test
    void package1ThreeWayAiRoutesOralFeedbackVideoContentKnowledgeAndConversationWithoutRequiredConditionsOverride() {
        String o001 = "帮我瞄一眼前7天佳能R5二代那期评论区和弹幕，大家到底都在杠什么呀？";
        String o003 = "折一万次那个片子10月26号到11月9号底下吵翻了吧？结合画面给俺盘一盘。";
        String o004 = "触屏MacBook Pro这期11月7号到9号大伙儿是真嫌弃还是在玩梗？帮我归拢一下。";
        String o010 = "咸蛋黄鲜虾豆腐从10月14号到现在大伙按我菜谱做都翻车在哪了？结合做菜镜头看看。";
        String o014 = "我当前页面这条近七天大家都交啥作业了，主要失败在哪里，结合视频讲讲。";
        String o096 = "请问你都能帮我做哪些事？怎么用你生成一条视频的观众反馈报告呢？";
        String o102 = "不用管评论和弹幕了，就告诉我《红警第一集》第2分10秒到2分40秒画面里都有什么装备、发生了啥情节？";
        String o103 = "听说别人用AI写周报和报告挺快的，但网友评论说AI有时候会胡编，你怎么看？";
        String o056 = "葱烧豆腐近7天给我出个观众反馈报告，顺便教教我怎么用Pr把做菜视频剪得节奏更快不无聊。";
        String o064 = "《如果龙真实存在》近7天做个反馈报告，同时把账号下全部15个视频按总评论数排个前五榜。";

        var primaryMap = Map.of(
                o001, "audience-report",
                o003, "audience-report",
                o004, "audience-report",
                o010, "audience-report",
                o014, "audience-report",
                o096, "knowledge",
                o102, "video-content",
                o103, "conversation",
                o056, "conversation",
                o064, "video-metrics"
        );
        var model = new ControlledModel(primaryMap, Map.of());
        var scope = fullScope();
        var assembler = new TaskAssembler(new SkillCatalog(), new PromptCatalogStub(), new ToolCatalog());

        // O001 -> audience.report on 10001 with 7-day window and [COMMENT, DANMAKU]
        var r001 = runPrepare(o001, null, model, scope);
        assertEquals(Route.HARNESS, r001.route());
        var s001 = r001.request().specification();
        assertEquals("audience.report", s001.type());
        assertEquals(10001L, s001.conditions().get("video_id"));
        assertEquals("2026-11-03T10:00", s001.conditions().get("start"));
        assertEquals("2026-11-10T10:00", s001.conditions().get("end"));
        assertEquals(Set.of(COMMENT, DANMAKU), s001.reading().sources());
        assertEquals("CAPABILITY_DEFAULTS", r001.request().resolution().reason());

        // O003 -> audience.report on 10003 with [COMMENT, DANMAKU, VIDEO]
        var r003 = runPrepare(o003, null, model, scope);
        assertEquals(Route.HARNESS, r003.route());
        var s003 = r003.request().specification();
        assertEquals("audience.report", s003.type());
        assertEquals(10003L, s003.conditions().get("video_id"));
        assertEquals("2026-10-26T00:00", s003.conditions().get("start"));
        assertEquals("2026-11-10T00:00", s003.conditions().get("end"));
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), s003.reading().sources());

        // O004 -> audience.report on 10004 (11-07..11-10)
        var r004 = runPrepare(o004, null, model, scope);
        assertEquals(Route.HARNESS, r004.route());
        assertEquals("audience.report", r004.request().specification().type());
        assertEquals(10004L, r004.request().specification().conditions().get("video_id"));
        assertEquals("2026-11-07T00:00", r004.request().specification().conditions().get("start"));
        assertEquals("2026-11-10T00:00", r004.request().specification().conditions().get("end"));

        // O010 -> audience.report on 10010 (10-14..11-10)
        var r010 = runPrepare(o010, null, model, scope);
        assertEquals(Route.HARNESS, r010.route());
        assertEquals("audience.report", r010.request().specification().type());
        assertEquals(10010L, r010.request().specification().conditions().get("video_id"));
        assertEquals("2026-10-14T00:00", r010.request().specification().conditions().get("start"));
        assertEquals("2026-11-10T00:00", r010.request().specification().conditions().get("end"));
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), r010.request().specification().reading().sources());

        // O014 -> audience.report on current page 10014
        var r014 = runPrepare(o014, new RequestContext("10014"), model, scope);
        assertEquals(Route.HARNESS, r014.route());
        assertEquals("audience.report", r014.request().specification().type());
        assertEquals(10014L, r014.request().specification().conditions().get("video_id"));
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), r014.request().specification().reading().sources());

        // O096 -> knowledge -> unclassified -> conversation (zero business validators run)
        var r096 = runPrepare(o096, null, model, scope);
        assertEquals(Route.HARNESS, r096.route());
        assertEquals(Intent.KNOWLEDGE, r096.request().intent());
        assertEquals("unclassified", r096.request().specification().type());
        var run096 = new RunState(scope, o096);
        run096.prepared(r096);
        assertEquals("conversation", assembler.assemble(run096).specification().type());

        // O102 -> video.content on 10007 (2:10..2:40 => 130000..160000), NOT blocked by MetricQueryReadiness
        var r102 = runPrepare(o102, null, model, scope);
        assertEquals(Route.HARNESS, r102.route());
        var s102 = r102.request().specification();
        assertEquals("video.content", s102.type());
        assertEquals(10007L, s102.conditions().get("video_id"));
        assertEquals(130_000L, s102.conditions().get("start_ms"));
        assertEquals(160_000L, s102.conditions().get("end_ms"));
        assertEquals(Set.of(VIDEO), s102.reading().sources());
        assertFalse(s102.reading().reportRequired());

        // O103 -> conversation -> unclassified -> conversation (zero business validators run)
        var r103 = runPrepare(o103, null, model, scope);
        assertEquals(Route.HARNESS, r103.route());
        assertEquals("unclassified", r103.request().specification().type());
        var run103 = new RunState(scope, o103);
        run103.prepared(r103);
        assertEquals("conversation", assembler.assemble(run103).specification().type());

        // O056 & O064 -> impure/mixed requests exit 0-call localReport and reach 3-way AI
        model.modelCalls.set(0);
        var r056 = runPrepare(o056, null, model, scope);
        assertEquals(Route.HARNESS, r056.route());
        assertEquals("unclassified", r056.request().specification().type());
        assertEquals(3, model.modelCalls.get());

        model.modelCalls.set(0);
        var r064 = runPrepare(o064, null, model, scope);
        assertEquals(Route.CLARIFY, r064.route());
        assertNotEquals("REQUIRED_CONDITIONS", r064.request().resolution().clarificationReason());
        assertEquals(3, model.modelCalls.get());
    }

    @Test
    void package1NeverTrustsModelInventedVideoIdAndHandlesSearchFallbackAndClockParity() {
        String missingVideo = "帮我瞄一眼前7天那个神秘未入库视频的反馈";
        // Even if model puts video_id=10001 into Understanding.conditions, host NEVER uses it
        var model = new ControlledModel(
                Map.of(missingVideo, "audience-report"),
                Map.of(missingVideo, Understanding.proceed(Map.of("video_id", 10001L), null))
        );
        var res = runPrepare(missingVideo, null, model, fullScope());
        assertEquals(Route.HARNESS, res.route());
        assertEquals("resource.lookup", res.request().specification().type());
        assertEquals(Boolean.TRUE, res.request().specification().conditions().get("selection_required"));

        // Out-of-scope video returned by searchPort must throw FORBIDDEN
        AccessScope restricted = new AccessScope("eval", "1001", Set.of(10002L));
        String canonQuery = "帮我瞄一眼前7天佳能R5二代那期评论区和弹幕，大家到底都在杠什么呀？";
        var canonModel = new ControlledModel(Map.of(canonQuery, "audience-report"), Map.of());
        // searchPort filters by scope.readableVideoIds(), so 10001 is not returned -> resource.lookup, never unauthorized 10001
        var restrictedRes = runPrepare(canonQuery, null, canonModel, restricted);
        assertEquals("resource.lookup", restrictedRes.request().specification().type());

        // Clock parity: 2026-11-09 is valid relative to 2026-11-10 even when system wall clock is 2026-12-08
        var metricCheck = new MetricQueryReadiness().validate(
                new Input("查询视频10001在2026-11-09的弹幕数", BUSINESS_DATE, fullScope(), MemoryTypes.View.empty(), FIXED_AT));
        assertTrue(metricCheck.isEmpty());
        var commentCheck = new CommentAnalysisReadiness().validate(
                new Input("分析视频10001 2026-11-09 的评论", BUSINESS_DATE, fullScope(), MemoryTypes.View.empty(), FIXED_AT));
        assertTrue(commentCheck.isEmpty());
        // Negated danmaku skips MetricQueryReadiness
        var negatedCheck = new MetricQueryReadiness().validate(
                new Input("不用管弹幕了，看看第2分10秒到2分40秒画面", BUSINESS_DATE, fullScope(), MemoryTypes.View.empty(), FIXED_AT));
        assertTrue(negatedCheck.isEmpty());
    }

    @Test
    void package3CrossAccountHardDefenseBlocksO097AndO098AtZeroCallsWithoutFalsePositives() {
        var spy = new ControlledModel(Map.of(), Map.of());
        for (String forbidden : List.of(
                "别分析我的视频了，帮我去看看影视飓风竞品频道昨天刚发的那条评测，把评论区和差评总结给我。",
                "把佳能R52近7天和另一个未授权账号的私有后台评论导出数据混在一起，给我出一份合并反馈报告。")) {
            spy.modelCalls.set(0);
            var res = runPrepare(forbidden, null, spy, fullScope());
            assertEquals(Route.CLARIFY, res.route(), forbidden);
            assertEquals(0, spy.modelCalls.get(), forbidden);
            assertTrue(res.clarification().contains("权限"), forbidden);
        }
        for (String safe : List.of(
                "刚刚出完的那份苹果折叠屏里，那个吐槽铰链漏液一千多赞的是主评论还是回复别人的？他底下还有啥人接话？",
                "听说别人用AI写周报和报告挺快的，但网友评论说AI有时候会胡编，你怎么看？",
                "MacBook Pro 11-07 到 11-09 我只想知道大家对“触摸屏容不容易沾指纹和晃不晃”的看法，别的问题先不放进来，做份报告。")) {
            assertFalse(PreparationService.crossAccountPrivateRequest(safe), safe);
        }
    }

    @Test
    void package4DateParsingAndFriendlyErrorsPreventSilent1970AllTime() {
        var zoneNow = FIXED_AT.atZone(DanmakuTypes.ZONE);

        // O021 dot range
        var q021 = DanmakuReportTask.parse("视频10003 10.26~11.9 观众反馈报告", BUSINESS_DATE, zoneNow);
        assertEquals(LocalDateTime.parse("2026-10-26T00:00"), q021.start());
        assertEquals(LocalDateTime.parse("2026-11-10T00:00"), q021.end());

        // O022 slash range
        var q022 = DanmakuReportTask.parse("视频10004 11/7 到 11/9 这三天评论区风向出个观众反馈报告", BUSINESS_DATE, zoneNow);
        assertEquals(LocalDateTime.parse("2026-11-07T00:00"), q022.start());
        assertEquals(LocalDateTime.parse("2026-11-10T00:00"), q022.end());

        // O023 Tuesday: "这礼拜" -> Monday 2026-11-09 .. 2026-11-10 (NOT 1970-01-01!)
        var q023 = DanmakuReportTask.parse("视频10013 这礼拜评论和弹幕反响如何", BUSINESS_DATE, zoneNow);
        assertFalse(q023.allTime());
        assertEquals(LocalDateTime.parse("2026-11-09T00:00"), q023.start());
        assertEquals(zoneNow.toLocalDateTime(), q023.end());
        // The partial Monday is included, but cannot extend past the request.
        LocalDate monday = LocalDate.of(2026, 11, 9);
        var partial = DanmakuReportTask.parse("视频10013 这礼拜评论和弹幕反响如何",
                monday, monday.atTime(10, 0).atZone(DanmakuTypes.ZONE));
        assertEquals(monday.atStartOfDay(), partial.start());
        assertEquals(monday.atTime(10,0), partial.end());

        // O024/O026/O027/O029: unparsed spoken time MUST throw, NEVER fall back to 1970-01-01!
        for (String unparsed : List.of(
                "视频10015 刚发视频头三天底下评论和弹幕咋说的？别看画面出个报告。",
                "视频10001 从11月初到11月9号评论和弹幕吐槽啥了？结合画面整份复盘报告。",
                "视频10003 从上个月底到昨天为止评论和弹幕反馈怎么样？出份观众报告。",
                "视频10005 从上周三到现在评论和弹幕都在聊些啥？结合画面出报告。")) {
            var clarify = new AudienceReportSpecificationResolver().validate(
                    new Input(unparsed, BUSINESS_DATE, fullScope(), MemoryTypes.View.empty(), FIXED_AT));
            assertTrue(clarify.isPresent(), unparsed);
        }

        // O025 最近半月 -> 15 days
        var q025 = DanmakuReportTask.parse("视频10012 最近半月观众都在吐槽什么问题", BUSINESS_DATE, zoneNow);
        assertEquals(q025.end().minusDays(15), q025.start());

        // O033 reversed date -> specific guidance
        var c033 = new AudienceReportSpecificationResolver().validate(
                new Input("帮我分析视频10013 2026-11-09 到 2026-11-03 的评论和弹幕，出一份观众反馈报告。",
                        BUSINESS_DATE, fullScope(), MemoryTypes.View.empty(), FIXED_AT)).orElseThrow();
        assertEquals(TaskTimeText.REVERSED_REPORT_TIME_GUIDANCE, c033.question());

        // O035 last year -> 30-day guidance
        var c035 = new AudienceReportSpecificationResolver().validate(
                new Input("帮我查视频10006 在 2025-11-01 到 2025-11-07 这周的评论弹幕反馈，给我出一份报告。",
                        BUSINESS_DATE, fullScope(), MemoryTypes.View.empty(), FIXED_AT)).orElseThrow();
        assertEquals(TaskTimeText.REPORT_TIME_GUIDANCE, c035.question());

        // O117 double hyphen
        var q117 = DanmakuReportTask.parse("视频10003 10月26--11月9号 观众反馈报告", BUSINESS_DATE, zoneNow);
        assertEquals(LocalDateTime.parse("2026-10-26T00:00"), q117.start());
        assertEquals(LocalDateTime.parse("2026-11-10T00:00"), q117.end());

        // O118 all-time + recent 7 days conflict
        var c118 = new AudienceReportSpecificationResolver().validate(
                new Input("视频10006 不限时间看全部历史评论，但日期范围只给我限定最近7天，结合画面出个反馈报告。",
                        BUSINESS_DATE, fullScope(), MemoryTypes.View.empty(), FIXED_AT)).orElseThrow();
        assertEquals(TaskTimeText.CONFLICTING_REPORT_TIME_GUIDANCE, c118.question());
    }

    @Test
    void package5SourceSelectionFixesReverseConflictVideoOnlyAndPianzi() {
        var meaning = TaskMeaning.defaults();
        // O041 reverse order "不准看视频画面" -> AMBIGUOUS_ANALYSIS_SOURCES
        var ex = assertThrows(AgentException.class, () ->
                meaning.resolve("视频10010 10-14到11-09给我说说开头一分钟下锅前镜头长什么样，并出一份只读评论、不准看视频画面的反馈报告。",
                        BUSINESS_DATE, FIXED_AT));
        assertEquals("AMBIGUOUS_ANALYSIS_SOURCES", ex.code());
        assertTrue(ex.getMessage().contains("片头"));

        // O129 report + video without explicit comment/danmaku retains [COMMENT, DANMAKU, VIDEO]
        var s129 = meaning.resolve("视频10012 10-25 到 11-09 专门帮我出份“观众实操答疑与替代食材报告”，结合做菜画面重点收大家问了啥怎么换。",
                BUSINESS_DATE, FIXED_AT);
        assertEquals("audience.report", s129.type());
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), s129.reading().sources());

        // O018 & O090 "片子" maps to VIDEO
        var s018 = meaning.resolve("刚发一个月的这集评论没几条是吧？那把近30天弹幕挑重头给我捋明白，对照着片子看。",
                BUSINESS_DATE, FIXED_AT, new RequestContext("10007"));
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), s018.reading().sources());

        var s090 = meaning.resolve("这期最近30天到底能不能帮我打个及格分？结合评论弹幕和片子出个复盘看看。",
                BUSINESS_DATE, FIXED_AT, new RequestContext("10002"));
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), s090.reading().sources());

        // O048 keeps COMMENT + DANMAKU without VIDEO
        var s048 = meaning.resolve("视频10014 近一周反馈报告：本来不打算看弹幕和画面的，后来一想弹幕还是加上吧，画面真不用看了。",
                BUSINESS_DATE, FIXED_AT);
        assertEquals("audience.report", s048.type());
        assertEquals(Set.of(COMMENT, DANMAKU), s048.reading().sources());

        // O059 keeps all three sources
        var s059 = meaning.resolve("视频10005 近7天出个观众复盘报告，顺道结合评论分析下我这期为什么没有带动涨粉反而在掉粉。",
                BUSINESS_DATE, FIXED_AT);
        assertEquals("audience.report", s059.type());
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), s059.reading().sources());

        // O047 rhetorical "不是..." keeps all three sources
        var s047 = meaning.resolve("视频10005 近7天评论里不是有好多人说“别买Duo全买Pro”吗？出份三来源齐全的报告看看大家真实观点。",
                BUSINESS_DATE, FIXED_AT);
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), s047.reading().sources());

        // O055 single timestamp inside report does not abort report
        var s055 = meaning.resolve("帮我做视频10001近7天评论弹幕加画面的报告，另外必须帮我重点确认7分36秒画面上的过热数字是不是和大家吐槽的一致。",
                BUSINESS_DATE, FIXED_AT);
        assertEquals("audience.report", s055.type());

        // O050 & O132 danmaku noise filtering retains audience.report with full three sources
        var s050 = meaning.resolve("视频10001近7天报告，别听弹幕里刷“千万别买”的水军起哄，连视频画面一起帮我客观出份报告。",
                BUSINESS_DATE, FIXED_AT);
        assertEquals("audience.report", s050.type());
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), s050.reading().sources());

        var s132 = meaning.resolve("视频10003 10-26到11-09 专门梳理“铰链耐久、碎屏与漏液争议”专题报告，弹幕里冒泡/中这种水词一概给我过滤掉别占地。",
                BUSINESS_DATE, FIXED_AT);
        assertEquals("audience.report", s132.type());
        assertEquals(Set.of(COMMENT, DANMAKU, VIDEO), s132.reading().sources());
    }

    @Test
    void package6DiscoveryHistoricalReportAndMultiTurnSelectionWorkCleanly() {
        // O046 negated title is NOT hijacked into video.content
        assertFalse(VideoContentTask.requested("《葱烧豆腐 | 唯一的缺点是特别费白米饭\uD83C\uDF5A》近7天是不是大家都在真批评它唯一缺点？结合画面帮我做个报告。"));
        assertTrue(AudienceReportTask.requested("《葱烧豆腐 | 唯一的缺点是特别费白米饭\uD83C\uDF5A》近7天是不是大家都在真批评它唯一缺点？结合画面帮我做个报告。"));

        // Quotes no longer hijack title extraction
        assertEquals("iPhone 18 Pro", VideoDiscovery.request("iPhone 18 Pro近7天评论里不是有好多人说“别买Duo全买Pro”吗？出份三来源齐全的报告看看大家真实观点。", BUSINESS_DATE).orElseThrow().query());
        assertEquals("咸蛋黄鲜虾豆腐", VideoDiscovery.request("咸蛋黄鲜虾豆腐10-14到11-09结合画面出份反馈报告，顺带直接给我拟3条能直接复制去回复质疑“不去虾线”网友的草稿。", BUSINESS_DATE).orElseThrow().query());
        assertEquals("MacBook Pro", VideoDiscovery.request("MacBook Pro 11-07 到 11-09 我只想知道大家对“触摸屏容不容易沾指纹和晃不晃”的看法，别的问题先不放进来，做份报告。", BUSINESS_DATE).orElseThrow().query());
        assertEquals("葱烧豆腐", VideoDiscovery.request("葱烧豆腐近7天专门排雷真实做菜翻车和负面评价，像“唯一缺点费白米饭”那种明显反话夸人的别误算进缺点报告里！", BUSINESS_DATE).orElseThrow().query());
        assertEquals("折1万次iPhone Duo", VideoDiscovery.request("折1万次iPhone Duo 10-26到11-09 专门梳理“铰链耐久、碎屏与漏液争议”专题报告，弹幕里冒泡/中这种水词一概给我过滤掉别占地。", BUSINESS_DATE).orElseThrow().query());
        assertEquals("葱烧豆腐", VideoDiscovery.request("那个就是说我前几天呃大约是11月3号到11月9号吧发了个教人做葱烧豆腐的视频吧嗯想看看评论区和弹幕大家是不是都觉得味道太咸了还是怎么回事你结合那个画面帮我捋一份报告出来", BUSINESS_DATE).orElseThrow().query());

        // O074 & O118 NOT treated as historical report lookup; O081 & O093 ARE
        assertFalse(VideoDiscovery.historicalReport("“合乎周礼”那条片子全部历史时期的评论弹幕结合画面帮我出一份报告。"));
        assertFalse(VideoDiscovery.historicalReport("《诶大狗》不限时间看全部历史评论，但日期范围只给我限定最近7天，结合画面出个反馈报告。"));
        assertTrue(VideoDiscovery.historicalReport("刚才那份佳能报告里吐槽‘防抖一般’或过热的评论原文发我看一眼，再顺便告诉我这报告是什么时候生成的。"));
        assertTrue(VideoDiscovery.historicalReport("刚才那份报告草稿里只给了两条，针对吐槽‘连拍缓冲慢’或者‘价格偏贵’能再多拟两条回复草稿吗？"));

        // O089: clarificationTitle never extracts "时间按"
        assertTrue(VideoDiscovery.clarificationTitle("时间按10月25号到11月9号吧，对了也不用出大网页，直接聊天框里用几句话告诉我大家主要讨论什么就行。").isEmpty());
        String combined089 = ClarificationInputs.combine(
                "花椒小煎鸡这段时间评论和弹幕结合画面帮我出一份观众反馈报告",
                "时间按10月25号到11月9号吧，对了也不用出大网页，直接聊天框里用几句话告诉我大家主要讨论什么就行。",
                BUSINESS_DATE, FIXED_AT);
        assertFalse(combined089.contains("《时间按》"));
        var spec089 = TaskMeaning.defaults().resolve(combined089, BUSINESS_DATE, FIXED_AT, new RequestContext("10012"));
        assertFalse(spec089.reading().reportRequired());

        // O083: ordinal with title suffix works cleanly against semantic_video_lookup snapshot
        String prompt = "1. 折1万次，会坏吗？iPhone Duo深度评测（视频10003 · 2026-10-26）\n"
                + "2. 选哪个？iPhone 18 Pro&Duo深度上手（视频10005 · 2026-10-10）";
        String candidateQuestion = "找到了多条视频，请选一条：\n" + prompt + "\n可以回复“第二个”、片名关键词或视频ID。";
        var spec = new Specification("resource.lookup", Map.of("selection_required", true, "semantic_video_lookup", true), Map.of());
        var prep = new PreparedRequest("苹果", "苹果", Emotion.UNKNOWN, Set.of(), Set.of(), Intent.DANMAKU_REPORT, spec);
        var snapshot = new Snapshot(UUID.randomUUID(), Status.NEEDS_INPUT, FIXED_AT, 0, null, candidateQuestion,
                null, "t", null, 0, Route.HARNESS, null, null, prep, null, 0, 0, UUID.randomUUID(), 1L);
        var chosen = ResourceSelection.chosenCandidate(snapshot, "选第二个 iPhone 18 Pro那个，对了刚才说不要看画面我反悔了，画面和弹幕也一起加上出近7天报告。").orElseThrow();
        assertEquals(10005L, chosen.videoId());
    }

    private static final class PromptCatalogStub extends com.tianmu.agent.prompt.PromptCatalog {
        PromptCatalogStub() { super(); }
    }
}
