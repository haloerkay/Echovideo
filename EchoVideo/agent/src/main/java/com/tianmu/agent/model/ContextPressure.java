package com.tianmu.agent.model;

import com.tianmu.agent.core.AdaptivePolicy;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.harness.trace.TraceAttributes;
import io.opentelemetry.api.trace.Span;
import java.util.*;
import java.util.function.Function;

/** Per-request dry run. Measuring an alternative does not reserve tokens, dispatch or write run state. */
public final class ContextPressure {
    public record Size(int body,int guarded) {}
    private final AdaptivePolicy policy;
    private final int inputLimit,output;
    private final Function<List<? extends Map<String,?>>,Size> measure;
    public ContextPressure(AdaptivePolicy policy,int inputLimit,int output,Function<List<? extends Map<String,?>>,Size> measure) {
        this.policy=policy;this.inputLimit=inputLimit;this.output=output;this.measure=measure;
    }
    static boolean requiresVerbatim(String query) {
        return query.matches("(?s).*(?:逐字|原文|历史|之前|上次|前面|最初|第一次|第.{1,4}句|复述|一开始).*");
    }
    boolean protectSource(String query) {
        return policy.response()!=null && policy.response().selection()==AdaptivePolicy.Dynamic.ENFORCE
                && query.matches("(?s).*(?:上一段|上段|上一条|上一个回答|刚才那段|你的回答|刚才的回答|改写|缩写|润色|片名|更正|原样).*");
    }
    public Size size(List<? extends Map<String,?>> messages){return measure.apply(messages);}
    public boolean enforce(){return policy.tuning().dynamic()==AdaptivePolicy.Dynamic.ENFORCE;}
    public int pressure(Size size) {
        long load=100L*size.guarded()/inputLimit;
        if(policy.window()==AdaptivePolicy.Window.ENFORCE && policy.windowTokens()>0)
            load=Math.max(load,100L*((long)size.body()+output+policy.safetyTokens())/policy.windowTokens());
        return (int)Math.min(Integer.MAX_VALUE,load);
    }
    public boolean soft(Size size){return pressure(size)>=policy.tuning().softPercent();}
    public boolean hard(Size size){return pressure(size)>=policy.tuning().hardPercent();}
    public void finish(Size before,Size after,int steps,String profile) {
        TraceAttributes.apply(Span.current(),Map.of("context.dynamic_mode",policy.tuning().dynamic().name(),
                "context.initial_request_bytes",before.body(),"context.planned_request_bytes",after.body(),
                "context.pressure_percent",pressure(before),"context.planned_pressure_percent",pressure(after),
                "context.plan_steps",steps,"context.selected_profile",profile));
        if(enforce() && (after.guarded()>inputLimit || policy.window()==AdaptivePolicy.Window.ENFORCE
                && (long)after.body()+output+policy.safetyTokens()>policy.windowTokens()))
            throw new AgentException("MODEL_CONTEXT_TOO_LARGE","Required context exceeds frozen budget");
    }
}
