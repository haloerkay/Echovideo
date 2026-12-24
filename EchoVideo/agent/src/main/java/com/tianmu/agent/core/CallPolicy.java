package com.tianmu.agent.core;

import java.util.Objects;
import com.tianmu.agent.core.AdaptivePolicy.*;

/** Frozen per admitted run. Only explicitly enabled features change the wire request. */
public record CallPolicy(Dynamic reasoning, Dynamic budget, Dynamic timing, Dynamic skill,
                         Reasoning longReasoning, int longTokens, int extensionMillis,
                         @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
                         Dynamic boundMetric) {
    public CallPolicy(Dynamic reasoning,Dynamic budget,Dynamic timing,Dynamic skill,Reasoning longReasoning,
                      int longTokens,int extensionMillis) {
        this(reasoning,budget,timing,skill,longReasoning,longTokens,extensionMillis,null);
    }
    public CallPolicy {
        if (boundMetric==Dynamic.OFF) boundMetric=null;
        Objects.requireNonNull(reasoning);
        Objects.requireNonNull(budget);
        Objects.requireNonNull(timing);
        Objects.requireNonNull(skill);
        Objects.requireNonNull(longReasoning);
        if (longTokens < 128 || longTokens > 8192 || extensionMillis < 0 || extensionMillis > 10000
                || longReasoning == Reasoning.DISABLED || extensionMillis > 0 && timing != Dynamic.ENFORCE)
            throw new IllegalArgumentException("Invalid call policy");
    }

    public boolean enabled() {
        return boundMetric != null || reasoning != Dynamic.OFF || budget != Dynamic.OFF || timing != Dynamic.OFF || skill != Dynamic.OFF;
    }

    public static CallPolicy of(ExecutionPolicySnapshot.Context context) {
        var adaptive = context == null ? null : context.adaptive();
        var response = adaptive == null ? null : adaptive.response();
        return response == null || response.performance() == null ? null : response.performance().calls();
    }
}
