package com.tianmu.agent.preparation;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
class VideoDiscoveryTest {
    @Test void titleAndLastWeekArePublicationFiltersNotAnArbitraryVideoSelection(){
        var q=VideoDiscovery.request("分析我上周那个小鸭视频的评论",LocalDate.of(2026,11,3)).orElseThrow();
        assertEquals("小鸭",q.query());assertEquals(LocalDate.of(2026,10,26),q.startDate());assertEquals(LocalDate.of(2026,11,2),q.endDate());
        assertTrue(VideoDiscovery.request("分析视频1001昨天的评论",LocalDate.of(2026,11,3)).isEmpty());
        assertTrue(VideoDiscovery.request("视频创作应该怎么做",LocalDate.of(2026,11,3)).isEmpty());
        assertTrue(VideoDiscovery.request("就是现在的视频",LocalDate.of(2026,11,3)).isEmpty());
        assertTrue(VideoDiscovery.request("我发现最近一周我的视频没有评论，帮我复盘看看视频画面",LocalDate.of(2026,11,3)).isEmpty());
        assertEquals("木榫",VideoDiscovery.request("讲木榫的视频",LocalDate.of(2026,11,3)).orElseThrow().query());
        assertEquals("摔100次 露营灯",VideoDiscovery.request("摔100次测露营灯的视频",LocalDate.of(2026,11,3)).orElseThrow().query());
        assertEquals("摇两百次 保温壶",VideoDiscovery.request("我那条摇两百次测保温壶的视频",LocalDate.of(2026,11,3)).orElseThrow().query());
        assertTrue(VideoDiscovery.request("分析这个视频上周的评论",LocalDate.of(2026,11,3)).isEmpty());
        assertEquals("分析上周的评论和视频内容",VideoDiscovery.analysisText("分析上周的评论和视频内容"));
        assertEquals("分析我那个小鸭视频昨天的评论",VideoDiscovery.analysisText("分析我上周那个小鸭视频昨天的评论"));
        assertEquals("分析视频1001上周的评论",VideoDiscovery.analysisText("分析视频1001上周的评论"));
    }
    @org.junit.jupiter.api.Test void discoversVideoTitlesWithoutExactIdAndIgnoresCalendarYears(){
        var date=LocalDate.of(2026,11,7);
        assertEquals("各国龙的 AI 形象大比拼",VideoDiscovery.request("帮我看下各国龙的 AI 形象大比拼这期视频的留言",date).orElseThrow().query());
        assertEquals("各国龙的 AI 形象大比拼",VideoDiscovery.request("分析《各国龙的 AI 形象大比拼》的评论",date).orElseThrow().query());
        assertFalse(com.tianmu.agent.core.DanmakuTarget.matcher("视频2026年11月3日的留言").find());
    }
    @Test void recentReportReferenceDoesNotTurnNewReportRequestsIntoLookups(){
        assertTrue(VideoDiscovery.historicalReport("把刚才那份报告里的原话翻出来，顺便说下报告什么时候生成的"));
        assertTrue(VideoDiscovery.historicalReport("我刚刚生成的这份复盘在哪？"));
        assertFalse(VideoDiscovery.historicalReport("我刚才看了视频，帮我给观众反馈写份报告"));
    }
    @Test void stage8aStripsShunshouShundaoAndNarrowsCrossEpisodeBySeriesStem(){
        var date=LocalDate.of(2026,11,10);
        String o086="行第二集我看完心里有数了，顺手把第一集近30天的评论弹幕加画面也照同样格式帮我出一遍。";
        assertEquals("第一集",VideoDiscovery.candidateSearch(o086,date).orElseThrow().query());
        assertEquals("第一集",VideoDiscovery.candidateSearch("先别写报告了，顺手把第一集也找出来看看里面评价怎么样",date).orElseThrow().query());
        assertEquals("第3期",VideoDiscovery.candidateSearch("顺道把第3期也找出来看看评价",date).orElseThrow().query());

        var boris1=new com.tianmu.agent.query.VideoSearchPort.Candidate("10007","【鲍里斯：红色利刃】红色警戒电影级AI短片 第一集 坐标",220000,Instant.now());
        var other1=new com.tianmu.agent.query.VideoSearchPort.Candidate("20001","海豹纪录片 第一集",180000,Instant.now());
        com.tianmu.agent.query.VideoSearchPort.Page narrowed=VideoDiscovery.searchWithSeriesContext(
                new com.tianmu.agent.query.VideoSearchPort.Search("第一集",null,null,0,5),
                "【鲍里斯：红色利刃】红色警戒电影级AI短片第二集",
                search->{
                    if(search.query().contains("鲍里斯") || search.query().contains("红色警戒"))
                        return new com.tianmu.agent.query.VideoSearchPort.Page(List.of(boris1),1,false);
                    return new com.tianmu.agent.query.VideoSearchPort.Page(List.of(boris1,other1),2,false);
                });
        assertEquals(1,narrowed.items().size());
        assertEquals("10007",narrowed.items().get(0).videoId());

        com.tianmu.agent.query.VideoSearchPort.Page fallback=VideoDiscovery.searchWithSeriesContext(
                new com.tianmu.agent.query.VideoSearchPort.Search("第一集",null,null,0,5),
                "完全不相干的新系列第二集",
                search->search.query().equals("第一集")
                        ?new com.tianmu.agent.query.VideoSearchPort.Page(List.of(boris1,other1),2,false)
                        :new com.tianmu.agent.query.VideoSearchPort.Page(List.of(),0,false));
        assertEquals(2,fallback.items().size());
    }

    @Test
    void confirmedTitleAndUnsupportedClauseStrippingMatchRulesStrictly() {
        var biz = LocalDate.of(2026, 11, 10);
        assertTrue(VideoDiscovery.confirmedTitle("OPPO Find X10的评论", biz, "OPPO Find X10 真机测评"));
        assertTrue(VideoDiscovery.confirmedTitle("Zen Find 2代上手评论", biz, "Zen Find Mark II 上手体验"));
        assertEquals("红色警戒", VideoDiscovery.plannerSearch("从第一期《红色警戒》开始看看评论", biz).orElseThrow().query());
        assertEquals("葱烧豆腐", VideoDiscovery.plannerSearch("帮我查倒推那条《葱烧豆腐》的评论", biz).orElseThrow().query());
        assertEquals("葱烧豆腐", VideoDiscovery.plannerSearch("帮我查倒推那条葱烧豆腐视频的评论", biz).orElseThrow().query());
        assertFalse(VideoDiscovery.confirmedTitle("最近发的那条提到过热关机的视频，帮我看看评论", biz, "索尼 FX3 固件更新记录"));

        String h027 = AudienceReportTask.stripConfirmedUnsupportedClauses("视频21和视频22对比反馈\n用户补充：那就先出视频21的报告", 2);
        assertFalse(h027.contains("视频22"), h027);
        assertTrue(h027.contains("视频21"), h027);

        String h032 = AudienceReportTask.stripConfirmedUnsupportedClauses("视频21做报告，顺便教我拍摄灯光\n用户补充：那就先把视频21的报告做出来", 1);
        assertTrue(h032.contains("视频21"), h032);
        assertFalse(h032.substring(0, h032.indexOf("\n用户补充：")).contains("灯光"), h032);
    }

    @Test
    void candidateRejectionClarificationExtractsNewTargetAndOverridesPriorSearch() {
        var biz = LocalDate.of(2026, 11, 10);
        assertEquals(Optional.of("花椒小煎鸡"), VideoDiscovery.clarificationTitle("都不是，我要找花椒小煎鸡，帮我出10-25到11-09结合画面的观众反馈报告"));
        assertEquals(Optional.of("葱烧豆腐"), VideoDiscovery.clarificationTitle("都不是，我要找《葱烧豆腐》"));
        assertEquals(Optional.empty(), VideoDiscovery.clarificationTitle("都不是"));
        assertEquals(Optional.empty(), VideoDiscovery.clarificationTitle("都不是，换别的"));
        assertEquals(Optional.empty(), VideoDiscovery.clarificationTitle("一个都不是"));

        String combinedWithNew = "《花椒小煎鸡》 带toufu的那期美食到结合画面给我出份评论弹幕报告。\n用户补充：都不是，我要找花椒小煎鸡，帮我出2026-10-25到2026-11-09结合画面的观众反馈报告";
        assertEquals("花椒小煎鸡", VideoDiscovery.plannerSearch(combinedWithNew, biz).orElseThrow().query());

        String combinedFeedbackWithNew = "带toufu的那期美食10-14到11-09结合画面出报告\n用户补充：都不是，我要找花椒小煎鸡";
        assertEquals("花椒小煎鸡", VideoDiscovery.plannerSearch(combinedFeedbackWithNew, biz).orElseThrow().query());

        String combinedPureRejection = "带toufu的那期美食到结合画面给我出份评论弹幕报告。\n用户补充：都不是，换一个";
        assertTrue(VideoDiscovery.plannerSearch(combinedPureRejection, biz).isEmpty());
        assertTrue(VideoDiscovery.shortLatinTitle(combinedPureRejection).isEmpty());
    }
}
