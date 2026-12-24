package com.tianmu.agent.application;

import com.tianmu.agent.feedback.FeedbackCompression;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import java.util.*;

/** Frozen task -> analysis request. Tools cannot add a source or reinterpret the original words. */
public final class FeedbackTaskPolicy {
    private FeedbackTaskPolicy(){}
    public static Request request(Specification task){
        if(task==null || task.reading()==null || task.reading().textSources().isEmpty())throw new AgentException("TASK_CONSTRAINT_VIOLATION","No feedback sources selected");
        DanmakuTypes.Query query;Long start=task.reading().videoStartMs(),end=task.reading().videoEndMs();
        if(task.typed() instanceof TaskConditions.Report report && Set.of("audience.report","danmaku.report","comments.analysis").contains(task.type()))query=report.query();
        else if(task.typed() instanceof TaskConditions.Interaction draft && draft.feedback()!=null){query=draft.feedback();start=draft.video().startMs();end=draft.video().endMs();}
        else throw new AgentException("TASK_CONSTRAINT_VIOLATION","Task has no frozen feedback interval");
        var sources=EnumSet.noneOf(Source.class);for(var s:task.reading().textSources())sources.add(Source.valueOf(s.name()));
        var grounding=task.reading().includes(AnalysisContract.Source.VIDEO)?Grounding.VIDEO_GROUNDED:Grounding.FEEDBACK_ONLY;
        String rulesVersion = task.reading().reportRequired() ? "feedback-analysis-v1" : FeedbackCompression.QUICK_CHAT_VERSION;
        if (!task.reading().reportRequired() && "comments.analysis".equals(task.type())
                && "user_input".equals(task.provenance().get("comment_ranking"))
                && sources.equals(Set.of(Source.COMMENT)) && grounding == Grounding.FEEDBACK_ONLY)
            rulesVersion = FeedbackCompression.RANKED_COMMENTS_VERSION;
        return new Request(query,sources,grounding,grounding==Grounding.VIDEO_GROUNDED?start:null,grounding==Grounding.VIDEO_GROUNDED?end:null,rulesVersion,task.reading().forceReanalysis(),task.reading().reportFocus());
    }
    public static Request quickRequest(Specification task){
        var r=request(task);
        if(!FeedbackCompression.quickChatVersion(r.rulesVersion()))
            throw new AgentException("TASK_CONSTRAINT_VIOLATION","Quick chat feedback protocol requires reportRequired=false");
        return r;
    }
    public static Request pipelineRequest(Specification task){var r=request(task);return new Request(r.query(),r.sources(),r.grounding(),r.videoStartMs(),r.videoEndMs(),com.tianmu.agent.feedback.FeedbackPreparationService.VERSION,r.forceReanalysis(),r.reportFocus());}
    public static Request compressedRequest(Specification task){return compressedRequest(task,com.tianmu.agent.feedback.FeedbackCompression.FIVE_VERSION);}
    public static Request compressedRequest(Specification task,String version){
        if(!com.tianmu.agent.feedback.FeedbackCompression.representativeVersion(version))
            throw new AgentException("TASK_CONSTRAINT_VIOLATION","Unsupported representative report protocol");
        var r=request(task);return new Request(r.query(),r.sources(),r.grounding(),r.videoStartMs(),r.videoEndMs(),version,r.forceReanalysis(),r.reportFocus());
    }
    public static void require(Specification task,Request supplied){
        var expected = request(task);
        if (FeedbackCompression.RANKED_COMMENTS_VERSION.equals(expected.rulesVersion()) && !expected.equals(supplied))
            throw new AgentException("TASK_CONSTRAINT_VIOLATION","Ranked comments require the frozen original snapshot");
        if(!expected.equals(supplied) && !pipelineRequest(task).equals(supplied)
                && !(com.tianmu.agent.feedback.FeedbackCompression.representativeVersion(supplied.rulesVersion())
                && compressedRequest(task,supplied.rulesVersion()).equals(supplied)))
            throw new AgentException("TASK_CONSTRAINT_VIOLATION","Analysis differs from prepared task");
    }
}
