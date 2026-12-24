package com.tianmu.agent.harness;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.CallIntent;
import com.tianmu.agent.core.CallPolicy;
import java.time.Duration;
import java.time.Instant;
import com.tianmu.agent.harness.hook.*;
import com.tianmu.agent.harness.trace.*;
import com.tianmu.agent.runtime.RunState;
import io.opentelemetry.api.trace.*;
import io.opentelemetry.context.*;
import org.springframework.stereotype.Component;
import java.util.*;
import java.util.function.Supplier;
import java.util.function.Function;
import com.tianmu.agent.runtime.control.*;

@Component
public class RuntimeHarness implements AutoCloseable {
    private final Tracer tracer;
    private final HookDispatcher hooks;
    private final TransformDispatcher transforms;
    private final LoopControl loopControl;
    private final boolean ownsLoopControl;
    private TraceDetails traceDetails;
    private final Map<UUID, HarnessSession> sessions = new java.util.concurrent.ConcurrentHashMap<>();
    @org.springframework.beans.factory.annotation.Autowired
    public RuntimeHarness(Tracer tracer, HookDispatcher hooks, TransformDispatcher transforms, LoopControl control, TraceDetails details) {
        this(tracer, hooks, transforms, control, false);
        this.traceDetails = details;
    }
    public RuntimeHarness(Tracer tracer, HookDispatcher hooks, TransformDispatcher transforms, LoopControl control) { this(tracer, hooks, transforms, control, false); }
    public RuntimeHarness(Tracer tracer, HookDispatcher hooks, TransformDispatcher transforms) {
        this(tracer, hooks, transforms, new LoopControl(LoopPolicy.defaults()), true);
    }
    private RuntimeHarness(Tracer tracer, HookDispatcher hooks, TransformDispatcher transforms, LoopControl control, boolean owns) {
        this.tracer = tracer; this.hooks = hooks; this.transforms = transforms;
        this.loopControl = control; this.ownsLoopControl = owns;
    }
    public RuntimeHarness(Tracer tracer, HookDispatcher hooks) {
        this(tracer, hooks, new TransformDispatcher(List.of(), tracer,
                new com.fasterxml.jackson.databind.ObjectMapper().findAndRegisterModules()));
    }
    public <T> T transform(RunState run, TransformPoint<T> point, T input) {
        HarnessSession session = start(run);
        return transforms.apply(point, input, new TransformContext("1.0", run.id, session.traceId(),
                run.snapshot().steps()), run::checkpoint);
    }
    public HarnessSession start(RunState run) {
        loopControl.arm(run);
        HarnessSession session = sessions.computeIfAbsent(run.id, id -> new HarnessSession(run, tracer, hooks, traceDetails, policy(run)));
        run.traceId(session.traceId());
        loopControl.arm(run);
        session.begin();
        return session;
    }
    public void execute(RunState run, Runnable operation) { start(run).execute(operation); }
    public LoopPolicy policy() { return loopControl.policy(); }
    public LoopPolicy policy(RunState run) { return RunPolicies.loop(run,policy()); }
    public void marker(RunState run, SpanType type, Map<String, Object> attributes) {
        start(run).marker(type, attributes);
    }
    public <T> T modelCall(RunState run, boolean finalizing, Function<CallControl, T> operation) {
        return modelCall(run,finalizing,CallIntent.PROTECTED,operation);
    }
    public <T> T modelCall(RunState run, boolean finalizing, CallIntent intent, Function<CallControl,T> operation) {
        run.modelCallStarted();
        var current = policy(run);
        Duration timeout = finalizing ? current.finalizeTimeout() : current.modelTimeout();
        var options = run.executionPolicy()==null ? null : CallPolicy.of(run.executionPolicy().context());
        if (!finalizing && intent==CallIntent.LONG_ANSWER && options!=null && options.extensionMillis()>0) {
            var expanded = timeout.plusMillis(options.extensionMillis());
            long reserve = current.finalizeEnabled()?current.finalizeTimeout().toMillis():0L;
            boolean allow = Duration.between(Instant.now(),run.deadline()).toMillis() >= expanded.toMillis()+reserve+2000
                    && loopControl.hasSpareWorker() && run.modelBudget().canRetryWithHeadroom();
            if (allow) timeout = expanded;
            TraceAttributes.apply(Span.current(),Map.of("time.extension_ms",allow?options.extensionMillis():0));
        }
        int step=run.snapshot().steps();
        long began=System.nanoTime();
        var first=new java.util.concurrent.atomic.AtomicLong(-1);
        run.emit("TEXT_START", java.util.Map.of("step",step));
        boolean retain=false;
        try { T result=loopControl.call(run, timeout,
                "MODEL_CALL_TIMEOUT", "MODEL_ERROR", this::contextual, control -> operation.apply(control.withIntent(intent).withTextOutput(text -> { run.checkpoint(); run.emit("TEXT_DELTA",java.util.Map.of("text",text,"step",step));
                    if(first.get()<0 && text.codePoints().anyMatch(Character::isLetterOrDigit))
                        first.compareAndSet(-1,(System.nanoTime()-began)/1_000_000); })), timing());
            retain=result instanceof com.tianmu.agent.core.AgentTypes.Decision decision && decision.kind()==com.tianmu.agent.core.AgentTypes.Kind.ANSWER;
            return result;
        } finally {
            TraceAttributes.apply(Span.current(),Map.of("delivery.segment",step,
                    "delivery.segment_state",first.get()<0?"NO_TEXT":retain?"ANSWER_CANDIDATE":"INTERMEDIATE"));
            if(first.get()>=0)TraceAttributes.apply(Span.current(),Map.of("delivery.segment_readable_ms",first.get()));
            if(!retain && !com.tianmu.agent.core.AgentTypes.terminal(run.snapshot().status()))
                run.emit("TEXT_END",java.util.Map.of("step",step));
        }
    }
    public <T> T toolCall(RunState run, boolean isolated, Function<CallControl, T> operation) {
        return loopControl.toolCall(run, false, isolated, policy(run).toolTimeout(), this::contextual, operation, timing());
    }
    public <T> T videoToolCall(RunState run, boolean isolated, Function<CallControl, T> operation) {
        return loopControl.toolCall(run, true, isolated, run.executionPolicy()==null?java.time.Duration.ofSeconds(120):java.time.Duration.ofMillis(run.executionPolicy().timeouts().videoToolMillis()), this::contextual, operation, timing());
    }
    private java.util.function.BiConsumer<String, Long> timing() {
        Span span = Span.current();
        return (name, value) -> TraceAttributes.apply(span, Map.of(name, value));
    }
    public void forget(UUID id) { sessions.remove(id); }
    /** Batch prepare/commit hooks run on the coordinator, never concurrently in handlers. */
    public void toolHook(RunState run,HookPoint point,Map<String,Object> attributes){
        if(point!=HookPoint.PRE_TOOL && point!=HookPoint.POST_TOOL)throw new IllegalArgumentException("Not a tool hook");
        start(run).fire(point,attributes);
    }
    public void discard(UUID id) { HarnessSession session = sessions.remove(id); if (session != null) session.discard(); }
    @Override public void close() { if (ownsLoopControl) loopControl.close(); sessions.clear(); }
    public <T> T stage(RunState run, String name, HookPoint before, HookPoint after,
                       Map<String, Object> attributes, Supplier<T> operation) {
        HarnessSession session = start(run);
        Context parent = Span.current().getSpanContext().getTraceId().equals(session.traceId())
                ? Context.current() : session.context();
        Span span = tracer.spanBuilder(name).setParent(parent).startSpan();
        TraceNode.begin(span, name);
        TraceAttributes.apply(span, attributes);
        TraceAttributes.apply(span, TraceSemantics.identity(run));
        SpanType type = SpanType.forStage(name);
        if (type != null) TraceAttributes.apply(span, Map.of("span.type", type.value()));
        TraceAttributes.apply(span, Map.of("run.id", run.id.toString(), "loop.step", run.snapshot().steps()));
        boolean executed = false;
        String outcome = "success";
        String error = "";
        Map<String, Object> resultAttributes = new HashMap<>();
        var io=new com.tianmu.agent.harness.trace.IoTimings();
        try (Scope scope = com.tianmu.agent.harness.trace.TraceModelCall.bind(parent.with(span).with(com.tianmu.agent.harness.trace.IoTimings.KEY,io),tracer,TraceSemantics.identity(run)).makeCurrent(); TraceLogScope mdc = new TraceLogScope(span, run.id.toString())) {
            try {
                run.checkpoint();
                if (before != null) session.fire(before, attributes);
                run.checkpoint();
                executed = true;
                T value = operation.get();
                TraceDetails.output(value);
                TraceNode.success(span);
                resultAttributes.putAll(TraceSemantics.result(type, value));
                if(Boolean.FALSE.equals(resultAttributes.get("tool.success"))){
                    outcome="business_error";span.setStatus(StatusCode.ERROR);
                    TraceAttributes.apply(span,Map.of("node.status","FAILED"));
                }
                return value;
            } catch (RuntimeException e) {
                TraceNode.failure(span, e);
                outcome = "error";
                error = e instanceof AgentException agent ? agent.code() : "INTERNAL_ERROR";
                span.setStatus(StatusCode.ERROR);
                TraceAttributes.apply(span, Map.of("error.code", error, "exception.type", e.getClass().getSimpleName()));
                if (type == SpanType.TOOL_CALL) resultAttributes.put("tool.success", false);
                if (type == SpanType.LLM_INFERENCE) resultAttributes.put("model.decision", "ERROR");
                throw e;
            } finally {
                Map<String, Object> result = new HashMap<>(attributes);
                result.putAll(resultAttributes);
                result.put("operation.outcome", outcome);
                result.put("operation.executed", executed && !Set.of("DISABLED", "SKIPPED").contains(attributes.getOrDefault("preparation.state", "")));
                if (!error.isEmpty()) { result.put("error.code", error); result.remove("node.status"); }
                TraceAttributes.apply(span, result);
                if (after != null) session.fire(after, result);
            }
        } finally { io.export(span);span.end(); }
    }
    public Runnable contextual(Runnable operation) {
        Context captured = Context.current();
        Map<String, String> capturedMdc = org.slf4j.MDC.getCopyOfContextMap();
        return () -> {
            Map<String, String> previous = org.slf4j.MDC.getCopyOfContextMap();
            try (Scope scope = captured.makeCurrent()) {
                if (capturedMdc == null) org.slf4j.MDC.clear(); else org.slf4j.MDC.setContextMap(capturedMdc);
                operation.run();
            } finally {
                if (previous == null) org.slf4j.MDC.clear(); else org.slf4j.MDC.setContextMap(previous);
            }
        };
    }
}
