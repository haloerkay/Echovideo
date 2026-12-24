package com.tianmu.agent.tool.builtin;
import com.tianmu.agent.tool.*;
import com.tianmu.agent.core.AgentTypes.*;
@org.springframework.stereotype.Component
public final class GenerateFeedbackReportTool implements AgentTool {
    public String name(){return "generate_feedback_report";}
    public ToolArguments.Validation preflight(ToolCall call,ToolContext context){
        var contract=context.analysisContract();
        if(contract!=null && call.arguments().containsKey("video_evidence_id")
                && !contract.includes(com.tianmu.agent.core.AnalysisContract.Source.VIDEO)
                && !context.feedbackVisionFallbackAvailable())
            return new ToolArguments.Validation(java.util.List.of(
                    new ToolArguments.Issue("video_evidence_id",ToolArguments.Problem.EVIDENCE_SELECTION)),false);
        return new ToolArguments.Validation(java.util.List.of(),false);
    }
    public ToolResult execute(ToolCall call,ToolContext context){return context.generateFeedbackReport(ToolArguments.text(call,"materials_id"),call.arguments().containsKey("video_evidence_id")?ToolArguments.text(call,"video_evidence_id"):null);}
}
