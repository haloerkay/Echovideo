package com.tianmu.agent.application;

import com.tianmu.agent.core.AgentTypes.ToolExchange;
import com.tianmu.agent.core.AnalysisContract.Source;
import com.tianmu.agent.core.FeedbackAnalysis.VisionFallbackReason;
import com.tianmu.agent.core.TaskConditions;
import com.tianmu.agent.core.TaskTypes.Specification;
import java.util.List;
import java.util.Set;

/** Authorization derived from this run's host tool exchanges. */
public final class FeedbackVisionFallback {
    public static final String TOOL = "analyze_video_content";
    public static final String STATUS = "VISION_UNAVAILABLE_FALLBACK";

    private FeedbackVisionFallback() {}

    public static boolean permitted(Specification spec) {
        return spec != null && spec.typed() instanceof TaskConditions.Report && spec.reading() != null
                && spec.reading().reportRequired() && spec.reading().includes(Source.VIDEO)
                && !spec.reading().textSources().isEmpty()
                && Set.of("audience.report", "danmaku.report", "comments.analysis").contains(spec.type());
    }

    public static VisionFallbackReason reason(Specification spec, List<ToolExchange> exchanges) {
        if (!permitted(spec) || !(spec.typed() instanceof TaskConditions.Report report)) return null;
        for (var exchange : exchanges) {
            var result = exchange.result();
            if (!TOOL.equals(exchange.call().name()) || !TOOL.equals(result.tool())
                    || !STATUS.equals(result.data().get("status")) || !result.allEvidenceIds().isEmpty()
                    || result.pending() != null || !(exchange.call().arguments().get("video_id") instanceof Number id)
                    || id.longValue() != report.query().videoId()) continue;
            var reason = VisionFallbackReason.fromCode(result.data().get("reason"));
            if (reason != null) return reason;
        }
        return null;
    }
}
