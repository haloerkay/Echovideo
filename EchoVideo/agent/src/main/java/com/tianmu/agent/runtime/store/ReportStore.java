package com.tianmu.agent.runtime.store;

import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.DanmakuTypes.ReportRef;
import java.util.UUID;

/** Report consumers need neither run creation nor runner recovery capabilities. */
public interface ReportStore {
    int MAX_REPORT_BYTES = 256 * 1024;
    record Description(String evidenceId,java.time.Instant createdAt,String provenance){}
    static ReportRef reference(UUID runId, String artifactId) {
        return new ReportRef(artifactId, "/api/agent/runs/" + runId + "/reports/" + artifactId);
    }
    default Description describeReport(UUID runId,AccessScope owner,String artifactId){throw new AgentException("RESULT_NOT_FOUND","Report provenance unavailable");}
    default ReportRef saveReport(UUID runId, AccessScope owner, String evidenceId, byte[] html) {
        throw new AgentException("STORAGE_REQUIRED", "Report storage unavailable");
    }
    /** Background completion retries reuse a ready report already bound to this run and evidence. */
    default ReportRef reuseOrSaveReport(UUID runId, AccessScope owner, String evidenceId, byte[] html) {
        throw new AgentException("STORAGE_REQUIRED", "Retryable report storage unavailable");
    }
    default byte[] report(UUID runId, AccessScope owner, String artifactId) {
        throw new AgentException("RESULT_NOT_FOUND", "Report not found");
    }
}
