package com.tianmu.agent.model.deepseek;

import com.tianmu.agent.core.AdaptivePolicy;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.harness.trace.TraceAttributes;
import io.opentelemetry.api.trace.Span;
import java.util.Map;

/** Operator-configured conservative bound on serialized UTF-8 plus framing reserve.
 * Not a tokenizer. Billing and response accounting stay in ModelBudget. */
final class ModelWindow {
    static void check(AdaptivePolicy policy,int requestBytes,int outputTokens) {
        if(policy==null || policy.window()==AdaptivePolicy.Window.OFF)return;
        TraceAttributes.apply(Span.current(),Map.of("context.estimated_tokens",requestBytes,
                "context.estimate_version",policy.estimator(),"context.window_tokens",policy.windowTokens(),
                "context.reserved_output",outputTokens));
        if(policy.window()==AdaptivePolicy.Window.ENFORCE &&
                (long)requestBytes+outputTokens+policy.safetyTokens()>policy.windowTokens())
            throw new AgentException("MODEL_CONTEXT_TOO_LARGE","Outbound payload exceeds configured model window");
    }
}
