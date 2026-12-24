package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.preparation.TaskMeaning;
import com.tianmu.agent.runtime.ExecutionState;
import org.junit.jupiter.api.Test;
import java.time.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class FeedbackReadCoverageTest {
    final TaskTypes.Specification spec=TaskMeaning.defaults().resolve("分析视频1001的评论，不需要报告，也不读取视频内容",LocalDate.now());
    final Evidence evidence=new Evidence("ev_feedback",UUID.randomUUID(),new AccessScope("demo","alice",Set.of(1001L)),null,null,null,null,null,
            new FeedbackAnalysis.Binding(UUID.randomUUID(),FeedbackTaskPolicy.request(spec),new FeedbackAnalysis.Counts(2,0,0,0,2),Instant.now(),"snapshot","model","policy"));
    ToolExchange page(String evidenceId,String section,int offset,int size,boolean complete){
        return new ToolExchange(new ToolCall("read_result",Map.of("result_id",evidenceId,"section",section,"offset",offset)),
                new ToolResult("read_result",Map.of("topics",Collections.nCopies(size,Map.of("title","topic")),"next_offset",offset+size,"complete",complete),evidenceId));
    }
    void accepted(List<ToolExchange> exchanges){assertDoesNotThrow(()->AnalysisExecutionPolicy.requireTopicsRead(spec,List.of(evidence),exchanges));}
    void rejected(List<ToolExchange> exchanges){assertEquals("INVALID_EVIDENCE",assertThrows(AgentException.class,
            ()->AnalysisExecutionPolicy.requireTopicsRead(spec,List.of(evidence),exchanges)).code());}
    @Test void rankedCommentsNeedTheActualFirstOriginalForThisEvidence() {
        var b=evidence.feedback();
        var r=b.request();
        var ranked=new FeedbackAnalysis.Request(r.query(),r.sources(),r.grounding(),null,null,"feedback-ranked-comments-v1");
        var bound=new Evidence(evidence.id(),evidence.runId(),evidence.owner(),null,null,null,null,null,
                new FeedbackAnalysis.Binding(b.jobId(),ranked,b.counts(),b.dataAsOf(),b.snapshotHash(),b.model(),b.policyHash()));
        var valid=new ToolResult("read_result",Map.of("originals",List.of(Map.of("text_preview","一条留言","likes",7))),evidence.id());
        var call=new ToolCall("read_result",Map.of("result_id",evidence.id(),"section","originals"));
        var first=new ToolExchange(call,valid);
        var later=new ToolExchange(new ToolCall("read_result",Map.of("result_id",evidence.id(),"section","originals","offset",1)),valid);
        var empty=new ToolExchange(call,new ToolResult("read_result",Map.of("originals",List.of()),evidence.id()));
        var wrong=new ToolExchange(call,new ToolResult("read_result",valid.data(),"ev_other"));
        var topics=page(evidence.id(),"topics",0,0,true);
        for (var invalid:List.of(later,empty,wrong,topics)) {
            assertThrows(AgentException.class,()->AnalysisExecutionPolicy.requireTopicsRead(spec,List.of(bound),List.of(invalid)));
        }
        assertDoesNotThrow(()->AnalysisExecutionPolicy.requireTopicsRead(spec,List.of(bound),List.of(topics,first)));
    }

    @Test void requiresContiguousPagesForTheCitedEvidence(){
        var first=page(evidence.id(),"topics",0,1,false);var last=page(evidence.id(),"topics",1,1,true);
        rejected(List.of());rejected(List.of(first));rejected(List.of(last));
        rejected(List.of(last,first));rejected(List.of(page("ev_other","topics",0,2,true)));
        rejected(List.of(page(evidence.id(),"summary",0,2,true)));rejected(List.of(page(evidence.id(),"children",0,2,true)));
        accepted(List.of(first,last));accepted(List.of(first,first,last));
    }
    @Test void emptyPageCannotBypassTheReadingRulesForANonemptySnapshot(){
        accepted(List.of(page(evidence.id(),"topics",0,0,true)));
        rejected(List.of(page(evidence.id(),"topics",100,0,true)));
    }
    @Test void verifiedZeroRecordSnapshotNeedsNoEmptyTopicRoundTripButNonEmptyStillDoes(){
        var b=evidence.feedback();
        var empty=new Evidence("ev_empty",evidence.runId(),evidence.owner(),null,null,null,null,null,
                new FeedbackAnalysis.Binding(b.jobId(),b.request(),new FeedbackAnalysis.Counts(0,0,0,0,0),b.dataAsOf(),b.snapshotHash(),b.model(),b.policyHash()));
        assertDoesNotThrow(()->AnalysisExecutionPolicy.requireComplete(spec,List.of(empty)));
        assertDoesNotThrow(()->AnalysisExecutionPolicy.requireTopicsRead(spec,List.of(empty),List.of()));
        rejected(List.of());
    }
    @Test void restoredContinuationUsesTheSameReadCoverage(){
        var pages=List.of(page(evidence.id(),"topics",0,1,false),page(evidence.id(),"topics",1,1,true));
        var operation=new PendingOperation(UUID.randomUUID(),"feedback-analysis",Instant.now().plusSeconds(30));
        var budget=new PendingOperation.Budget(100,0,0,0,0,false);
        var complete=new ExecutionState();
        complete.restore(new PendingOperation.Continuation(operation,Set.of("audience-report"),pages,MemoryTypes.View.empty(),budget));
        accepted(complete.exchanges());
        var partial=new ExecutionState();
        partial.restore(new PendingOperation.Continuation(operation,Set.of("audience-report"),pages.subList(0,1),MemoryTypes.View.empty(),budget));
        rejected(partial.exchanges());
    }
    @Test void reportRenderingDoesNotRequireMainModelToReadEveryTopic(){
        var report=TaskMeaning.defaults().resolve("视频1001的评论报告，不读取视频内容",LocalDate.now());
        assertTrue(report.analysis().reportRequired());
        assertDoesNotThrow(()->AnalysisExecutionPolicy.requireTopicsRead(report,List.of(evidence),List.of()));
    }
    @Test void quickChatAllowsTargetedSearchOrOriginalsReadWithoutTopicsPaging(){
        assertEquals(com.tianmu.agent.feedback.FeedbackCompression.QUICK_CHAT_VERSION,evidence.feedback().request().rulesVersion());
        var first=page(evidence.id(),"topics",0,10,false);
        var search=new ToolExchange(new ToolCall("search_feedback",Map.of("result_id",evidence.id(),"query","咸蛋黄")),
                new ToolResult("search_feedback",Map.of("query","咸蛋黄","matches",List.of(),"complete",true),evidence.id()));
        var originals=new ToolExchange(new ToolCall("read_result",Map.of("result_id",evidence.id(),"section","originals","topic_id","w:T1","offset",0)),
                new ToolResult("read_result",Map.of("originals",List.of(),"next_offset",0,"complete",true),evidence.id()));
        var failedSearch=new ToolExchange(new ToolCall("search_feedback",Map.of("result_id",evidence.id(),"query","咸蛋黄")),
                new ToolResult("search_feedback",Map.of("error_code","INVALID_ARGUMENTS"),evidence.id()));
        var otherSearch=new ToolExchange(new ToolCall("search_feedback",Map.of("result_id","ev_other","query","咸蛋黄")),
                new ToolResult("search_feedback",Map.of("matches",List.of()),"ev_other"));

        rejected(List.of(first));
        accepted(List.of(search));
        accepted(List.of(originals));
        rejected(List.of(failedSearch));
        rejected(List.of(otherSearch));
        rejected(List.of(first,failedSearch));
        rejected(List.of(first,otherSearch));
        accepted(List.of(first,search));
        accepted(List.of(first,originals));

        var legacyReq=new FeedbackAnalysis.Request(evidence.feedback().request().query(),evidence.feedback().request().sources(),
                evidence.feedback().request().grounding(),null,null,"feedback-analysis-v1");
        var legacyEvidence=new Evidence("ev_legacy",evidence.runId(),evidence.owner(),null,null,null,null,null,
                new FeedbackAnalysis.Binding(evidence.feedback().jobId(),legacyReq,evidence.feedback().counts(),
                        evidence.feedback().dataAsOf(),evidence.feedback().snapshotHash(),evidence.feedback().model(),evidence.feedback().policyHash()));
        var legacyFirst=page(legacyEvidence.id(),"topics",0,10,false);
        var legacySearch=new ToolExchange(new ToolCall("search_feedback",Map.of("result_id",legacyEvidence.id(),"query","咸蛋黄")),
                new ToolResult("search_feedback",Map.of("matches",List.of()),legacyEvidence.id()));
        assertEquals("INVALID_EVIDENCE",assertThrows(AgentException.class,
                ()->AnalysisExecutionPolicy.requireTopicsRead(spec,List.of(legacyEvidence),List.of(legacySearch))).code());
        assertEquals("INVALID_EVIDENCE",assertThrows(AgentException.class,
                ()->AnalysisExecutionPolicy.requireTopicsRead(spec,List.of(legacyEvidence),List.of(legacyFirst,legacySearch))).code());
    }

    private static ToolExchange rankedPage(String evidenceId, int offset, int count) {
        var rows = new ArrayList<Map<String, Object>>(count);
        for (int i = 0; i < count; i++) {
            rows.add(Map.of("id", "C:" + (offset + i + 1), "text_preview", "热评" + (offset + i + 1), "likes", 1000L - offset - i));
        }
        return new ToolExchange(
                new ToolCall("read_result", Map.of("result_id", evidenceId, "section", "originals", "offset", offset)),
                new ToolResult("read_result", Map.of("originals", rows, "next_offset", offset + count, "complete", false), evidenceId));
    }

    @Test void explicitTopNRankedCommentsVerifyActualContiguousReadCountIncludingSmallSnapshots() {
        var b = evidence.feedback();
        var baseConds = spec.conditions();
        var specTop5 = new TaskTypes.Specification("comments.analysis", baseConds,
                Map.of("video_id", "user_input", "start", "ai_planner", "end", "ai_planner",
                        "comment_ranking", "user_input", "comment_ranking_count", "5"),
                spec.analysis());
        var rankedReq = FeedbackTaskPolicy.quickRequest(specTop5);
        assertEquals(com.tianmu.agent.feedback.FeedbackCompression.RANKED_COMMENTS_VERSION, rankedReq.rulesVersion());

        var ev20 = new Evidence("ev_top5_20", evidence.runId(), evidence.owner(), null, null, null, null, null,
                new FeedbackAnalysis.Binding(b.jobId(), rankedReq, new FeedbackAnalysis.Counts(20, 0, 0, 0, 20),
                        b.dataAsOf(), b.snapshotHash(), b.model(), b.policyHash()));
        // Reading only 1 or 3 rows must fail for a Top-5 request when 20 comments exist.
        assertEquals("INVALID_EVIDENCE", assertThrows(AgentException.class,
                () -> AnalysisExecutionPolicy.requireTopicsRead(specTop5, List.of(ev20), List.of(rankedPage("ev_top5_20", 0, 1)))).code());
        assertEquals("INVALID_EVIDENCE", assertThrows(AgentException.class,
                () -> AnalysisExecutionPolicy.requireTopicsRead(specTop5, List.of(ev20), List.of(rankedPage("ev_top5_20", 0, 3)))).code());
        // Discontiguous gap (0..2 then 3..8, missing index 2) must fail.
        assertEquals("INVALID_EVIDENCE", assertThrows(AgentException.class,
                () -> AnalysisExecutionPolicy.requireTopicsRead(specTop5, List.of(ev20),
                        List.of(rankedPage("ev_top5_20", 0, 2), rankedPage("ev_top5_20", 3, 5)))).code());
        // Contiguous 0..3 + 3..5 = 5 rows passes, as does single page 0..5.
        assertDoesNotThrow(() -> AnalysisExecutionPolicy.requireTopicsRead(specTop5, List.of(ev20),
                List.of(rankedPage("ev_top5_20", 0, 3), rankedPage("ev_top5_20", 3, 2))));
        assertDoesNotThrow(() -> AnalysisExecutionPolicy.requireTopicsRead(specTop5, List.of(ev20),
                List.of(rankedPage("ev_top5_20", 0, 5))));

        // Smaller total than N (3 < 5): requires all 3 without deadlocking at 5.
        var ev3 = new Evidence("ev_top5_3", evidence.runId(), evidence.owner(), null, null, null, null, null,
                new FeedbackAnalysis.Binding(b.jobId(), rankedReq, new FeedbackAnalysis.Counts(3, 0, 0, 0, 3),
                        b.dataAsOf(), b.snapshotHash(), b.model(), b.policyHash()));
        assertEquals("INVALID_EVIDENCE", assertThrows(AgentException.class,
                () -> AnalysisExecutionPolicy.requireTopicsRead(specTop5, List.of(ev3), List.of(rankedPage("ev_top5_3", 0, 2)))).code());
        assertDoesNotThrow(() -> AnalysisExecutionPolicy.requireTopicsRead(specTop5, List.of(ev3), List.of(rankedPage("ev_top5_3", 0, 3))));

        // Multi-page N=12 exceeds single read_result limit=10: requires offset=0..10 and offset=10..12.
        var specTop12 = new TaskTypes.Specification("comments.analysis", baseConds,
                Map.of("video_id", "user_input", "start", "ai_planner", "end", "ai_planner",
                        "comment_ranking", "user_input", "comment_ranking_count", "12"),
                spec.analysis());
        var ranked12 = FeedbackTaskPolicy.quickRequest(specTop12);
        var ev12 = new Evidence("ev_top12_20", evidence.runId(), evidence.owner(), null, null, null, null, null,
                new FeedbackAnalysis.Binding(b.jobId(), ranked12, new FeedbackAnalysis.Counts(20, 0, 0, 0, 20),
                        b.dataAsOf(), b.snapshotHash(), b.model(), b.policyHash()));
        assertEquals("INVALID_EVIDENCE", assertThrows(AgentException.class,
                () -> AnalysisExecutionPolicy.requireTopicsRead(specTop12, List.of(ev12), List.of(rankedPage("ev_top12_20", 0, 10)))).code());
        assertDoesNotThrow(() -> AnalysisExecutionPolicy.requireTopicsRead(specTop12, List.of(ev12),
                List.of(rankedPage("ev_top12_20", 0, 10), rankedPage("ev_top12_20", 10, 2))));
    }
}
