package com.tianmu.agent.application;

import com.tianmu.agent.core.AnalysisContract;
import com.tianmu.agent.core.AgentTypes.ToolResult;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.preparation.TaskTimeText;
import java.util.List;
import java.util.Map;
import java.util.Set;

public final class FeedbackRequestRecovery {
    private static final Set<String> UNAVAILABLE_VIDEO = Set.of("VIDEO_SOURCE_UNAVAILABLE","VIDEO_CONTENT_UNAVAILABLE",
            "VIDEO_FRAME_UNAVAILABLE","VIDEO_MEDIA_UNAVAILABLE","VIDEO_STORAGE_UNAVAILABLE","VIDEO_SOURCE_UNSUPPORTED",
            "VIDEO_EXTRACTION_UNAVAILABLE","VIDEO_EXTRACTION_TIMEOUT","VIDEO_DECODE_FAILED","VIDEO_PROCESSOR_BUSY");
    private FeedbackRequestRecovery() {}

    public static boolean missingVideo(String code) {
        return code!=null && UNAVAILABLE_VIDEO.contains(code);
    }

    public static String missingVideo(Specification task,List<ToolResult> observations) {
        String message="暂时没有可用的视频画面，这次无法结合画面判断。";
        if(task==null || task.reading()==null || task.reading().textSources().isEmpty())
            return message+"请稍后再试，或换一条视频。";
        long eligible=observations.stream().filter(result->"prepare_feedback_materials".equals(result.tool()) && result.evidenceId()!=null)
                .map(result->result.data().get("summary")).map(summary->summary instanceof Map<?,?> map?map.get("eligible"):null)
                .filter(Number.class::isInstance).map(Number.class::cast)
                .mapToLong(Number::longValue).findFirst().orElse(-1);
        if(eligible>=0)message+="已取到 "+eligible+" 条有效留言。";
        var sources=task.reading().textSources();
        String label=sources.size()==2?"评论和弹幕":sources.contains(AnalysisContract.Source.COMMENT)?"评论":"弹幕";
        return message+"可以先分析"+label+"，请回复“只看"+label+"”；也可以稍后再试。";
    }

    public static String clarification(String code) {
        return switch(code) {
            case "DATE_OUT_OF_RANGE" -> TaskTimeText.REPORT_TIME_GUIDANCE;
            case "FORBIDDEN","VIDEO_NOT_FOUND" -> "当前账号无法读取这条视频或它的留言。你可以选择自己账号下有权限的视频再试。";
            default -> null;
        };
    }
}
