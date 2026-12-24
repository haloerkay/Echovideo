package com.tianmu.agent.runtime.spi;

import com.tianmu.agent.core.ReportTaskState;
import com.tianmu.agent.core.ExecutionPolicySnapshot;
import com.tianmu.agent.core.ModelInstructions;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.TaskTypes.PreparedTask;
import java.util.*;

/** Read-only task-owned execution hints; cannot grant access or mutate the execution ledger. */
public interface TaskExecutionPolicy {
    record Input(PreparedTask task,int modelCallLimit,Map<String,Evidence> evidence,Set<String> registeredArtifacts,
                 ExecutionPolicySnapshot acceptedPolicy) {
        public Input(PreparedTask task,int modelCallLimit,Map<String,Evidence> evidence,Set<String> registeredArtifacts) {
            this(task,modelCallLimit,evidence,registeredArtifacts,null);
        }
        public Input { evidence=Map.copyOf(evidence);registeredArtifacts=Set.copyOf(registeredArtifacts); }
    }
    /** Opt in only for a repeated successful read. Other calls retain the no-progress failure. */
    default Optional<String> repeatedReadQuestion(ModelContext context, ToolCall call) { return Optional.empty(); }
    /** Restrict presentation to the existing clarification capability for this decision only. */
    default boolean clarificationOnly(ModelContext context,com.tianmu.agent.core.AdaptivePolicy.Performance policy){
        return false;
    }
    /** Suppress only proven overlapping read requests within the current execution. */
    default boolean coveredRead(ModelContext context,ToolCall call){ return false; }
    default com.tianmu.agent.core.CallIntent callIntent(ModelContext context) {
        return com.tianmu.agent.core.CallIntent.PROTECTED;
    }
    /** One trusted host proposal, subject to the same tool dispatch and live authorization. */
    default Optional<ToolCall> initialSkill(ModelContext context, Map<String,String> resources) {
        return Optional.empty();
    }
    int maxTurns(Input input,int configured);
    ReportTaskState project(Input input);
    default Optional<ToolCall> initialTool(Input input) { return Optional.empty(); }
    default boolean presentTool(Input input, Set<String> activeSkills, String name) { return true; }
    default boolean presentSkill(Input input, Set<String> activeSkills, String name) { return true; }
    default ModelInstructions modelInstructions(ModelContext context) { return ModelInstructions.automatic(); }
}
