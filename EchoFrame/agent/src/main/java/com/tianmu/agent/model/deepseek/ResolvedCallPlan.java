package com.tianmu.agent.model.deepseek;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AdaptivePolicy.*;
import com.tianmu.agent.runtime.control.CallControl;

/** Resolve one foreground request. No side effects, reservation, projection or retries here. */
record ResolvedCallPlan(Reasoning proposed, ModelInstructions instructions, int tokens, String limit) {
    static ResolvedCallPlan choose(CallControl control, DeepSeekProperties config, ModelInstructions base) {
        var policy = CallPolicy.of(control.frozenContext());
        int normal = config.harnessMaxTokens();
        if (policy == null || control.intent() == CallIntent.PROTECTED
                || base.toolChoice() != ModelInstructions.ToolChoice.AUTO
                || !config.harnessModel().startsWith("deepseek"))
            return new ResolvedCallPlan(Reasoning.INHERIT,base,normal,"PROTECTED");
        Reasoning candidate = switch (control.intent()) {
            case DEFINITION -> Reasoning.DISABLED;
            case REWRITE -> Reasoning.LOW;
            case LONG_ANSWER -> policy.longReasoning();
            default -> Reasoning.INHERIT;
        };
        var actual = policy.reasoning() == Dynamic.ENFORCE ? base.withReasoning(candidate) : base;
        if (control.intent() != CallIntent.LONG_ANSWER || policy.budget() != Dynamic.ENFORCE)
            return new ResolvedCallPlan(candidate,actual,normal,"DEFAULT");
        int target = policy.longTokens();
        if (target <= normal || target > config.allowedOutput())
            return new ResolvedCallPlan(candidate,actual,normal,"CAP_BLOCKED");
        return new ResolvedCallPlan(candidate,actual,target,"LONG");
    }

    ResolvedCallPlan constrain(CallControl control, int normal, long bytes, boolean pressure) {
        var policy = control.frozenContext().adaptive();
        String blocked = null;
        if (pressure || bytes > control.frozenContext().maxInputBytes()) blocked = "PRESSURE";
        else if (policy.window() == Window.ENFORCE && bytes + tokens + policy.safetyTokens() > policy.windowTokens())
            blocked = "WINDOW";
        else if (!control.budget().canExpand(bytes + tokens + 1024L)) blocked = "BUDGET";
        return blocked == null ? this : new ResolvedCallPlan(proposed,instructions,normal,blocked);
    }
}
