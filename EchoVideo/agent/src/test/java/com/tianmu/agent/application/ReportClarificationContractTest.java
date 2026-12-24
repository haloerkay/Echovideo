package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.preparation.*;
import org.junit.jupiter.api.Test;
import java.time.*;
import java.util.Set;
import static org.junit.jupiter.api.Assertions.*;

class ReportClarificationContractTest {
    final ZonedDateTime at=ZonedDateTime.of(2026,11,7,15,30,0,0,DanmakuTypes.ZONE);
    @Test void aFrozenBusinessClockAppliesToBothTurnsWithoutFreezingExecutionDeadlines() {
        var clock=Clock.fixed(Instant.parse("2026-11-09T16:00:00Z"),DanmakuTypes.ZONE);
        var repository=new com.tianmu.agent.adapters.storage.MemoryRunRepository();
        repository.businessClock(clock);
        var owner=new AgentTypes.AccessScope("demo","alice",Set.of(1001L));
        var first=repository.create("帮我看看最近一周的评论，做份观众反馈报告",owner,null,null,null,null).run();
        first.start();
        first.clarify("请补充视频");
        var second=repository.create("视频1001，时间改成 2026-10-26 到 11 月 9 号",
                owner,first.sessionId,null,first.id,null).run();
        assertEquals(clock.instant(),second.businessAcceptedAt());
        assertEquals(LocalDate.of(2026,11,10),second.businessDate());
        assertTrue(second.deadline().isAfter(Instant.now()));
        var query=DanmakuReportTask.parse(second.query(),second.businessDate(),clock.instant().atZone(DanmakuTypes.ZONE));
        assertEquals(LocalDateTime.parse("2026-10-26T00:00"),query.start());
        assertEquals(LocalDateTime.parse("2026-11-10T00:00"),query.end());
    }
    @Test void thirtyDaysUsesAcceptedTimeAndKeepsDeclaredSources() {
        var spec=TaskMeaning.defaults().resolve("分析视频1001最近30天的弹幕与评论，生成观众反馈HTML报告，不需要读取视频画面",at.toLocalDate(),at.toInstant());
        assertEquals("audience.report",spec.type());
        assertEquals(Set.of(AnalysisContract.Source.COMMENT,AnalysisContract.Source.DANMAKU),spec.reading().sources());
        assertEquals(at.toLocalDateTime().minusDays(30).toString(),spec.conditions().get("start"));
        assertEquals(at.toLocalDateTime().toString(),spec.conditions().get("end"));
    }
    @Test void reportReplyAcceptsTwoDatesWithoutTurningIntoADailyMetricOrAddingVideoReads() {
        String combined=ClarificationInputs.combine("视频1001的评论和弹幕报告，不读取视频内容","从2026-10-10到2026-10-20",at.toLocalDate(),at.toInstant());
        var spec=TaskMeaning.defaults().resolve(combined,at.toLocalDate(),at.toInstant());
        assertEquals("audience.report",spec.type());
        assertEquals(Set.of(AnalysisContract.Source.COMMENT,AnalysisContract.Source.DANMAKU),spec.reading().sources());
        assertEquals("2026-10-10T00:00",spec.conditions().get("start"));assertEquals("2026-10-21T00:00",spec.conditions().get("end"));
    }
    @Test void aVideoOnlyReplyPreservesTheOriginalRelativeAnchor() {
        String combined=ClarificationInputs.combine("生成最近30天的评论和弹幕报告，不读取视频内容","视频1001",at.toLocalDate(),at.toInstant());
        var range=DanmakuReportTask.parse(combined,at.toLocalDate().plusDays(1),at.plusDays(1));
        assertEquals(at.toLocalDateTime().minusDays(30),range.start());assertEquals(at.toLocalDateTime(),range.end());
    }
    @Test void overThirtyDaysOffersAnExplicitSmallerRange(){
        var query="为视频1001生成最近45天的评论和弹幕报告";
        var failure=assertThrows(AgentException.class,()->TaskMeaning.defaults().resolve(query,at.toLocalDate(),at.toInstant()));
        assertTrue(failure.getMessage().contains("最近 30 天"));
        assertTrue(failure.getMessage().contains("过去 7 天"));
        var older="为视频1001生成2026-09-01到2026-09-02的评论和弹幕报告";
        var advice=new AudienceReportSpecificationResolver().validate(new com.tianmu.agent.core.PreparationTypes.Input(
                older,at.toLocalDate(),new com.tianmu.agent.core.AgentTypes.AccessScope("demo","alice",Set.of(1001L)),
                com.tianmu.agent.core.MemoryTypes.View.empty(),at.toInstant())).orElseThrow();
        assertEquals(TaskTimeText.REPORT_TIME_GUIDANCE,advice.question());
    }
    @Test void weeksAndHalfMonthUseTheAcceptedClockAndDateEndsIncludeTheLastDay() {
        var words=java.util.Map.of("一周",7,"1周",7,"两周",14,"2周",14,"半个月",15);
        for(var prefix:java.util.List.of("最近","过去","近"))for(var word:words.entrySet()){
            var range=DanmakuReportTask.parse("视频1001 "+prefix+word.getKey()+" 的观众反馈报告",at.toLocalDate(),at);
            assertEquals(at.toLocalDateTime().minusDays(word.getValue()),range.start());
            assertEquals(at.toLocalDateTime(),range.end());
        }
        var after=at.plusDays(10);
        var range=DanmakuReportTask.parse("视频1001 2026-11-03 到 2026-11-09",after.toLocalDate(),after);
        assertEquals(LocalDateTime.parse("2026-11-10T00:00"),range.end());
        assertEquals(LocalDateTime.parse("2026-11-10T00:00"),
                DanmakuReportTask.parse("视频1001 2026-11-09 到 2026-11-09",after.toLocalDate(),after).end());
        assertThrows(IllegalArgumentException.class,()->DanmakuReportTask.parse("视频1001 2026-10-01 到 2026-10-31",after.toLocalDate(),after));
        assertThrows(IllegalArgumentException.class,()->DanmakuReportTask.parse("视频1001 最近5周",after.toLocalDate(),after));
        String anchored=ClarificationInputs.combine("最近一周的观众反馈报告","佳能 R5 Mark II",at.toLocalDate(),at.toInstant());
        assertEquals(at.toLocalDateTime(),DanmakuReportTask.parse("视频1001 "+anchored,after.toLocalDate(),after).end());
        String replaced=ClarificationInputs.combine("最近半个月的观众反馈报告","佳能 R5 Mark II 过去两周",at.toLocalDate(),at.toInstant());
        assertEquals(after.minusWeeks(2).toLocalDateTime(),DanmakuReportTask.parse("视频1001 "+replaced,after.toLocalDate(),after).start());
    }
    @Test void colloquialReportDatesAndChineseDurationsUseBusinessTime() {
        var now=ZonedDateTime.of(2026,11,10,0,0,0,0,DanmakuTypes.ZONE);
        for(String days:java.util.List.of("11月3号到9号","11月3日到11月9日","11-03 到 11-09")){
            var query=DanmakuReportTask.parse("视频1001 "+days,now.toLocalDate(),now);
            assertEquals(now.minusDays(7).toLocalDateTime(),query.start());
            assertEquals(now.toLocalDateTime(),query.end());
        }
        var durations=java.util.Map.of("最近一个月",30,"近一个月",30,"过去一个月",30,"最近这半个月",15,
                "过去这半个月",15,"最近这一周",7,"过去这两周",14,"最近三天",3,"过去七天",7,"近二十九天",29);
        durations.forEach((word,days)->assertEquals(now.minusDays(days).toLocalDateTime(),
                DanmakuReportTask.parse("视频1001 "+word,now.toLocalDate(),now).start()));
        var january=now.withMonth(1).withDayOfMonth(3);
        var crossing=DanmakuReportTask.parse("视频1001 12月30号到1月2号",january.toLocalDate(),january);
        assertEquals(LocalDateTime.parse("2025-12-30T00:00"),crossing.start());
        assertEquals(january.toLocalDateTime(),crossing.end());
        assertEquals(TaskTimeText.VAGUE_REPORT_TIME_GUIDANCE,assertThrows(IllegalArgumentException.class,
                ()->DanmakuReportTask.parse("视频1001 前阵子",now.toLocalDate(),now)).getMessage());
        assertTrue(DanmakuReportTask.parse("视频1001 最近大家吵得凶，请看全部",now.toLocalDate(),now).allTime());
        assertTrue(DanmakuReportTask.parse("视频1001 观众反馈报告",now.toLocalDate(),now).allTime());
    }
    @Test void memoryReportContinuationFindsTheTitleThroughOwnerScopedDiscovery() {
        var repository=new com.tianmu.agent.adapters.storage.MemoryRunRepository();
        var owner=new AgentTypes.AccessScope("demo","alice",Set.of(1001L));
        var other=new AgentTypes.AccessScope("demo","bob",Set.of(1001L));
        var first=repository.create("帮我把这个做成一份观众反馈报告",owner,null,null,null,null).run();
        first.start();
        first.clarify("请补充视频");
        assertThrows(AgentException.class,()->repository.create("佳能 R5 Mark II",other,first.sessionId,null,first.id,null));
        String reply="佳能 R5 Mark II";
        var next=repository.create(reply,owner,first.sessionId,"reply-once",first.id,null).run();
        assertEquals(reply,next.message);
        assertEquals(2,next.turnSeq);
        assertEquals(next.id,repository.create(reply,owner,first.sessionId,"reply-once",first.id,null).run().id);
        assertEquals("CLARIFICATION_CONFLICT",assertThrows(AgentException.class,
                ()->repository.create(reply,owner,first.sessionId,null,first.id,null)).code());
        var discovery=VideoDiscovery.request(next.query(),next.businessDate).orElseThrow();
        assertEquals(reply,discovery.query());
        assertTrue(VideoDiscovery.request("帮我把这个做成一份观众反馈报告\n用户补充："+reply,next.businessDate).isEmpty());
        String trueReply="看佳能 R5 Mark II 这期，时间选 2026-11-03 到 2026-11-09，结合视频画面。";
        var requestedAt=at.plusDays(7);
        var combined=ClarificationInputs.combine(first.message,trueReply,requestedAt.toLocalDate(),requestedAt.toInstant());
        assertEquals(reply,VideoDiscovery.request(combined,requestedAt.toLocalDate()).orElseThrow().query());
        var spec=TaskMeaning.defaults().resolve(combined,requestedAt.toLocalDate(),requestedAt.toInstant(),new RequestContext("1001"));
        assertEquals("2026-11-10T00:00",spec.conditions().get("end"));
        assertEquals(Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.DANMAKU, AnalysisContract.Source.VIDEO),
                spec.reading().sources());
    }
    @Test void supplementalVideoKeepsBothFeedbackSourcesAcrossClauses() {
        var meaning = TaskMeaning.defaults();
        var date = at.toLocalDate();
        var page = new RequestContext("1001");
        var all = Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.DANMAKU, AnalysisContract.Source.VIDEO);
        for (String added : new String[]{"结合视频画面", "参考该视频", "加上画面", "对照片中画面", "连同这期视频"}) {
            var spec = meaning.resolve("出观众反馈报告，" + added, date, at.toInstant(), page);
            assertEquals("audience.report", spec.type());
            assertEquals(all, spec.reading().sources(), added);
        }
        assertEquals(Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.VIDEO),
                meaning.resolve("分析这期评论，参考画面", date, at.toInstant(), page).reading().sources());
    }
    @Test void explicitSourceLimitsAndNoFeedbackVisualRequestsKeepTheirScope() {
        var meaning = TaskMeaning.defaults();
        var date = at.toLocalDate();
        var page = new RequestContext("1001");
        var cases = java.util.Map.of(
                "出观众反馈报告，只看评论", Set.of(AnalysisContract.Source.COMMENT),
                "出观众反馈报告，不看画面", Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.DANMAKU),
                "出观众反馈报告，不参考画面", Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.DANMAKU),
                "出观众反馈报告，只看画面", Set.of(AnalysisContract.Source.VIDEO),
                "最近没评论帮我看视频画面", Set.of(AnalysisContract.Source.VIDEO),
                "出观众反馈报告，看评论，排除弹幕，参考画面", Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.VIDEO),
                "出观众反馈报告，看弹幕，不查评论，参考画面", Set.of(AnalysisContract.Source.DANMAKU, AnalysisContract.Source.VIDEO),
                "出观众反馈报告，参考视频评论，不看画面", Set.of(AnalysisContract.Source.COMMENT));
        cases.forEach((request, sources) -> assertEquals(sources,
                meaning.resolve(request, date, at.toInstant(), page).reading().sources(), request));
    }
    @Test void aQuestionAboutSparseFeedbackDoesNotExcludeItsSources() {
        var meaning = TaskMeaning.defaults();
        var page = new RequestContext("1001");
        var spec = meaning.resolve("帮我看看视频1001过去七天是不是基本没人评论、光剩弹幕了？还是结合画面，再给我出份报告看看。",
                at.toLocalDate(), at.toInstant(), page);
        assertEquals("audience.report", spec.type());
        assertEquals(Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.DANMAKU,
                AnalysisContract.Source.VIDEO), spec.reading().sources());
        assertEquals(Set.of(AnalysisContract.Source.COMMENT, AnalysisContract.Source.DANMAKU),
                meaning.resolve("出观众反馈报告，是不是很少人评论和发弹幕？不是看画面",
                        at.toLocalDate(), at.toInstant(), page).reading().sources());
    }
    @Test void invalidAndConflictingRangesCannotBecomeAllTimeOrLoseMetricDateConstraints() {
        for(String invalid:new String[]{"最近0天","最近31天","最近7天和最近30天","2026-10-10和2026-10-20","2026-10-20到2026-10-10","2026-10-10到2026-10-20和昨天","2026-10-10到2026-10-20 12点到13点"})
            assertThrows(RuntimeException.class,()->DanmakuReportTask.parse("分析视频1001 "+invalid+" 的评论和弹幕报告",at.toLocalDate(),at),invalid);
        assertThrows(AgentException.class,()->ClarificationInputs.combine("查询视频1001的弹幕数","2026-10-10到2026-10-20",at.toLocalDate()));
        assertThrows(AgentException.class,()->ClarificationInputs.combine("视频1001评论报告","视频1002和视频1003，从2026-10-10到2026-10-20",at.toLocalDate()));
    }

    @Test
    void memoryRepositoryResumesBoundaryClarificationsWithoutDroppingConfirmedVideo() {
        var clock = Clock.fixed(Instant.parse("2026-11-09T16:00:00Z"), DanmakuTypes.ZONE);
        var repository = new com.tianmu.agent.adapters.storage.MemoryRunRepository();
        repository.businessClock(clock);
        var owner = new AgentTypes.AccessScope("demo", "alice", Set.of(1001L));

        // H027-style comparison boundary resumption keeps explicit video ID across clause stripping
        var cmpFirst = repository.create("葱烧豆腐和葱烧鸡腿肉近7天评论弹幕对比看看，大家做豆腐还是鸡腿更容易翻车？", owner, null, null, null, null).run();
        cmpFirst.start();
        cmpFirst.clarify("当前无法把两条作品放进同一份报告对比。可以分别生成两份反馈报告，你想分开查看吗？");
        assertTrue(ClarificationInputs.isBoundaryClarification(cmpFirst.snapshot()));
        var cmpSecond = repository.create("那就先出葱烧豆腐（视频1001）近7天的观众反馈报告", owner, cmpFirst.sessionId, null, cmpFirst.id, null).run();
        assertTrue(DanmakuTarget.matcher(cmpSecond.query()).find());

        // H032-style report + teaching boundary resumption avoids STORAGE_REQUIRED and strips teaching clause
        var teachFirst = repository.create("肥牛抱蛋 10-20 到 11-09 出报告，另外顺便给我讲讲怎么拍摄美食短视频光线更好看。", owner, null, null, null, null).run();
        teachFirst.start();
        teachFirst.clarify("你同时需要观众报告和拍摄教学。我可以先做反馈报告，拍摄教学需要另行处理。要先做报告吗？");
        assertTrue(ClarificationInputs.isBoundaryClarification(teachFirst.snapshot()));
        var teachSecond = repository.create("那就先把肥牛抱蛋的观众反馈报告做出来", owner, teachFirst.sessionId, null, teachFirst.id, null).run();
        assertTrue(teachSecond.query().contains("10-20 到 11-09"), teachSecond.query());

        // Non-report non-boundary clarifications still require persistent storage in MemoryRunRepository
        var plain = repository.create("帮我确认昨天某件杂事", owner, null, null, null, null).run();
        plain.start();
        plain.clarify("请补充细节");
        assertEquals("STORAGE_REQUIRED", assertThrows(AgentException.class,
                () -> repository.create("好的就这个", owner, plain.sessionId, null, plain.id, null)).code());

        String combinedFeedback = ClarificationInputs.combine(
                "葱烧豆腐和葱烧鸡腿肉近7天评论弹幕对比看看，大家做豆腐还是鸡腿更容易翻车？",
                "那就先出葱烧豆腐（视频1001）近7天的观众反馈报告",
                at.toLocalDate(), at.toInstant());
        assertFalse(combinedFeedback.contains("（）"), combinedFeedback);
        assertFalse(combinedFeedback.contains("()"), combinedFeedback);
        assertTrue(combinedFeedback.startsWith("视频1001 "), combinedFeedback);
        assertTrue(combinedFeedback.contains("用户补充：那就先出葱烧豆腐"), combinedFeedback);

        String combinedReport = ClarificationInputs.combine(
                "给我生成（视频1001）近7天弹幕报告", "重点看评论，从2026-11-03到2026-11-09", at.toLocalDate(), at.toInstant());
        assertFalse(combinedReport.contains("（）"), combinedReport);
        assertFalse(combinedReport.contains("()"), combinedReport);
        assertTrue(combinedReport.startsWith("视频1001 "), combinedReport);
    }
}
