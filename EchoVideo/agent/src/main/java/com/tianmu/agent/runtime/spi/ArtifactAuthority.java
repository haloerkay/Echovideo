package com.tianmu.agent.runtime.spi;

import com.tianmu.agent.core.AgentTypes.ToolExchange;
import com.tianmu.agent.core.TaskTypes.PreparedTask;
import java.util.List;
import java.util.Set;

/** Resolves stored artifacts before the completion policy evaluates a proposal. */
public interface ArtifactAuthority {
    ArtifactAuthority NONE = (task, exchanges) -> Set.of();

    Set<CompletionEvaluator.ArtifactReceipt> verify(PreparedTask task, List<ToolExchange> exchanges);
}
