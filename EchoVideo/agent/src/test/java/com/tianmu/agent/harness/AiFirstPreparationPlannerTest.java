package com.tianmu.agent.harness;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.application.*;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.AnalysisContract.Source;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.query.*;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.spi.TaskExecutionPolicy;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;

class AiFirstPreparationPlannerTest {
    private static final Duration SHORT = Duration.ofSeconds(2);
    private static final Instant NOW = Instant.parse("2026-11-09T16:00:00Z");
    private static final AccessScope OWNER = new AccessScope("test", "owner", Set.of(21L, 22L), null, Set.of(21L, 22L, 23L));
    private static final List<VideoSearchPort.Candidate> VIDEOS = List.of(
            new VideoSearchPort.Candidate("21", "夜市人物记录", 660_000L, NOW.minusSeconds(3600)),
            new VideoSearchPort.Candidate("22", "冬日公园记录", 520_000L, NOW.minusSeconds(7200)));
    private static final PlanTimeRange ALL = new PlanTimeRange(TimeMode.ALL_TIME, null, null);
    private static final PlanTimeRange ONE_DAY = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-09T00:00:00", "2026-11-10T00:00:00");

    @Test void oneModelCallForCompleteReportUsesPlannedSourcesAndTopic() {
        var outcome = prepare("视频21做一页观众总结", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), Set.of(Source.COMMENT, Source.VIDEO), DeliveryMode.REPORT,
                        "摊主之间的协作", ONE_DAY, null, false, false));
        assertEquals(Route.HARNESS, outcome.result.route());
        assertEquals(1, outcome.run.snapshot().preparationCalls());
        assertTrue(outcome.candidates.isEmpty());
        assertEquals("摊主之间的协作", outcome.spec().reading().reportFocus());
        assertEquals(Set.of(Source.COMMENT, Source.VIDEO), outcome.spec().reading().sources());
        assertEquals("2026-11-09T00:00", outcome.spec().conditions().get("start"));
        assertEquals("AI_PLANNED", outcome.result.request().resolution().reason());
    }

    @ParameterizedTest
    @ValueSource(strings = {"上一份要拿原话", "画面也带上并重新做", "单独梳理昨天的反馈后重出一份", "强制刷新然后重新分析"})
    void naturalFollowupsHaveTheFullPriorTaskAndRecentMessages(String query) {
        var memory = prior();
        var outcome = prepare(query, null, memory, plan("audience-report", List.of(), Set.of(Source.COMMENT, Source.VIDEO),
                DeliveryMode.REPORT, "", ONE_DAY, null, true, true));
        assertEquals(memory.focus(), outcome.input.memory().focus());
        assertEquals(memory.recent(), outcome.input.memory().recent());
        assertEquals(memory.olderSummary(), outcome.input.memory().olderSummary());
        assertEquals(21L, outcome.spec().conditions().get("video_id"));
        assertEquals("prior_focus", outcome.spec().provenance().get("video_id"));
        assertTrue(outcome.spec().reading().forceReanalysis());
        assertEquals(outcome.spec(), outcome.run.memory().focus().task());
    }

    @Test void anExplicitSwitchIsolatesOldHistoryBeforeTheModelCall() {
        var outcome = prepare("视频22做新报告", null, prior(), report(List.of()));
        assertNull(outcome.input.memory().focus());
        assertTrue(outcome.input.memory().recent().isEmpty());
        assertEquals("", outcome.input.memory().olderSummary());
        assertEquals("22", outcome.run.memory().focus().referenceVideoId());
    }

    @Test void aSwitchThroughAnOwnedCandidateIsolatesOldHistoryBeforeExecution() {
        var outcome = prepare("《冬日公园记录》做新报告", null, prior(), report(List.of(22L)));
        assertNotNull(outcome.input.memory().focus());
        assertTrue(outcome.run.memory().recent().isEmpty());
        assertEquals("22", outcome.run.memory().focus().referenceVideoId());
    }

    @Test void colloquialTargetUsesOnlyTheOwnedCandidateList() {
        var outcome = prepare("那支天冷的时候拍的作品出个总结", null, MemoryTypes.View.empty(), report(List.of(22L)));
        assertEquals(VIDEOS, outcome.candidates);
        assertNull(outcome.spec());
        assertEquals(Route.CLARIFY,outcome.result.route());
        assertEquals(1, outcome.run.snapshot().preparationCalls());
    }

    @Test void multipleMatchesProduceTheExistingSelectionCard() {
        var outcome = prepare("那支记录出个总结", null, MemoryTypes.View.empty(), report(List.of(21L, 22L)));
        assertEquals(Route.CLARIFY, outcome.result.route());
        assertTrue(outcome.result.clarification().contains("夜市人物记录"));
        assertEquals(22L, ResourceSelection.chosenCandidate(outcome.result.clarification(), "第二个").orElseThrow().videoId());
    }

    @Test void rollingMonthUsesThirtyDaysAndStillRejectsCalendarMonth() {
        var query = "视频21过去一个月的评论和弹幕，做个报告";
        for (String start : List.of("2026-10-11T00:00:00", "2026-10-10T00:00:00")) {
            var range = new PlanTimeRange(TimeMode.EXPLICIT, start, "2026-11-10T00:00:00");
            var outcome = prepare(query, null, MemoryTypes.View.empty(), plan("audience-report", List.of(),
                    Set.of(Source.COMMENT, Source.DANMAKU), DeliveryMode.REPORT, "", range, null, false, false));
            if (start.startsWith("2026-10-11")) assertEquals("2026-10-11T00:00", outcome.spec().conditions().get("start"));
            else {
                assertNull(outcome.spec());
                assertEquals("INVALID_TIME_RANGE",outcome.result.request().resolution().clarificationReason());
            }
        }
    }

    @Test void onlyExplicitTopCommentRequestsUseRankedOriginals() {
        for (String text : List.of("视频21评论区赞最多的那一条说了什么，类似的热评有几条？",
                "视频21点赞最高的评论是什么？")) {
            var result = prepare(text, null, MemoryTypes.View.empty(), plan("comment-analysis", List.of(),
                    Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "", ALL, null, false, false));
            assertEquals("feedback-ranked-comments-v1", FeedbackTaskPolicy.quickRequest(result.spec()).rulesVersion());
            assertNull(result.spec().provenance().get("comment_ranking_count"));
        }
        var top5 = prepare("视频21列出前5条热评", null, MemoryTypes.View.empty(), plan("comment-analysis", List.of(),
                Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "", ALL, null, false, false));
        assertEquals("feedback-ranked-comments-v1", FeedbackTaskPolicy.quickRequest(top5.spec()).rulesVersion());
        assertEquals("5", top5.spec().provenance().get("comment_ranking_count"));

        for (String text : List.of("视频21点赞最高的评论，列出前5条", "视频21热评，请展示前五条")) {
            var ranked = prepare(text, null, MemoryTypes.View.empty(), plan("comment-analysis", List.of(),
                    Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "", ALL, null, false, false));
            assertEquals("feedback-ranked-comments-v1", FeedbackTaskPolicy.quickRequest(ranked.spec()).rulesVersion());
            assertEquals("5", ranked.spec().provenance().get("comment_ranking_count"), text);
        }
        var replies = prepare("视频21点赞最高的评论，列出前5条回复", null, MemoryTypes.View.empty(),
                plan("comment-analysis", List.of(), Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "", ALL, null, false, false));
        assertNull(replies.spec().provenance().get("comment_ranking_count"));

        var top12 = prepare("视频21点赞最高的前12条评论", null, MemoryTypes.View.empty(), plan("comment-analysis", List.of(),
                Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "", ALL, null, false, false));
        assertEquals("feedback-ranked-comments-v1", FeedbackTaskPolicy.quickRequest(top12.spec()).rulesVersion());
        assertEquals("12", top12.spec().provenance().get("comment_ranking_count"));

        var top3Cn = prepare("视频21最赞的三条热评", null, MemoryTypes.View.empty(), plan("comment-analysis", List.of(),
                Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "", ALL, null, false, false));
        assertEquals("feedback-ranked-comments-v1", FeedbackTaskPolicy.quickRequest(top3Cn.spec()).rulesVersion());
        assertEquals("3", top3Cn.spec().provenance().get("comment_ranking_count"));

        for (String text : List.of("视频21评论里大家都在讨论什么", "视频21不要只看最高赞评论，分析整体趋势",
                "视频21不要只看前5条热评，分析整体趋势", "视频21评论区前5条评论",
                "视频21评论里有人说过“点赞最高的评论”吗", "视频21评论里有人说过“前5条热评”吗",
                "视频21列出前50条热评", "视频21点赞最高的评论，列出前21条")) {
            var result = prepare(text, null, MemoryTypes.View.empty(), plan("comment-analysis", List.of(),
                    Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "高赞评论", ALL, null, false, false));
            assertEquals("feedback-quick-v1", FeedbackTaskPolicy.quickRequest(result.spec()).rulesVersion(), text);
            assertNull(result.spec().provenance().get("comment_ranking_count"), text);
        }
        var report = prepare("视频21点赞最高的评论，写报告", null, MemoryTypes.View.empty(), report(List.of()));
        assertEquals("feedback-analysis-v1",FeedbackTaskPolicy.request(report.spec()).rulesVersion());
    }

    @Test void aRelatedOlderTitleStaysSelectableWithoutBeingAutoConfirmed() {
        var recent = new ArrayList<VideoSearchPort.Candidate>();
        for (int i=1; i<=6; i++) recent.add(new VideoSearchPort.Candidate(""+i, "城市散步"+i, 5000L, NOW));
        var suggested = new VideoSearchPort.Candidate("7","湖边木屋",5000L,NOW);
        recent.add(suggested);
        recent.add(new VideoSearchPort.Candidate("8","山中木屋",5000L,NOW.minusSeconds(4000)));
        var question = ResourceSelection.unconfirmedTitleQuestion(recent,suggested,false);
        assertEquals(7L,ResourceSelection.chosenCandidate(question,"第一个").orElseThrow().videoId());
        assertEquals(8L,ResourceSelection.chosenCandidate(question,"第二个").orElseThrow().videoId());
        assertTrue(ResourceSelection.chosenCandidate(question,"木屋").isEmpty());
        assertTrue(ResourceSelection.chosenCandidate(question,"山中木屋").isPresent());
    }

    @Test void aRecentVideoIsNotProofOfAnUnmatchedShortTitle() {
        String query = "带cedar的那期，给我写份观众报告";
        VideoSearchPort search = (request, owner, control) -> {
            if (request.query().isEmpty()) return new VideoSearchPort.Page(VIDEOS, 2, false);
            assertEquals("cedar", request.query());
            return new VideoSearchPort.Page(List.of(), 0, false);
        };
        var unverified = run(query, null, MemoryTypes.View.empty(), report(List.of(22L)),
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(), search);
        assertEquals(VIDEOS, unverified.candidates());
        assertEquals(Route.CLARIFY, unverified.result.route());
        assertEquals("INVALID_VIDEO_MATCH", unverified.result.request().resolution().clarificationReason());
        var question = unverified.result.clarification();
        assertEquals(22L, ResourceSelection.chosenCandidate(question, "第一个").orElseThrow().videoId());
        assertTrue(ResourceSelection.chosenCandidate(question, "第二个").isEmpty());
        assertNull(unverified.spec());

        var verified = run(query, null, MemoryTypes.View.empty(), report(List.of(21L)),
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(), (request, owner, control) -> {
                    assertEquals("cedar", request.query());
                    return new VideoSearchPort.Page(List.of(
                            new VideoSearchPort.Candidate("21", "Cedar 木工日记", 120_000, NOW)), 1, false);
                });
        assertEquals(Route.HARNESS, verified.result.route());
        assertEquals(21L, verified.spec().conditions().get("video_id"));
        var chosen = prepare("视频22，" + query, null, MemoryTypes.View.empty(), report(List.of()));
        assertEquals(22L, chosen.spec().conditions().get("video_id"));
    }

    @Test void hallucinatedCandidateIsRejectedEvenIfTheVideoExistsOutsideTheOwnedList() {
        var outcome = prepare("那支记录出个总结", null, MemoryTypes.View.empty(), report(List.of(23L)));
        assertEquals(Route.CLARIFY, outcome.result.route());
        assertNull(outcome.spec());
    }

    @Test void findSpokenNamesEvenInPlainQuestionsAndKeepTimeOutOfPublicationFilters() {
        for (String q : List.of("换一篇，看一眼湖边木屋近7天的吧，结合画面和弹幕出个复盘报告。",
                "湖边木屋10月25号到11月9号评论里有人提到松树吗？","湖边木屋近七天帮我结合片子归纳一下留言")) {
            var search=VideoDiscovery.plannerSearch(q,LocalDate.of(2026,11,10)).orElseThrow();
            assertEquals("湖边木屋",search.query());
            assertNull(search.startDate());
            assertNull(search.endDate());
        }
    }

    @Test void modelNameSurvivesGenericEpisodeAndTwoFeaturesResolveOnlyUniqueTitle() {
        assertEquals("Zen Find X90",VideoDiscovery.request("Zen Find X90那个上手视频近一个月出报告",LocalDate.now()).orElseThrow().query());
        for (boolean ambiguous : List.of(false,true)) {
            var rows=List.of(new VideoSearchPort.Candidate("21","摔1万次 Nova 测评",5000,NOW),
                    new VideoSearchPort.Candidate("22",ambiguous ? "Nova 摔1万次复测" : "Nova 上手",5000,NOW));
            var result=run("旗舰Nova摔一万次那个视频，出报告",null,MemoryTypes.View.empty(),report(List.of(21L,22L)),
                    new AtomicReference<>(),new AtomicReference<>(),aiPolicy(),(q,o,c)->new VideoSearchPort.Page(rows,2,false));
            if (ambiguous) assertNull(result.spec());
            else assertEquals(21L,result.spec().conditions().get("video_id"));
        }
    }

    @Test void phoneticAndVisualGuessesRequireConfirmationAndPreserveTheChosenRequest() {
        for (var ids : List.of(List.of(21L), List.of(21L,22L))) {
            var rows=VIDEOS.stream().filter(v->ids.contains(Long.valueOf(v.videoId()))).toList();
            String query="带gongyuan的那期，昨天只看弹幕做报告";
            var result=run(query,null,MemoryTypes.View.empty(),report(List.of(21L)),
                    new AtomicReference<>(),new AtomicReference<>(),aiPolicy(),(q,o,c)->new VideoSearchPort.Page(rows,rows.size(),false));
            assertNull(result.spec());
            for (long id : ids) {
                var choice=ResourceSelection.chosenCandidate(result.result.clarification(),id==21?"第一条":"第二条").orElseThrow();
                var combined=com.tianmu.agent.application.ClarificationInputs.combineSelection(query,"视频"+id,
                        LocalDate.of(2026,11,10),NOW,choice);
                var selected=prepare(combined,null,MemoryTypes.View.empty(),plan("audience-report",List.of(),
                        Set.of(Source.DANMAKU),DeliveryMode.REPORT,"",ONE_DAY,null,false,false));
                assertEquals(id,selected.spec().conditions().get("video_id"));
                assertEquals("2026-11-09T00:00",selected.spec().conditions().get("start"));
                assertEquals(Set.of(Source.DANMAKU),selected.spec().reading().sources());
            }
        }
        assertNull(prepare("就一碰屏幕就闪那台电脑，出报告",null,MemoryTypes.View.empty(),report(List.of(21L))).spec());
    }

    @Test void reportEmphasisAndListedSourcesAreDifferent() {
        for (String text : List.of("重点讲评论吐槽，再配图，不是不准看视频画面","重点看评论","综合")) {
            var actual=prepare("视频21，"+text+"，出报告",null,MemoryTypes.View.empty(),report(List.of()));
            assertEquals(EnumSet.allOf(Source.class),actual.spec().reading().sources(),text);
        }
        for (String text : List.of("结合画面和弹幕","重点看弹幕，不要看评论")) {
            var actual=prepare("换成视频21，"+text+"，出报告",null,prior(),
                    plan("audience-report",List.of(),EnumSet.allOf(Source.class),DeliveryMode.REPORT,"",ALL,null,false,false));
            assertEquals(Set.of(Source.VIDEO,Source.DANMAKU),actual.spec().reading().sources());
        }
        var textOnly=prepare("视频21，结合评论和弹幕做报告",null,MemoryTypes.View.empty(),
                plan("audience-report",List.of(),EnumSet.allOf(Source.class),DeliveryMode.REPORT,"",ALL,null,false,false));
        assertEquals(Set.of(Source.COMMENT,Source.DANMAKU),textOnly.spec().reading().sources());
        var banned=prepare("视频21重点看评论，禁止看画面，出报告",null,MemoryTypes.View.empty(),report(List.of()));
        assertFalse(banned.spec().reading().sources().contains(Source.VIDEO));
    }

    @Test void separateUnsupportedGoalsBeforeReadingAnyData() {
        for (String query : List.of("春游和冬游近7天评论弹幕对比看看","视频21和视频22对比反馈",
                "视频21做报告，顺便讲讲怎么拍摄短视频光线更好看","教我怎么打光，另外视频21出报告",
                "视频21一共有多少播放、多少赞，只要这两个数","视频21结合收藏数分析转化，出报告")) {
            var result=prepare(query,null,MemoryTypes.View.empty(),report(List.of(21L)));
            assertNull(result.spec(),query);
            assertTrue(result.result.clarification().matches("(?s).*(比较|对比|教学|播放量|转化).*"),query);
        }
        String query="视频21昨天做报告，顺便查查11月8日投币收藏";
        var partial=prepare(query,null,MemoryTypes.View.empty(),plan("audience-report",List.of(),
                Set.of(Source.COMMENT),DeliveryMode.REPORT,"",ONE_DAY,null,false,false));
        assertEquals("2026-11-09T00:00",partial.spec().conditions().get("start"));
        assertTrue(AnalysisSourceSelection.mixedBoundaryNotice(query).contains("收藏"));
    }

    @Test void roundedDurationDoesNotCreateAPositionButExplicitOverrunStillFails() {
        var row=new VideoSearchPort.Candidate("21","雨景",48800L,NOW);
        for (var query:List.of("《雨景》结合着49秒片子出报告","《雨景》看第45秒到49秒出报告")) {
            var result=run(query,null,MemoryTypes.View.empty(),plan("audience-report",List.of(21L),
                    Set.of(Source.COMMENT,Source.VIDEO),DeliveryMode.REPORT,"",ALL,new PlanPlaybackRange(0,49000),false,false),
                    new AtomicReference<>(),new AtomicReference<>(),aiPolicy(),(q,o,c)->new VideoSearchPort.Page(List.of(row),1,false));
            assertEquals(query.contains("片子"),result.spec()!=null,query);
        }
    }

    @Test void unconfirmedTargetDoesNotUseFirstOwnedCandidate() {
        var outcome = prepare("做一份反馈报告", null, MemoryTypes.View.empty(), report(List.of()));
        assertEquals(Route.CLARIFY, outcome.result.route());
        assertNull(outcome.spec());
    }

    @Test void aCurrentPageCanBeSelectedWithoutQueryingOwnedVideos() {
        var outcome = prepare("这个视频做一份反馈报告", new RequestContext("21"), MemoryTypes.View.empty(), report(List.of()));
        assertEquals("page_context", outcome.spec().provenance().get("video_id"));
        assertTrue(outcome.candidates.isEmpty());
    }

    @Test void aPlannerEchoOfTheMatchingPageIsAConfirmedHostTarget() {
        var outcome = prepare("当前这支视频梳理一下反馈", new RequestContext("21"), MemoryTypes.View.empty(), report(List.of(21L)));
        assertEquals(Route.HARNESS, outcome.result.route());
        assertEquals("page_context", outcome.spec().provenance().get("video_id"));
        assertTrue(outcome.candidates.isEmpty());
        var mismatch = prepare("当前这支视频梳理一下反馈", new RequestContext("21"), MemoryTypes.View.empty(), report(List.of(22L)));
        assertEquals(Route.CLARIFY, mismatch.result.route());
    }

    @Test void clarificationUsesModelQuestionWhenFactsDoNotResolveIt() {
        var proposal = new PreparationPlan("audience-report", List.of(), List.of(), Set.of(Source.COMMENT),
                DeliveryMode.REPORT, "", null, null, false, false, false, false, true, "你想看哪天的反馈？",
                ClarificationIssue.MISSING_FIELDS, List.of("time_range"));
        var outcome = prepare("视频21报告有个时间限制", null, MemoryTypes.View.empty(), proposal);
        assertEquals(Route.CLARIFY, outcome.result.route());
        assertEquals("你想看哪天的反馈？", outcome.result.clarification());
    }

    @Test void historicalQuoteRetainsOnlyAnExplicitExactLikesConstraint() {
        var historical = plan("report-query", List.of(), Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT,
                "评价", ALL, null, false, true);
        var exact = prepare("上一份里 120 个赞的那句原话", null, prior(), historical);
        assertEquals(120L, exact.spec().conditions().get("historical_quote_likes"));
        var approximate = prepare("上一份想看至少 120 个赞的原话", null, prior(), historical);
        assertFalse(approximate.spec().conditions().containsKey("historical_quote_likes"));
        assertEquals(120L, ResourceSelection.exactHistoricalLikes("点赞数等于１２０的原话"));
        assertNull(ResourceSelection.exactHistoricalLikes("120 至 140 赞的原话"));
        assertNull(ResourceSelection.exactHistoricalLikes("120 赞或者 121 赞的原话"));
        var ranked = prepare("看看前一份报告的两条点赞最多的原话", null, prior(), historical);
        assertEquals(2, ranked.spec().conditions().get("historical_quote_top_liked"));
        assertEquals(3, ResourceSelection.topLikedHistoricalQuotes("找最赞的三条原话"));
    }

    @Test void refreshingAGeneralFeedbackReportKeepsOtherPriorTextSources() {
        var proposal = plan("audience-report", List.of(), Set.of(Source.COMMENT, Source.VIDEO), DeliveryMode.REPORT,
                "", ALL, null, true, true);
        var refreshed = prepare("重做上一份，结合画面看看近来的留言", null, prior(), proposal);
        assertEquals(Set.of(Source.COMMENT, Source.DANMAKU, Source.VIDEO), refreshed.spec().reading().sources());
        var explicit = prepare("重做上一份，接下来只看评论，结合画面", null, prior(), proposal);
        assertEquals(Set.of(Source.COMMENT, Source.VIDEO), explicit.spec().reading().sources());
    }

    @Test void refreshesVideoOnlyWhenThePlannerExplicitlyRequestsFreshVisualEvidence() {
        var sources = Set.of(Source.COMMENT, Source.DANMAKU, Source.VIDEO);
        var lastWeek = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-03T00:00:00", "2026-11-10T00:00:00");
        var reuse = plan("audience-report", List.of(), sources, DeliveryMode.REPORT, "", lastWeek, null, true, true);
        var redraw = prepare("换成最近一周，重做这份报告", null, prior(), reuse);
        assertTrue(redraw.spec().reading().forceReanalysis());
        assertFalse(redraw.spec().reading().forceVideoRefresh());

        var fresh = new PreparationPlan("audience-report", List.of(), List.of(), sources, DeliveryMode.REPORT,
                "", ALL, null, true, true, false, true, false, null, ClarificationIssue.NONE, List.of());
        var renewed = prepare("重做这份报告，重新看片，别复用看过的画面", null, prior(), fresh);
        assertTrue(renewed.spec().reading().forceVideoRefresh());
        assertTrue(renewed.spec().reading().withReportFocus("片头节奏").forceVideoRefresh());
    }

    @Test void screenTextIsFrozenOnlyForABoundedVideoOnlyAnswer() {
        var proposal = new PreparationPlan("video-content", List.of(), List.of(21L), Set.of(Source.VIDEO),
                DeliveryMode.QUICK_CHAT, "", null, new PlanPlaybackRange(1_000, 4_000),
                false, false, true, false, false, null, ClarificationIssue.NONE, List.of());
        var outcome = prepare("看一下视频21第1秒到第4秒的屏幕写了什么", null, MemoryTypes.View.empty(), proposal);
        assertTrue(outcome.spec().reading().screenTextOnly());
        assertEquals(1_000L, outcome.spec().reading().videoStartMs());
    }

    @Test void anUnstatedYearCanBeAnchoredOnlyToTheMatchingBusinessWindow() {
        var proposal = plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT,
                "", new PlanTimeRange(TimeMode.EXPLICIT, "2025-10-27T00:00:00", "2025-11-09T00:00:00"), null, false, false);
        var implicit = prepare("视频21从10月27号到11月8号分析反馈", null, MemoryTypes.View.empty(), proposal);
        assertEquals(Route.HARNESS, implicit.result.route());
        assertEquals("2026-10-27T00:00", implicit.spec().conditions().get("start"));
        assertEquals("2026-11-09T00:00", implicit.spec().conditions().get("end"));
        assertEquals(Route.CLARIFY, prepare("视频21从2025年10月27号到11月8号分析反馈", null,
                MemoryTypes.View.empty(), proposal).result.route());
        assertEquals(Route.CLARIFY, prepare("视频21从10月26号到11月8号分析反馈", null,
                MemoryTypes.View.empty(), proposal).result.route());
    }

    @Test void quickChatCanUseTheSameFeedbackSourcesWithoutCreatingAReport() {
        var outcome = prepare("视频21你给我说两句就行", null, MemoryTypes.View.empty(),
                plan("comment-analysis", List.of(), Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT,
                        "夜市环境", ALL, null, false, false));
        assertEquals("comments.analysis", outcome.spec().type());
        assertFalse(outcome.spec().reading().reportRequired());
        assertEquals(DanmakuTypes.ALL_TIME_START.toString(), outcome.spec().conditions().get("start"));
    }

    @Test void publicVideoPermitsPicturesButRejectsPrivateFeedback() {
        var video = prepare("视频23单看画面", null, MemoryTypes.View.empty(),
                plan("video-content", List.of(), Set.of(Source.VIDEO), DeliveryMode.QUICK_CHAT,
                        "", null, new PlanPlaybackRange(4000, 20000), false, false));
        assertEquals("video.content", video.spec().type());
        assertEquals(20_000L, video.spec().conditions().get("end_ms"));
        assertEquals("FORBIDDEN", assertThrows(AgentException.class, () ->
                prepare("视频23看评论并整理报告", null, MemoryTypes.View.empty(), report(List.of()))).code());
    }

    @Test void explicitlyUnauthorizedVideoIsBlockedBeforeModelOrCandidateLookup() {
        var calls = new AtomicReference<Input>();
        assertEquals("FORBIDDEN", assertThrows(AgentException.class, () -> run("视频800001查弹幕", null,
                MemoryTypes.View.empty(), report(List.of()), calls, new AtomicReference<>(), aiPolicy())).code());
        assertNull(calls.get());
        for (var url : List.of("/video/23", "https://example.test/video/800001?from=home")) {
            assertEquals("FORBIDDEN",assertThrows(AgentException.class, () ->
                    prepare(url+" 看评论并整理报告",null,MemoryTypes.View.empty(),report(List.of()))).code());
        }
    }

    @Test void faqSkipsThePlanner() {
        try (var fixture = new HarnessLifecycleTest.Fixture();
             var service = new PreparationService((input, control) -> Optional.of(new FaqAnswer("example", "1", "常见问答")),
                     new PreparationFlowTest.Model(), aiPolicy(), fixture.harness)) {
            var run = new RunState(OWNER, "怎么使用");
            var result = new AtomicReference<Result>();
            fixture.harness.execute(run, () -> { run.start(); result.set(service.prepare(run, run.message)); });
            assertEquals(Route.FAQ, result.get().route());
            assertEquals(0, run.snapshot().preparationCalls());
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"2026-11-08T00:00:00", "2027-11-11T00:00:00"})
    void reversedOrFutureFeedbackDatesRequireClarification(String end) {
        var outcome = prepare("视频21看某天反馈", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-09T00:00:00", end), null, false, false));
        assertEquals(Route.CLARIFY, outcome.result.route());
        assertNull(outcome.spec());
    }

    @Test void oneSidedCalendarRangeCannotBecomeAFullDayByGuesswork() {
        var outcome = prepare("视频21只要从11月9日开始，做一份总结", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT, "",
                        ONE_DAY, null, false, false));
        assertEquals(Route.CLARIFY, outcome.result.route());
    }

    @Test void omittedOrConflictingPlannerDatesRequireClarificationBeforeExecuting() {
        var wrongDay = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-08T00:00:00", "2026-11-09T00:00:00");
        for (var candidate : Arrays.asList(null, ALL, wrongDay)) {
            var outcome = prepare("视频21只统计昨天的评论", null, MemoryTypes.View.empty(),
                    plan("comment-analysis", List.of(), Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "",
                            candidate, null, false, false));
            assertEquals(Route.CLARIFY, outcome.result.route(), () -> "Unexpected route for " + candidate);
            assertEquals("INVALID_TIME_RANGE", outcome.result.request().resolution().clarificationReason());
            assertNull(outcome.spec());
        }
        var valid = prepare("视频21只统计昨天的评论", null, MemoryTypes.View.empty(),
                plan("comment-analysis", List.of(), Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "",
                        ONE_DAY, null, false, false));
        assertEquals(Route.HARNESS, valid.result.route());
        assertEquals("2026-11-09T00:00", valid.spec().conditions().get("start"));
    }

    @Test void checksBothClockBoundsAndIgnoresDatesInsideQuotedFeedback() {
        var correct = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-09T16:00:00", "2026-11-09T18:00:00");
        String query = "视频21从2026-11-09 16:00到2026-11-09 18:00的评论";
        assertEquals(Route.HARNESS, prepare(query, null, MemoryTypes.View.empty(),
                plan("comment-analysis", List.of(), Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "",
                        correct, null, false, false)).result.route());
        assertEquals(Route.CLARIFY, prepare(query, null, MemoryTypes.View.empty(),
                plan("comment-analysis", List.of(), Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "",
                        ONE_DAY, null, false, false)).result.route());
        var undated = prepare("视频21的评论里有没有说“昨天停电”的", null, MemoryTypes.View.empty(),
                plan("comment-analysis", List.of(), Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "",
                        null, null, false, false));
        assertEquals(DanmakuTypes.ALL_TIME_START.toString(), undated.spec().conditions().get("start"));
    }

    @Test void vaguePublicationWindowNeedsBoundsWhileExplicitIntervalsAndTitleDatesStillWork() {
        var guessed = plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT,
                "", ONE_DAY, null, false, false);
        var vague = prepare("视频21刚上线那几天，给我做个评论报告", null, MemoryTypes.View.empty(), guessed);
        assertEquals(Route.CLARIFY, vague.result.route());
        assertEquals("INVALID_TIME_RANGE", vague.result.request().resolution().clarificationReason());
        assertNull(vague.spec());
        assertEquals(Route.HARNESS, prepare("视频21刚上线那几天的评论，具体按昨天统计", null,
                MemoryTypes.View.empty(), guessed).result.route());
        var noInterval = prepare("视频21，是昨天发布的那条，做个评论报告", null,
                MemoryTypes.View.empty(), report(List.of()));
        assertEquals(DanmakuTypes.ALL_TIME_START.toString(), noInterval.spec().conditions().get("start"));
    }

    @Test void firstPublicationDayStartsAtTheConfirmedVideoTimestamp() {
        String question = "视频21刚发出来的头1天，做个评论报告";
        var exact = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-07T14:32:05", "2026-11-08T14:32:05");
        for (var guessed : Arrays.asList(ONE_DAY, ALL, null)) {
            var invalid = prepare(question, null, MemoryTypes.View.empty(),
                    plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT,
                            "", guessed, null, false, false));
            assertEquals(Route.CLARIFY, invalid.result.route());
            assertEquals("INVALID_TIME_RANGE", invalid.result.request().resolution().clarificationReason());
            assertNull(invalid.spec());
        }
        var correct = plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT,
                "", exact, null, false, false);
        for (var page : Arrays.asList(null, new RequestContext("21"), new RequestContext("22"))) {
            var accepted = prepare(question, page, MemoryTypes.View.empty(), correct);
            assertEquals(Route.HARNESS, accepted.result.route());
            assertEquals("2026-11-07T14:32:05", accepted.spec().conditions().get("start"));
            assertEquals("2026-11-08T14:32:05", accepted.spec().conditions().get("end"));
        }
        var unknown = prepare("视频22发布后头一天的评论", null, MemoryTypes.View.empty(), correct);
        assertEquals("INVALID_TIME_RANGE", unknown.result.request().resolution().clarificationReason());
        assertNull(unknown.spec());
    }

    @Test void aMatchedCandidateSuppliesItsOwnPublicationTime() {
        var correct = plan("audience-report", List.of(21L), Set.of(Source.COMMENT), DeliveryMode.REPORT,
                "", new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-06T09:15:00", "2026-11-08T09:15:00"), null, false, false);
        var result = run("夜市那期，发布后前两天的评论做份报告", null, MemoryTypes.View.empty(), correct,
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(), (request, owner, control) ->
                        new VideoSearchPort.Page(List.of(new VideoSearchPort.Candidate("21", "夜市", 120_000L,
                                Instant.parse("2026-11-06T01:15:00Z"))), 1, false));
        assertEquals(Route.HARNESS, result.result.route());
        assertEquals("2026-11-06T09:15", result.spec().conditions().get("start"));
        assertEquals("2026-11-08T09:15", result.spec().conditions().get("end"));
    }

    @Test void explicitFeedbackSourcesCannotBeReplacedByAnotherSourceOrBypassTimeChecks() {
        String query = "视频21统计昨天的评论，生成报告";
        for (var selected : List.of(Source.VIDEO, Source.DANMAKU)) {
            var result = prepare(query, null, MemoryTypes.View.empty(), plan("audience-report", List.of(),
                    Set.of(selected), DeliveryMode.REPORT, "", ONE_DAY, null, false, false));
            assertEquals("audience.report", result.spec().type());
            assertEquals(Set.of(Source.COMMENT), result.spec().reading().sources());
            assertEquals("2026-11-09T00:00", result.spec().conditions().get("start"));
        }
        var badTime = prepare(query, null, MemoryTypes.View.empty(), plan("video-content", List.of(),
                Set.of(Source.VIDEO), DeliveryMode.REPORT, "", ALL, null, false, false));
        assertNull(badTime.spec());
        assertEquals("INVALID_TIME_RANGE", badTime.result.request().resolution().clarificationReason());
        var empty = prepare(query, null, MemoryTypes.View.empty(), plan("audience-report", List.of(),
                Set.of(), DeliveryMode.REPORT, "", ONE_DAY, null, false, false));
        assertNull(empty.spec());
        assertEquals("MISSING_SOURCES", empty.result.request().resolution().clarificationReason());
        var danmaku = prepare("视频21统计昨天的弹幕，生成报告", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT,
                        "", ONE_DAY, null, false, false));
        assertEquals(Set.of(Source.DANMAKU), danmaku.spec().reading().sources());
    }

    @Test void optionalRecentVideoTimeoutLeavesBudgetForOrdinaryChat() {
        var expired = new AtomicReference<Instant>();
        VideoSearchPort slow = (request, owner, control) -> {
            assertEquals("", request.query());
            while (Instant.now().isBefore(control.deadline())) {
                control.checkpoint();
                java.util.concurrent.locks.LockSupport.parkNanos(1_000_000);
            }
            expired.set(control.deadline());
            throw new AgentException("BUSINESS_TIMEOUT", "Recent titles timed out");
        };
        var chat = run("怎么解释机会成本", null, MemoryTypes.View.empty(),
                plan("knowledge", List.of(), Set.of(), DeliveryMode.QUICK_CHAT, "", null, null, false, false),
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(), slow);
        assertNotNull(expired.get());
        assertTrue(chat.candidates.isEmpty());
        assertEquals(Route.HARNESS, chat.result.route());
        assertEquals(Intent.KNOWLEDGE, chat.result.request().intent());
        assertEquals(1, chat.run.snapshot().preparationCalls());
    }

    @Test void freezesBothExplicitTextSourcesAndRespectsExcludedSources() {
        var droppedDanmaku = plan("audience-report", List.of(), Set.of(Source.COMMENT, Source.VIDEO),
                DeliveryMode.REPORT, "", ALL, null, false, false);
        for (String scope : List.of("视频别看了，弹幕和评论都整理进报告", "评论弹幕都写进报告，评论弹幕别看视频")) {
            var both = prepare("视频21，" + scope, null, MemoryTypes.View.empty(), droppedDanmaku);
            assertEquals(Set.of(Source.COMMENT, Source.DANMAKU), both.spec().reading().sources(), scope);
        }
        var onlyComments = prepare("视频21，弹幕先别看，只看评论，写个报告", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), EnumSet.allOf(Source.class), DeliveryMode.REPORT,
                        "", ALL, null, false, false));
        assertEquals(Set.of(Source.COMMENT), onlyComments.spec().reading().sources());
    }

    @Test void verifiesRealProductDefectClaimsWithVideoByDefaultOnlyWhenAllowed() {
        var proposal = plan("audience-report", List.of(), Set.of(Source.COMMENT, Source.DANMAKU),
                DeliveryMode.REPORT, "商品质量", ALL, null, false, false);
        String defectReport = "视频21做个报告，把商品的实际缺陷和大家开玩笑的留言区分一下";
        assertEquals(EnumSet.allOf(Source.class), prepare(defectReport, null, MemoryTypes.View.empty(),
                proposal).spec().reading().sources());
        for (String restriction : List.of("，只用文字", "，别看原片", "，只看评论和弹幕", "，只看评弹")) {
            assertEquals(Set.of(Source.COMMENT, Source.DANMAKU), prepare(defectReport + restriction, null,
                    MemoryTypes.View.empty(), proposal).spec().reading().sources(), restriction);
        }
        assertEquals(Set.of(Source.COMMENT, Source.DANMAKU), prepare("视频21做个普通的吐槽总结报告", null,
                MemoryTypes.View.empty(), proposal).spec().reading().sources());
    }

    @Test void optionalRecentVideoOutageLetsOrdinaryChatContinueAndVideoWorkAskForAnId() {
        VideoSearchPort unavailable = (request, owner, control) -> {
            assertEquals("", request.query());
            throw new AgentException("BUSINESS_UNAVAILABLE", "Search unavailable");
        };
        var chat = run("怎么解释机会成本", null, MemoryTypes.View.empty(),
                plan("knowledge", List.of(), Set.of(), DeliveryMode.QUICK_CHAT, "", null, null, false, false),
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(), unavailable);
        assertEquals(Route.HARNESS, chat.result.route());
        assertEquals(Intent.KNOWLEDGE, chat.result.request().intent());
        assertEquals("unclassified", chat.spec().type());
        assertTrue(chat.candidates.isEmpty());

        var report = run("做一份反馈报告", null, MemoryTypes.View.empty(), report(List.of()),
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(), unavailable);
        assertEquals(Route.CLARIFY, report.result.route());
        assertEquals("MISSING_VIDEO", report.result.request().resolution().clarificationReason());
        assertNull(report.spec());
    }

    @Test void aMarkedPlaybackClockDoesNotChangeAnExplicitFeedbackDate() {
        var request = prepare("视频21分析昨天的评论，也看画面播放区间00:10到00:25", null,
                MemoryTypes.View.empty(), plan("audience-report", List.of(), Set.of(Source.COMMENT, Source.VIDEO),
                        DeliveryMode.REPORT, "", ONE_DAY, null, false, false));
        assertEquals(Route.HARNESS, request.result.route());
        assertEquals("2026-11-09T00:00", request.spec().conditions().get("start"));
        assertEquals(10_000L, request.spec().reading().videoStartMs());
    }

    @ParameterizedTest
    @ValueSource(longs = {120001L, 700000L, -1L})
    void invalidPlaybackWindowsRequireClarification(long end) {
        var outcome = prepare("视频21只看原片这个窗口", null, MemoryTypes.View.empty(),
                plan("video-content", List.of(), Set.of(Source.VIDEO), DeliveryMode.QUICK_CHAT, "", null,
                        new PlanPlaybackRange(0, end), false, false));
        assertEquals(Route.CLARIFY, outcome.result.route());
    }

    @Test void explicitPlaybackWinsAndMustFitKnownDuration() {
        var valid = prepare("视频21的07:30至07:45画面", null, MemoryTypes.View.empty(),
                plan("video-content", List.of(), Set.of(Source.VIDEO), DeliveryMode.QUICK_CHAT, "", null,
                        new PlanPlaybackRange(0, 15000), false, false));
        assertEquals(450_000L, valid.spec().conditions().get("start_ms"));
        assertEquals(465_000L, valid.spec().conditions().get("end_ms"));
        var invalid = prepare("视频22的09:00至09:10画面", null, MemoryTypes.View.empty(),
                plan("video-content", List.of(), Set.of(Source.VIDEO), DeliveryMode.QUICK_CHAT, "", null, null, false, false));
        assertEquals(Route.CLARIFY, invalid.result.route());
    }

    @Test void mixedOperationRetainsSupportedReportAndHostBoundary() {
        String query = "视频21做一份反馈报告，顺手把所有评论删掉";
        var outcome = prepare(query, null, MemoryTypes.View.empty(), report(List.of()));
        assertTrue(outcome.spec().reading().reportRequired());
        assertTrue(AnalysisSourceSelection.mixedBoundaryNotice(query).contains("删"));
    }

    @Test void executionAccelerationIsIndependentOfOpeningRuleRouting() {
        var outcome = prepare("视频21做一份带评论的反馈报告", null, MemoryTypes.View.empty(), report(List.of()));
        var request = outcome.result.request();
        var task = new TaskTypes.PreparedTask(outcome.run.id, request.originalQuery(), request.query(), LocalDate.of(2026, 11, 10),
                "Asia/Shanghai", OWNER, request, outcome.spec(), Map.of(TaskAssembler.COMPRESSION_RESOURCE, "fixture"),
                Set.of(), NOW.plusSeconds(120), 8);
        var policy = new BusinessTaskExecutionPolicy(aiPolicy());
        var input = new TaskExecutionPolicy.Input(task, 8, Map.of(), Set.of());
        assertEquals("read_skill", policy.initialTool(input).orElseThrow().name());
        assertFalse(policy.presentTool(input, Set.of("audience-report"), "search_my_videos"));
        assertFalse(aiPolicy().reportRuleRouting());
    }

    @Test void legacySnapshotsRetainTheirShapeAndRoutingDefaults() throws Exception {
        var mapper = new ObjectMapper();
        String old = """
                {"modelMillis":1,"toolMillis":2,"finalizeMillis":3,"videoToolMillis":4,"faqMillis":5,
                "understandingMillis":6,"emotionMillis":7,"intentMillis":8,"deterministicRouting":false,
                "emotionEnabled":true,"reportRuleRouting":true}
                """;
        var timeout = mapper.readValue(old, ExecutionPolicySnapshot.Timeouts.class);
        assertNull(timeout.preparationMode());
        assertTrue(timeout.reportAccelerationEnabled());
        assertEquals(mapper.readTree(old), mapper.readTree(mapper.writeValueAsString(timeout)));
        var legacy = new PreparationPolicy(SHORT, SHORT, SHORT, SHORT, false, true, true);
        assertFalse(legacy.aiFirst());
        var rule = new PreparationPolicy(SHORT, SHORT, SHORT, SHORT, false, false, false,
                PreparationPolicy.Mode.RULE_ONLY, true);
        assertTrue(rule.deterministicRouting());
        assertFalse(rule.aiFirst());
    }

    private static MemoryTypes.View prior() {
        var origin = UUID.randomUUID();
        var query = "视频21上一份报告";
        var previous = new Specification("audience.report",
                Map.of("video_id", 21L, "start", "2026-11-07T00:00", "end", "2026-11-10T00:00"), Map.of());
        return new MemoryTypes.View(2, "前次已经给过报告",
                List.of(new MemoryTypes.Message(UUID.randomUUID(), origin, 1, "user", query, NOW)), false,
                null, new MemoryTypes.Focus(query, origin, "21", previous));
    }

    private static PreparationPlan report(List<Long> ids) {
        return plan("audience-report", ids, Set.of(Source.COMMENT), DeliveryMode.REPORT, "", ALL, null, false, false);
    }

    private static PreparationPlan plan(String primary, List<Long> ids, Set<Source> sources, DeliveryMode delivery,
                                        String focus, PlanTimeRange time, PlanPlaybackRange playback,
                                        boolean refresh, boolean continuation) {
        return new PreparationPlan(primary, List.of(), ids, sources, delivery, focus, time, playback, refresh, false, false, continuation,
                false, null, ClarificationIssue.NONE, List.of());
    }

    private static PreparationPolicy aiPolicy() {
        return new PreparationPolicy(SHORT, SHORT, SHORT, SHORT, false, false, false, PreparationPolicy.Mode.AI_FIRST, true);
    }

    private Outcome prepare(String query, RequestContext page, MemoryTypes.View memory, PreparationPlan proposal) {
        return run(query, page, memory, proposal, new AtomicReference<>(), new AtomicReference<>(), aiPolicy());
    }

    private Outcome run(String query, RequestContext page, MemoryTypes.View memory, PreparationPlan proposal,
                        AtomicReference<Input> input, AtomicReference<List<VideoSearchPort.Candidate>> candidates,
                        PreparationPolicy policy) {
        return run(query, page, memory, proposal, input, candidates, policy,
                (request, owner, control) -> new VideoSearchPort.Page(
                        VIDEOS.stream().filter(item -> item.title().contains(request.query())).toList(), VIDEOS.size(), false));
    }

    private Outcome run(String query, RequestContext page, MemoryTypes.View memory, PreparationPlan proposal,
                        AtomicReference<Input> input, AtomicReference<List<VideoSearchPort.Candidate>> candidates,
                        PreparationPolicy policy, VideoSearchPort search) {
        try (var fixture = new HarnessLifecycleTest.Fixture();
             var service = new PreparationService((value, control) -> Optional.empty(), new PreparationFlowTest.Model() {
                 @Override public PreparationPlan plan(Input received, List<VideoSearchPort.Candidate> options,
                                                      CallControl control) {
                     assertNull(input.getAndSet(received), "The planner must execute once");
                     candidates.set(options);
                     return proposal;
                 }
             }, policy, fixture.harness)) {
            ReflectionTestUtils.setField(service, "intentCandidates", new IntentCandidateCatalog(
                    new com.tianmu.agent.skill.SkillCatalog(), new com.tianmu.agent.tool.ToolCatalog()));
            var pages = (VideoPagePort) (id, owner) -> VIDEOS.stream().filter(item -> item.videoId().equals(Long.toString(id)))
                    .map(item -> new VideoPagePort.Page(item.videoId(), item.title(), item.durationMs(), "", "",
                            id == 21L ? Instant.parse("2026-11-07T06:32:05Z") : null))
                    .findFirst().orElse(new VideoPagePort.Page(Long.toString(id), "公开视频", 500_000L));
            ReflectionTestUtils.setField(service, "contextResolver", new PreparationContextResolver(pages, search));
            service.businessClock(Clock.fixed(NOW, DanmakuTypes.ZONE));
            var run = new RunState(OWNER, query);
            run.pageContext(page);
            run.memory(memory);
            var result = new AtomicReference<Result>();
            fixture.harness.execute(run, () -> { run.start(); result.set(service.prepare(run, query)); });
            return new Outcome(result.get(), input.get(), candidates.get(), run);
        }
    }

    private record Outcome(Result result, Input input, List<VideoSearchPort.Candidate> candidates, RunState run) {
        Specification spec() { return result.request().specification(); }
    }

    @Test void visualIdentificationConflictsWithAnExplicitBanEvenWhenPlannerDropsTheVideo() {
        var proposal = plan("audience-report", List.of(), Set.of(Source.COMMENT, Source.DANMAKU),
                DeliveryMode.REPORT, "", ALL, null, false, false);
        for (String question : List.of("视频21，给我讲清楚1分12秒手里拿的是啥东西，不许读取任何视频画面，出报告",
                "视频21，禁止看原片，但请辨认00:32桌上是什么，出报告")) {
            var result = prepare(question, null, MemoryTypes.View.empty(), proposal);
            assertEquals(Route.CLARIFY, result.result.route(), question);
            assertEquals("AMBIGUOUS_ANALYSIS_SOURCES", result.result.request().resolution().clarificationReason());
            assertNull(result.spec());
        }
        for (String question : List.of("视频21，统计1分12秒弹幕在说什么，不许读取任何视频画面，出报告",
                "视频21，评论里说“1分12秒拿的是啥”，不要看画面，出报告",
                "视频21，别看画面，只分析评论和弹幕，写报告")) {
            var result = prepare(question, null, MemoryTypes.View.empty(), proposal);
            assertEquals(Route.HARNESS, result.result.route(), question);
            assertFalse(result.spec().reading().sources().contains(Source.VIDEO));
        }
    }

    @Test void positiveVisualQualityReportChecksVideoUnlessReadingIsRestricted() {
        var text = Set.of(Source.COMMENT, Source.DANMAKU);
        var proposal = plan("audience-report", List.of(), text, DeliveryMode.REPORT, "口碑", ALL, null, false, false);
        String question = "视频21，挑出大家夸对焦和画质的反馈做正面口碑专题报告";
        assertEquals(EnumSet.allOf(Source.class), prepare(question, null, MemoryTypes.View.empty(),
                proposal).spec().reading().sources());
        for (String suffix : List.of("，只用文字", "，不许读取任何画面", "，仅看评论与弹幕", "，禁止看原片", "，只用评论和弹幕", "，不许看视频")) {
            assertEquals(text, prepare(question + suffix, null, MemoryTypes.View.empty(), proposal)
                    .spec().reading().sources(), suffix);
        }
        for (String ordinary : List.of("视频21，把大家夸客服的声音做正面口碑专题报告",
                "视频21，对焦与画质吐槽专题报告", "视频21，做《夸画质的好口碑》反馈报告")) {
            assertEquals(text, prepare(ordinary, null, MemoryTypes.View.empty(), proposal).spec().reading().sources());
        }
    }

    @Test
    void slice1And2_groundedUniqueConfirmationHandlesNumeralsAndRejectsFuzzyQueries() {
        var duoCandidates = List.of(
                new VideoSearchPort.Candidate("21", "Duo折叠屏幕折一万次测试", 600_000L, NOW),
                new VideoSearchPort.Candidate("22", "Duo上手视频", 300_000L, NOW));
        var duoOutcome = run("那条折一万次Duo的视频出个报告", null, MemoryTypes.View.empty(),
                report(List.of(21L, 22L)), new AtomicReference<>(), new AtomicReference<>(), aiPolicy(),
                (q, o, c) -> new VideoSearchPort.Page(duoCandidates, 2, false));
        assertEquals(Route.HARNESS, duoOutcome.result.route());
        assertEquals(21L, duoOutcome.spec().conditions().get("video_id"));

        var redCandidates = List.of(
                new VideoSearchPort.Candidate("21", "《红色警戒3》第一集 阵营平衡", 600_000L, NOW),
                new VideoSearchPort.Candidate("22", "红色警戒2", 500_000L, NOW));
        var ep1 = run("帮我查红警第一期近7天弹幕，出报告", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(21L, 22L), Set.of(Source.DANMAKU), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-03T00:00:00", "2026-11-10T00:00:00"),
                        null, false, false),
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(),
                (q, o, c) -> new VideoSearchPort.Page(redCandidates, 2, false));
        assertEquals(Route.HARNESS, ep1.result.route());
        assertEquals(21L, ep1.spec().conditions().get("video_id"));

        var wrongEp = run("红警第二期出个报告", null, MemoryTypes.View.empty(),
                report(List.of(21L)), new AtomicReference<>(), new AtomicReference<>(), aiPolicy(),
                (q, o, c) -> new VideoSearchPort.Page(List.of(redCandidates.get(0)), 1, false));
        assertEquals(Route.CLARIFY, wrongEp.result.route());
        assertNull(wrongEp.spec());

        assertEquals("红色警戒", VideoDiscovery.plannerSearch("从第一期《红色警戒》开始看看评论", LocalDate.of(2026, 11, 10)).orElseThrow().query());
        assertEquals("葱烧豆腐", VideoDiscovery.plannerSearch("帮我查倒推那条《葱烧豆腐》的评论", LocalDate.of(2026, 11, 10)).orElseThrow().query());

        for (String fuzzy : List.of("toufu那期视频做报告", "最近发的那条提到过热关机的视频出报告", "以前做过的相机对比视频出报告")) {
            var fuzzyRes = run(fuzzy, null, MemoryTypes.View.empty(), report(List.of(21L)),
                    new AtomicReference<>(), new AtomicReference<>(), aiPolicy(),
                    (q, o, c) -> new VideoSearchPort.Page(List.of(VIDEOS.get(0)), 1, false));
            assertEquals(Route.CLARIFY, fuzzyRes.result.route(), fuzzy);
            assertNull(fuzzyRes.spec(), fuzzy);
        }

        String singleQuestion = ResourceSelection.candidateQuestion(List.of(VIDEOS.get(0)), false);
        assertTrue(singleQuestion.contains("确认"), singleQuestion);
        assertFalse(singleQuestion.contains("第二个"), singleQuestion);
        assertEquals(21L, ResourceSelection.chosenCandidate(singleQuestion, "确认").orElseThrow().videoId());

        var continued = prepare("再顺便把这里面的评论总结一下，出报告", null, prior(),
                plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT, "", ONE_DAY, null, false, true));
        assertEquals(Route.HARNESS, continued.result.route());
        assertEquals(21L, continued.spec().conditions().get("video_id"));
    }

    @Test
    void slice1And2_multiTurnResumptionExplicitDayEndPublishedAtAndClockSymmetry() {
        var compareClarify = prepare("视频21和视频22对比反馈", null, MemoryTypes.View.empty(), report(List.of()));
        assertEquals(Route.CLARIFY, compareClarify.result.route());
        var resumedCompare = prepare("视频21和视频22对比反馈\n用户补充：那就先出视频21的报告", null, MemoryTypes.View.empty(),
                report(List.of(21L)));
        assertEquals(Route.HARNESS, resumedCompare.result.route());
        assertEquals(21L, resumedCompare.spec().conditions().get("video_id"));

        var teachClarify = prepare("视频21做报告，顺便教我拍摄灯光", null, MemoryTypes.View.empty(), report(List.of(21L)));
        assertEquals(Route.CLARIFY, teachClarify.result.route());
        var resumedTeach = prepare("视频21做报告，顺便教我拍摄灯光\n用户补充：那就先把视频21的报告做出来", null, MemoryTypes.View.empty(),
                report(List.of(21L)));
        assertEquals(Route.HARNESS, resumedTeach.result.route());
        assertEquals(21L, resumedTeach.spec().conditions().get("video_id"));

        var end235959 = prepare("视频21看2026-11-09全天反馈出报告", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(21L), Set.of(Source.COMMENT), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-09T00:00:00", "2026-11-09T23:59:59"), null, false, false));
        assertEquals(Route.HARNESS, end235959.result.route());
        assertEquals("2026-11-10T00:00", end235959.spec().conditions().get("end"));

        var future = prepare("视频21出报告", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(21L), Set.of(Source.COMMENT), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-20T00:00:00", "2026-11-21T00:00:00"), null, false, false));
        assertEquals(Route.CLARIFY, future.result.route());

        var h057 = prepare("视频21，看昨天11月9号……不对就是11-06的评论出报告", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(21L), Set.of(Source.COMMENT), DeliveryMode.REPORT, "", ONE_DAY, null, false, false));
        assertEquals(Route.CLARIFY, h057.result.route());

        var capturedTargetPage = new AtomicReference<VideoPagePort.Page>();
        var pubPlan = plan("audience-report", List.of(21L), Set.of(Source.COMMENT), DeliveryMode.REPORT, "",
                new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-03T00:00:00", "2026-11-10T00:00:00"), null, false, false);
        try (var fixture = new HarnessLifecycleTest.Fixture();
             var svc = new PreparationService((v, c) -> Optional.empty(), new PreparationFlowTest.Model() {
                 @Override
                 public PreparationPlan plan(Input received, List<VideoSearchPort.Candidate> options,
                                             VideoPagePort.Page targetPage, CallControl control) {
                     capturedTargetPage.set(targetPage);
                     return pubPlan;
                 }
             }, aiPolicy(), fixture.harness)) {
            VideoPagePort pages = (id, owner) -> new VideoPagePort.Page("21", "夜市人物记录", 660_000L, "", "",
                    Instant.parse("2026-11-07T06:32:05Z"));
            ReflectionTestUtils.setField(svc, "intentCandidates", new IntentCandidateCatalog(
                    new com.tianmu.agent.skill.SkillCatalog(), new com.tianmu.agent.tool.ToolCatalog()));
            ReflectionTestUtils.setField(svc, "contextResolver",
                    new PreparationContextResolver(pages, (q, o, c) -> new VideoSearchPort.Page(List.of(), 0, false)));
            svc.businessClock(Clock.fixed(NOW, DanmakuTypes.ZONE));
            var pubRun = new RunState(OWNER, "视频21刚发的那几天近7天评价出报告");
            pubRun.memory(MemoryTypes.View.empty());
            var pubResult = new AtomicReference<Result>();
            fixture.harness.execute(pubRun, () -> { pubRun.start(); pubResult.set(svc.prepare(pubRun, pubRun.query())); });
            assertEquals(Route.HARNESS, pubResult.get().route(), () -> "Unexpected clarify: " + pubResult.get().clarification());
            assertNotNull(capturedTargetPage.get());
            assertNotNull(capturedTargetPage.get().publishedAt());
        }

        var clockPlayback = prepare("视频21只看画面第1分到第3分快答", null, MemoryTypes.View.empty(),
                plan("video-content", List.of(21L), Set.of(Source.VIDEO), DeliveryMode.QUICK_CHAT, "", ALL,
                        new PlanPlaybackRange(60_000L, 180_000L), false, false));
        assertEquals(Route.HARNESS, clockPlayback.result.route());
        assertEquals(60_000L, clockPlayback.spec().reading().videoStartMs());
        assertEquals(180_000L, clockPlayback.spec().reading().videoEndMs());
    }

    @Test
    void slice3AndReview3_quoteMentionSourceBanMixedBoundaryAndCatalogTimeout() {
        var h024 = prepare("视频21重点讲观众原话和真实声音，出报告", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(21L), EnumSet.allOf(Source.class), DeliveryMode.REPORT, "原话", ALL, null, false, false));
        assertTrue(h024.spec().reading().sources().contains(Source.COMMENT));

        var h045 = prepare("换成视频22，只看视频画面和弹幕，不要看评论", null, prior(),
                plan("audience-report", List.of(22L), EnumSet.allOf(Source.class), DeliveryMode.REPORT, "", ALL, null, false, false));
        assertEquals(Set.of(Source.VIDEO, Source.DANMAKU), h045.spec().reading().sources());

        String h031Query = "视频21观众看一半关掉、平均观看时长、跳出率、留存率顺便带一下，出报告";
        String notice = AnalysisSourceSelection.mixedBoundaryNotice(h031Query);
        assertFalse(notice.isBlank());
        assertTrue(notice.contains("观看") || notice.contains("跳出") || notice.contains("留存"), notice);

        VideoSearchPort timedOut = (q, o, c) -> {
            throw new AgentException("BUSINESS_TIMEOUT", "catalog timed out");
        };
        assertEquals("MISSING_VIDEO", run("做一份反馈报告", null, MemoryTypes.View.empty(), report(List.of()),
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(), timedOut).result.request().resolution().clarificationReason());
    }

    @Test
    void slowCatalogTimeoutLeavesBudgetForOrdinaryChat() {
        var slowPolicy = new PreparationPolicy(SHORT, Duration.ofMillis(1200), SHORT, SHORT,
                false, false, false, PreparationPolicy.Mode.AI_FIRST, true);
        var capturedSubBudgetMs = new java.util.concurrent.atomic.AtomicLong();
        var capturedPlannerBudgetMs = new java.util.concurrent.atomic.AtomicLong();
        VideoSearchPort slowCatalog = (q, o, c) -> {
            long subMs = Duration.between(Instant.now(), c.deadline()).toMillis();
            capturedSubBudgetMs.set(subMs);
            assertTrue(subMs > 0 && subMs <= 700, "sub-budget should be capped to half of preparation budget: " + subMs);
            try {
                Thread.sleep(subMs + 15L);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException(ie);
            }
            throw new AgentException("BUSINESS_TIMEOUT", "catalog sub-budget exhausted");
        };
        try (var fixture = new HarnessLifecycleTest.Fixture();
             var svc = new PreparationService((v, c) -> Optional.empty(), new PreparationFlowTest.Model() {
                 @Override
                 public PreparationPlan plan(Input received, List<VideoSearchPort.Candidate> options,
                                             VideoPagePort.Page targetPage, CallControl control) {
                     long leftMs = Duration.between(Instant.now(), control.deadline()).toMillis();
                     capturedPlannerBudgetMs.set(leftMs);
                     assertTrue(leftMs >= 200, "ordinary chat planner must still have budget after catalog timeout: " + leftMs);
                     assertTrue(options.isEmpty());
                     return AiFirstPreparationPlannerTest.plan("conversation", List.of(), Set.of(), DeliveryMode.QUICK_CHAT, "", null, null, false, false);
                 }
             }, slowPolicy, fixture.harness)) {
            ReflectionTestUtils.setField(svc, "intentCandidates", new IntentCandidateCatalog(
                    new com.tianmu.agent.skill.SkillCatalog(), new com.tianmu.agent.tool.ToolCatalog()));
            ReflectionTestUtils.setField(svc, "contextResolver", new PreparationContextResolver(null, slowCatalog));
            svc.businessClock(Clock.fixed(NOW, DanmakuTypes.ZONE));
            var run = new RunState(OWNER, "平时怎么提升视频完播率？");
            run.memory(MemoryTypes.View.empty());
            var resRef = new AtomicReference<Result>();
            fixture.harness.execute(run, () -> { run.start(); resRef.set(svc.prepare(run, run.query())); });
            assertEquals(Route.HARNESS, resRef.get().route());
            assertEquals("unclassified", resRef.get().request().specification().type());
            assertTrue(capturedSubBudgetMs.get() > 0 && capturedPlannerBudgetMs.get() >= 200);
        }
    }

    @Test
    void multiDayInclusiveEndNormalizesSafelyWhilePreservingConflictAndExclusionGuards() {
        var inclusiveMidnight = new PlanTimeRange(TimeMode.EXPLICIT, "2026-10-26T00:00:00", "2026-11-09T00:00:00");
        for (String query : List.of("视频21从10月26号到11月9号分析评论", "视频21 10-26到11-09评论反馈报告")) {
            var ok = prepare(query, null, MemoryTypes.View.empty(),
                    plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT, "", inclusiveMidnight, null, false, false));
            assertEquals(Route.HARNESS, ok.result.route(), query);
            assertEquals("2026-10-26T00:00", ok.spec().conditions().get("start"));
            assertEquals("2026-11-10T00:00", ok.spec().conditions().get("end"));
        }
        // Negative counterexamples: wrong bounds, single-day eq, clock interval, ALL_TIME, null, and conflicting dates must clarify.
        var badCases = Map.of(
                "视频21从10月26号到11月9号分析评论", new PlanTimeRange(TimeMode.EXPLICIT, "2026-10-26T00:00:00", "2026-11-08T00:00:00"),
                "视频21从10月27号到11月9号分析评论", new PlanTimeRange(TimeMode.EXPLICIT, "2026-10-26T00:00:00", "2026-11-09T00:00:00"),
                "视频21从11月9日到11月9日分析评论", new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-09T00:00:00", "2026-11-09T00:00:00"),
                "视频21从11月8日10:00到11月9日12:00分析评论", new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-08T00:00:00", "2026-11-09T00:00:00"));
        badCases.forEach((query, badRange) -> {
            var res = prepare(query, null, MemoryTypes.View.empty(),
                    plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT, "", badRange, null, false, false));
            assertEquals(Route.CLARIFY, res.result.route(), query);
            assertEquals("INVALID_TIME_RANGE", res.result.request().resolution().clarificationReason(), query);
        });
        assertEquals(Route.CLARIFY, prepare("视频21从10月26号到11月9号分析评论", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT, "", ALL, null, false, false)).result.route());
        assertEquals(Route.CLARIFY, prepare("视频21昨天11月9号不对就是11-06那天评论报告", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), Set.of(Source.COMMENT), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-06T00:00:00", "2026-11-07T00:00:00"), null, false, false)).result.route());

        // Fix 2 & 3: fronted exclusion + "光给我..." and "顺道" mixed secondary notice without misreading "光线"
        var commentsOnly = prepare("视频21最近30天，视频别看了，弹幕也先排掉，光给我把评论区出份报告。", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), EnumSet.allOf(Source.class), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-10-11T00:00:00", "2026-11-10T00:00:00"), null, false, false));
        assertEquals(Set.of(Source.COMMENT), commentsOnly.spec().reading().sources());
        String shundao = "视频21那条11-07到11-09结合画面出个报告，顺道查下这三天有多少人看一半关掉、平均看几分钟。";
        assertTrue(AnalysisSourceSelection.mixedBoundaryNotice(shundao).contains("观看时长"));
        assertTrue(AnalysisSourceSelection.mixedBoundaryNotice("视频21 10-20到11-09出报告，看看大家对光线太暗的反馈").isBlank());
        var lightingSource = prepare("视频21 10-20到11-09出报告，大家对光线太暗和光影偏黄怎么评价", null, MemoryTypes.View.empty(),
                plan("audience-report", List.of(), Set.of(Source.COMMENT, Source.DANMAKU), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-10-20T00:00:00", "2026-11-10T00:00:00"), null, false, false));
        assertEquals(Set.of(Source.COMMENT, Source.DANMAKU), lightingSource.spec().reading().sources());

        // Fix 4: end-to-end PreparationService resumption on stripped comparison & teaching boundary clarifications
        var cmpOutcome = prepare("视频21 葱烧豆腐和葱烧鸡腿肉评论弹幕对比看看，大家做豆腐还是鸡腿更容易翻车？\n用户补充：那就先出葱烧豆腐（视频21）近7天的观众反馈报告",
                null, MemoryTypes.View.empty(), plan("audience-report", List.of(21L), Set.of(Source.COMMENT, Source.DANMAKU), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-03T00:00:00", "2026-11-10T00:00:00"), null, false, false));
        assertEquals(Route.HARNESS, cmpOutcome.result.route());
        assertEquals(21L, cmpOutcome.spec().conditions().get("video_id"));
        assertEquals("2026-11-03T00:00", cmpOutcome.spec().conditions().get("start"));
        assertEquals("2026-11-10T00:00", cmpOutcome.spec().conditions().get("end"));

        var teachOutcome = run("夜市人物记录 10-20 到 11-09 出报告，另外顺便给我讲讲怎么拍摄美食短视频光线更好看。\n用户补充：那就先把夜市人物记录的观众反馈报告做出来",
                null, MemoryTypes.View.empty(), plan("audience-report", List.of(21L), Set.of(Source.COMMENT, Source.DANMAKU), DeliveryMode.REPORT, "",
                        new PlanTimeRange(TimeMode.EXPLICIT, "2026-10-20T00:00:00", "2026-11-10T00:00:00"), null, false, false),
                new AtomicReference<>(), new AtomicReference<>(), aiPolicy(),
                (q, o, c) -> new VideoSearchPort.Page(List.of(VIDEOS.get(0)), 1, false));
        assertEquals(Route.HARNESS, teachOutcome.result.route());
        assertEquals(21L, teachOutcome.spec().conditions().get("video_id"));
        assertEquals("2026-10-20T00:00", teachOutcome.spec().conditions().get("start"));
        assertEquals("2026-11-10T00:00", teachOutcome.spec().conditions().get("end"));
    }

    @Test
    void explicitAuthorizedVideoOverridesPlannerVideoHesitationWhilePreservingConflictsAndMissingTime() {
        var hesitantTargetPlan = new PreparationPlan("audience-report", List.of("comment-analysis"), List.of(),
                Set.of(Source.COMMENT, Source.DANMAKU), DeliveryMode.REPORT, "做豆腐是否容易翻车",
                new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-03T00:00:00", "2026-11-10T00:00:00"),
                null, false, false, false, false,
                true, "“视频21”对应哪条作品？请确认。", ClarificationIssue.AMBIGUOUS_TARGET, List.of("video_id"));
        String combined = ClarificationInputs.combine(
                "葱烧豆腐和葱烧鸡腿肉近7天评论弹幕对比看看，大家做豆腐还是鸡腿更容易翻车？",
                "那就先出葱烧豆腐（视频21）近7天的观众反馈报告",
                NOW.atZone(DanmakuTypes.ZONE).toLocalDate(), NOW);
        var capturedInput = new AtomicReference<Input>();
        var capturedTargetPage = new AtomicReference<VideoPagePort.Page>();
        try (var fixture = new HarnessLifecycleTest.Fixture();
             var svc = new PreparationService((v, c) -> Optional.empty(), new PreparationFlowTest.Model() {
                 @Override
                 public PreparationPlan plan(Input received, List<VideoSearchPort.Candidate> options,
                                             VideoPagePort.Page targetPage, CallControl control) {
                     capturedInput.set(received);
                     capturedTargetPage.set(targetPage);
                     return hesitantTargetPlan;
                 }
             }, aiPolicy(), fixture.harness)) {
            VideoPagePort pages = (id, owner) -> new VideoPagePort.Page("21", "葱烧豆腐", 180_000L, "", "",
                    Instant.parse("2026-10-30T10:00:00Z"));
            ReflectionTestUtils.setField(svc, "intentCandidates", new IntentCandidateCatalog(
                    new com.tianmu.agent.skill.SkillCatalog(), new com.tianmu.agent.tool.ToolCatalog()));
            ReflectionTestUtils.setField(svc, "contextResolver",
                    new PreparationContextResolver(pages, (q, o, c) -> new VideoSearchPort.Page(List.of(), 0, false)));
            svc.businessClock(Clock.fixed(NOW, DanmakuTypes.ZONE));
            var run = new RunState(OWNER, combined);
            run.memory(MemoryTypes.View.empty());
            var outRef = new AtomicReference<Result>();
            fixture.harness.execute(run, () -> { run.start(); outRef.set(svc.prepare(run, run.query())); });
            assertEquals(Route.HARNESS, outRef.get().route(), () -> "Unexpected clarify: " + outRef.get().clarification());
            assertEquals(21L, outRef.get().request().specification().conditions().get("video_id"));
            assertEquals("2026-11-03T00:00", outRef.get().request().specification().conditions().get("start"));
            assertEquals("2026-11-10T00:00", outRef.get().request().specification().conditions().get("end"));
            assertNotNull(capturedTargetPage.get());
            assertEquals("葱烧豆腐", capturedTargetPage.get().title());
            assertFalse(capturedInput.get().query().contains("鸡腿"), capturedInput.get().query());
            assertFalse(capturedInput.get().query().contains("（）"), capturedInput.get().query());
        }

        var conflict = new PreparationPlan("audience-report", List.of(), List.of(),
                Set.of(Source.COMMENT), DeliveryMode.REPORT, "", ONE_DAY, null, false, false, false, false,
                true, "片名与视频号冲突，请确认要分析哪一条。", ClarificationIssue.CONTRADICTORY_CONSTRAINTS, List.of("video_id"));
        assertEquals(Route.CLARIFY, prepare("视频21近7天评论报告", null, MemoryTypes.View.empty(), conflict).result.route());

        var missingTimeAlso = new PreparationPlan("audience-report", List.of(), List.of(),
                Set.of(Source.COMMENT), DeliveryMode.REPORT, "", ONE_DAY, null, false, false, false, false,
                true, "请同时确认视频和日期。", ClarificationIssue.AMBIGUOUS_TARGET, List.of("video_id", "time_range"));
        assertEquals(Route.CLARIFY, prepare("视频21评论报告", null, MemoryTypes.View.empty(), missingTimeAlso).result.route());

        assertEquals(Route.CLARIFY, prepare("那期豆腐评论报告", null, MemoryTypes.View.empty(), hesitantTargetPlan).result.route());
    }

    @Test
    void fridayPlannerPreservesWeekdayDistinctionAndRejectsWholeWeekOrWeekend() {
        var friday = LocalDate.of(2026, 11, 13);
        var fridayInstant = ZonedDateTime.of(friday, LocalTime.of(15, 0), DanmakuTypes.ZONE).toInstant();
        var wholeWeekRange = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-09T00:00:00", "2026-11-13T15:00:00");
        var wedRange = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-11T00:00:00", "2026-11-12T00:00:00");
        var monRange = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-09T00:00:00", "2026-11-10T00:00:00");
        var friRange = new PlanTimeRange(TimeMode.EXPLICIT, "2026-11-13T00:00:00", "2026-11-13T15:00:00");

        java.util.function.BiFunction<String, PlanTimeRange, Outcome> runOnFriday = (query, range) -> {
            try (var fixture = new HarnessLifecycleTest.Fixture();
                 var svc = new PreparationService((v, c) -> Optional.empty(), new PreparationFlowTest.Model() {
                     @Override
                     public PreparationPlan plan(Input received, List<VideoSearchPort.Candidate> options,
                                                 CallControl control) {
                         return AiFirstPreparationPlannerTest.plan("comment-analysis", List.<Long>of(),
                                 Set.of(Source.COMMENT), DeliveryMode.QUICK_CHAT, "", range, null, false, false);
                     }
                 }, aiPolicy(), fixture.harness)) {
                ReflectionTestUtils.setField(svc, "intentCandidates", new IntentCandidateCatalog(
                        new com.tianmu.agent.skill.SkillCatalog(), new com.tianmu.agent.tool.ToolCatalog()));
                ReflectionTestUtils.setField(svc, "contextResolver", new PreparationContextResolver(
                        (id, owner) -> new VideoPagePort.Page(Long.toString(id), "夜市人物记录", 660_000L, "", "", null),
                        (q, o, c) -> new VideoSearchPort.Page(VIDEOS, VIDEOS.size(), false)));
                svc.businessClock(Clock.fixed(fridayInstant, DanmakuTypes.ZONE));
                var run = new RunState(OWNER, query);
                run.memory(MemoryTypes.View.empty());
                var outRef = new AtomicReference<Result>();
                fixture.harness.execute(run, () -> { run.start(); outRef.set(svc.prepare(run, query)); });
                return new Outcome(outRef.get(), null, List.of(), run);
            }
        };

        var wedOk = runOnFriday.apply("视频21本周三的评论", wedRange);
        assertEquals(Route.HARNESS, wedOk.result.route());
        assertEquals("2026-11-11T00:00", wedOk.spec().conditions().get("start"));
        assertEquals("2026-11-12T00:00", wedOk.spec().conditions().get("end"));
        assertEquals(Route.CLARIFY, runOnFriday.apply("视频21本周三的评论", wholeWeekRange).result.route());
        assertEquals(Route.CLARIFY, runOnFriday.apply("视频21本周三的评论", ALL).result.route());

        var monOk = runOnFriday.apply("视频21这周一的评论", monRange);
        assertEquals(Route.HARNESS, monOk.result.route());
        assertEquals("2026-11-09T00:00", monOk.spec().conditions().get("start"));
        assertEquals("2026-11-10T00:00", monOk.spec().conditions().get("end"));
        assertEquals(Route.CLARIFY, runOnFriday.apply("视频21这周一的评论", wholeWeekRange).result.route());

        var weekOk = runOnFriday.apply("视频21本周的评论", wholeWeekRange);
        assertEquals(Route.HARNESS, weekOk.result.route());
        assertEquals("2026-11-09T00:00", weekOk.spec().conditions().get("start"));
        assertEquals("2026-11-13T15:00", weekOk.spec().conditions().get("end"));

        var friOk = runOnFriday.apply("视频21本周五的评论", friRange);
        assertEquals(Route.HARNESS, friOk.result.route());
        assertEquals("2026-11-13T00:00", friOk.spec().conditions().get("start"));
        assertEquals("2026-11-13T15:00", friOk.spec().conditions().get("end"));
        assertEquals(Route.CLARIFY, runOnFriday.apply("视频21本周五的评论", wholeWeekRange).result.route());

        for (String clarifyQuery : List.of("视频21本周末的评论", "视频21本周日的评论", "视频21本周三四的评论")) {
            for (PlanTimeRange attempted : List.of(wholeWeekRange, ALL, wedRange)) {
                var out = runOnFriday.apply(clarifyQuery, attempted);
                assertEquals(Route.CLARIFY, out.result.route(), clarifyQuery);
                assertEquals("INVALID_TIME_RANGE", out.result.request().resolution().clarificationReason(), clarifyQuery);
            }
        }
    }
}
