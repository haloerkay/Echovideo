package com.tianmu.agent.application;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.ToolExchange;
import com.tianmu.agent.core.AgentTypes.ToolResult;
import com.tianmu.agent.core.TaskTypes.PreparedTask;
import com.tianmu.agent.runtime.spi.ArtifactAuthority;
import com.tianmu.agent.runtime.spi.CompletionEvaluator.ArtifactReceipt;
import com.tianmu.agent.runtime.store.ReportStore;
import org.springframework.stereotype.Component;
import java.util.List;
import java.util.Optional;
import java.util.Set;

@Component
public final class FeedbackReportAuthority implements ArtifactAuthority {
    private final ReportStore reports;

    public FeedbackReportAuthority(ReportStore reports) { this.reports = reports; }

    static boolean applies(PreparedTask task) {
        if (task == null || task.specification().reading() == null) return false;
        var reading = task.specification().reading();
        return reading.reportRequired() && !reading.textSources().isEmpty();
    }

    private static boolean claimsReady(ToolResult result) {
        return ("create_feedback_report".equals(result.tool()) || "generate_feedback_report".equals(result.tool()))
                && "READY".equals(result.data().get("status"));
    }

    static Optional<ToolResult> latestClaim(List<ToolExchange> exchanges) {
        for (int index = exchanges.size() - 1; index >= 0; index--) {
            var result = exchanges.get(index).result();
            if (claimsReady(result)) return Optional.of(result);
        }
        return Optional.empty();
    }

    static ArtifactReceipt claimedReceipt(ToolResult result) {
        if (!claimsReady(result) || result.evidenceId() == null
                || !(result.data().get("artifact_id") instanceof String id) || id.isBlank()
                || !(result.data().get("url") instanceof String url) || url.isBlank()) return null;
        return new ArtifactReceipt(id, result.evidenceId(), url);
    }

    @Override
    public Set<ArtifactReceipt> verify(PreparedTask task, List<ToolExchange> exchanges) {
        if (!applies(task)) return Set.of();
        var receipt = latestClaim(exchanges).map(FeedbackReportAuthority::claimedReceipt).orElse(null);
        if (receipt == null || !ReportStore.reference(task.runId(), receipt.artifactId()).url().equals(receipt.url())) return Set.of();
        try {
            var stored = reports.describeReport(task.runId(), task.scope(), receipt.artifactId());
            return receipt.evidenceId().equals(stored.evidenceId()) ? Set.of(receipt) : Set.of();
        } catch (AgentException failure) {
            if (Set.of("RESULT_NOT_FOUND", "REPORT_SOURCE_UNAVAILABLE").contains(failure.code())) return Set.of();
            throw failure;
        }
    }
}
