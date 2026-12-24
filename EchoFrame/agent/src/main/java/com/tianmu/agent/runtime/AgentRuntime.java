package com.tianmu.agent.runtime;

import com.tianmu.agent.core.StopReason;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.ExecutionPolicySnapshot;
import com.tianmu.agent.core.ModelInstructions;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.model.ModelPort;
import com.tianmu.agent.tool.ToolDispatcher;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.hook.*;
import com.tianmu.agent.runtime.control.*;
import com.tianmu.agent.runtime.loop.AgentLoop;
import com.tianmu.agent.runtime.spi.ArtifactAuthority;
import org.slf4j.*;
import org.springframework.stereotype.Component;
import java.time.*;
import java.util.*;
import java.util.function.Predicate;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.harness.trace.*;

@Component
public class AgentRuntime {
    @org.springframework.beans.factory.annotation.Autowired(required=false) private java.util.List<com.tianmu.agent.runtime.spi.ContextAuthority> contextAuthorities=java.util.List.of();
    @org.springframework.beans.factory.annotation.Autowired(required=false) private com.tianmu.agent.runtime.spi.ToolArgumentObserver argumentObserver;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private ToolBatchExecutor toolBatches;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private ToolBatchLedger batchLedger;
    private static final Logger log = LoggerFactory.getLogger(AgentRuntime.class);
    private final String finalizeDirective;
    private final ModelPort model;
    private final ToolDispatcher tools;
    private final com.tianmu.agent.runtime.spi.ResponseDelivery delivery;
    private final com.tianmu.agent.runtime.spi.TaskExecutionPolicy taskPolicy;
    private final com.tianmu.agent.runtime.spi.CompletionEvaluator completion;
    private final RuntimeHarness harness;
    private final ArtifactAuthority artifacts;
    private final AgentLoop loop = new AgentLoop();
    private static final class Progress {
        final Set<ToolCall> successfulCalls = new HashSet<>();
        String failingTool;
        int consecutiveFailures;
        int argumentCorrections;

        private static boolean skipped(ToolResult result) {
            return "TOOL_FAILURE_LIMIT".equals(result.data().get("error_code"))
                    && Boolean.FALSE.equals(result.data().get("handler_executed"));
        }

        int nextAttempt(String name) {
            return name.equals(failingTool) ? consecutiveFailures + 1 : 1;
        }

        // Apply the same ordered facts to a live run and a restored continuation.
        void record(ToolCall call, ToolResult result) {
            var data = result.data();
            if (data.get("batch_validation") instanceof Map<?, ?> validation) {
                // One correction for the group, zero executed handlers.
                if (validation.get("correction") instanceof Number n)
                    argumentCorrections = Math.max(argumentCorrections, n.intValue());
                return;
            }
            if (!data.containsKey("error_code")) {
                successfulCalls.add(new ToolCall(call.name(), call.arguments()));
                failingTool = null;
                consecutiveFailures = 0;
                return;
            }
            if (skipped(result)) return;
            if (data.containsKey("input_validation")) argumentCorrections++;
            consecutiveFailures = nextAttempt(call.name());
            failingTool = call.name();
        }

        // End a parallel slice at the earliest possible stop. A success can only move
        // that boundary later. Different tool names start a new streak.
        int dispatchEnd(List<ToolCall> calls, int start, int limit) {
            String previous = failingTool;
            int streak = consecutiveFailures;
            for (int i = start; i < calls.size(); i++) {
                String name = calls.get(i).name();
                streak = name.equals(previous) ? streak + 1 : 1;
                if (streak >= limit) return i + 1;
                previous = name;
            }
            return calls.size();
        }

        void checkLimit(int limit) {
            if (consecutiveFailures >= limit)
                throw new AgentException("TOOL_FAILURE_LIMIT", "Consecutive tool failures reached the limit");
        }
    }
    public AgentRuntime(ModelPort model,ToolDispatcher tools,RuntimeHarness harness,PromptCatalog prompts,
            com.tianmu.agent.runtime.spi.ResponseDelivery delivery,com.tianmu.agent.runtime.spi.TaskExecutionPolicy taskPolicy,
            com.tianmu.agent.runtime.spi.CompletionEvaluator completion) {
        this(model,tools,harness,prompts,delivery,taskPolicy,completion,ArtifactAuthority.NONE);
    }
    @org.springframework.beans.factory.annotation.Autowired
    public AgentRuntime(ModelPort model,ToolDispatcher tools,RuntimeHarness harness,PromptCatalog prompts,
            com.tianmu.agent.runtime.spi.ResponseDelivery delivery,com.tianmu.agent.runtime.spi.TaskExecutionPolicy taskPolicy,
            com.tianmu.agent.runtime.spi.CompletionEvaluator completion,ArtifactAuthority artifacts) {
        this.model=model;this.tools=tools;this.harness=harness;this.delivery=delivery;this.taskPolicy=taskPolicy;this.completion=completion;
        this.artifacts=artifacts;
        this.finalizeDirective=prompts.text("harness.finalize");
    }
    public void execute(RunState run) {
        try { harness.execute(run, () -> loop(run)); }
        catch (AgentException e) { run.fail(e.code()); }
        catch (Exception e) {
            log.error("run_id={} failed type={}", run.id, e.getClass().getSimpleName());
            run.fail("INTERNAL_ERROR");
        }
    }
    private void loop(RunState run) {
        if (!run.start()) return;
        String input = harness.stage(run, "agent.input", null, null, Map.of(),
                () -> harness.transform(run, TransformPoint.INPUT, run.message));
        harness.stage(run, "agent.route", HookPoint.PRE_ROUTE, null, Map.of(), () -> true);
        runLoop(run, input);
    }
    void runPrepared(RunState run, com.tianmu.agent.core.TaskTypes.PreparedTask task) {
        if (run.task() != task) throw new IllegalStateException("Prepared task must be bound before execution");
        runLoop(run, task.query());
    }
    /** The host exposes only this tool before task assembly; no loop/model turn is needed. */
    void clarifyPrepared(RunState run, String question) {
        if (run.task() != null || run.snapshot().route() != Route.CLARIFY)
            throw new AgentException("INVALID_OPERATION_STATE", "No pending preparation clarification");
        var allowed = tools.definitions(run).stream().filter(t -> t.name().equals(tools.clarificationCall(question).name())).toList();
        var context = new ModelContext(run.query(), run.businessDate, run.owner, Set.of(), List.of(), allowed,
                0, false, "", run.preparedRequest(), null, run.memory());
        executeSingle(run, context, tools.clarificationCall(question), new Progress(), false)
                .ifPresent(result -> settle(run, AgentLoop.Proposal.fromTools(List.of(result))));
    }
    private void runLoop(RunState run, String message) {
        List<String> available = tools.definitions(run).stream()
                .map(ToolDefinition::name).toList();
        Map<String, Object> start = new HashMap<>();
        start.put("agent.max_turns", maxTurns(run));
        start.put("agent.available_tools", available.stream().limit(32).toList());
        start.put("agent.available_tool_count", available.size());
        if (run.modelOr(model).modelName() != null) start.put("model.name", run.modelOr(model).modelName());
        harness.marker(run, SpanType.AGENT_START, start);
        boolean returned = false;
        try { loop.run(new HostedLoop(run, message)); returned = true; }
        finally {
            Map<String, Object> end = new HashMap<>();
            end.put("agent.total_turns", run.snapshot().steps());
            end.put("agent.reached_turn_limit", run.snapshot().steps() >= maxTurns(run));
            end.put("agent.outcome", !returned ? "ERROR" : run.snapshot().status().name());
            TraceUsage usage = io.opentelemetry.context.Context.current().get(TraceUsage.KEY);
            if (usage != null) end.putAll(usage.totals());
            harness.marker(run, SpanType.AGENT_END, end);
        }
    }
    public static com.tianmu.agent.runtime.spi.CompletionEvaluator.Input completionInput(RunState run, ArtifactAuthority artifacts) {
        return completionInput(run, null, null, StopReason.ANSWER, artifacts);
    }
    private static com.tianmu.agent.runtime.spi.CompletionEvaluator.Input completionInput(RunState run, Answer answer,
            String question, StopReason reason, ArtifactAuthority artifacts) {
        var recorded = run.execution().snapshot();
        var task = run.task();
        return new com.tianmu.agent.runtime.spi.CompletionEvaluator.Input(task, recorded.exchanges(), artifacts.verify(task, recorded.exchanges()),
                answer, question, reason, run.execution().evidence().snapshot(),
                run.executionPolicy()==null?null:com.tianmu.agent.core.CallPolicy.of(run.executionPolicy().context()));
    }
    public boolean canCompleteWithoutModel(RunState run) {
        return completion.evaluate(completionInput(run, artifacts)) instanceof com.tianmu.agent.runtime.spi.CompletionEvaluator.Deliver;
    }
    private final class HostedLoop implements AgentLoop.Host {
        private final RunState run;
        private final String message;
        private final Progress progress = new Progress();

        private HostedLoop(RunState run, String message) {
            this.run = run;
            this.message = message;
        }

        @Override
        public boolean settle(AgentLoop.Proposal proposal) {
            return AgentRuntime.this.settle(run, proposal);
        }

        @Override
        public AgentLoop.TurnBudget begin() {
            run.emit("PROGRESS", Map.of("stage", "harness"));
            int limit = harness.policy(run).consecutiveToolFailures();
            for (var exchange : run.execution().exchanges()) {
                progress.record(exchange.call(), exchange.result());
                progress.checkLimit(limit);
            }
            int maximum = maxTurns(run);
            return new AgentLoop.TurnBudget(run.snapshot().steps(), maximum);
        }

        @Override
        public boolean inTurn(int remaining, Predicate<AgentLoop.Turn> advance) {
            run.checkpoint();
            run.nextStep();
            return harness.stage(run, "agent.loop", null, null, Map.of(), () -> {
                var context = context(run, message, remaining, false);
                return advance.test(new AgentLoop.Turn() {
                    @Override
                    public Decision requestModel() {
                        if (run.snapshot().steps() == 1 && context.exchanges().isEmpty() && run.execution().activeSkills().isEmpty()) {
                            var initial = taskPolicy.initialTool(policyInput(run));
                            if (initial.isPresent() && context.availableTools().stream().anyMatch(tool -> tool.name().equals(initial.get().name())))
                                return Decision.tool(initial.get().name(), initial.get().arguments());
                        }
                        var policy = run.executionPolicy();
                        var calls = policy==null ? null : com.tianmu.agent.core.CallPolicy.of(policy.context());
                        if (calls!=null && calls.skill()!=com.tianmu.agent.core.AdaptivePolicy.Dynamic.OFF
                                && run.snapshot().steps()==1 && context.exchanges().isEmpty()) {
                            for (var authority:contextAuthorities) authority.verify(run);
                            var proposal=taskPolicy.initialSkill(context,policy.business().resources());
                            boolean use=proposal.isPresent() && calls.skill()==com.tianmu.agent.core.AdaptivePolicy.Dynamic.ENFORCE;
                            TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of(
                                    "plan.skill_candidate",proposal.isPresent(),"plan.skill_action",use?"HOST":"MODEL"));
                            if (use) {
                                var call=proposal.orElseThrow();
                                return Decision.tool(call.name(),call.arguments());
                            }
                        }
                        var decision = decide(run, context);
                        run.checkpoint();
                        return decision;
                    }

                    @Override
                    public boolean executeTools(List<ToolCall> calls, Predicate<List<ToolResult>> settle) {
                        if (calls.size() > 1) return executeBatch(run, context, calls, progress, settle);
                        return executeSingle(run, context, calls.get(0), progress, true)
                                .map(result -> settle.test(List.of(result))).orElse(false);
                    }

                    @Override
                    public boolean executeClarification(String question, Predicate<List<ToolResult>> settle) {
                        return executeTools(List.of(tools.clarificationCall(question)), settle);
                    }
                });
            });
        }

        @Override
        public void finishAtLimit() {
            if (!harness.policy(run).finalizeEnabled() || run.execution().evidence().isEmpty()) {
                run.fail("STEP_LIMIT");
                return;
            }
            finalizeWithoutTools(run, message);
        }
    }
    private int maxTurns(RunState run){
        return run.executionPolicy()==null?taskPolicy.maxTurns(policyInput(run),harness.policy(run).maxTurns()):run.executionPolicy().foreground().effectiveTurns();
    }
    private com.tianmu.agent.runtime.spi.TaskExecutionPolicy.Input policyInput(RunState run){return new com.tianmu.agent.runtime.spi.TaskExecutionPolicy.Input(run.task(),run.modelCallLimit(),run.execution().evidence().snapshot(),run.execution().artifactEvidence(),run.executionPolicy());}
    private ModelContext context(RunState run, String message, int remaining, boolean finalizing) {
        var recorded = run.execution().snapshot();
        return harness.stage(run, "agent.context", null, null, Map.of("context.observation_count", recorded.exchanges().size()),
                () -> {
                    var input = policyInput(run);
                    var activeSkills = run.execution().activeSkills();
                    var available = tools.definitions(run).stream()
                            .filter(tool -> finalizing || taskPolicy.presentTool(input, activeSkills, tool.name())).toList();
                    var context = harness.transform(run, TransformPoint.CONTEXT, new ModelContext(message,
                            run.businessDate, run.owner, recorded.skills(), recorded.observations(),
                            finalizing ? List.of() : available, remaining, finalizing,
                            finalizing ? finalizeDirective : "", run.preparedRequest(), run.task(), run.memory(), recorded.exchanges(),
                            taskPolicy.project(input)));
                    var capabilities = tools.capabilities(run, finalizing ? available : context.availableTools());
                    if (!finalizing) capabilities = new CapabilityDirectory(capabilities.publicTools(),
                            capabilities.skills().stream().filter(skill -> taskPolicy.presentSkill(input, activeSkills, skill.name())).toList());
                    var policy = run.executionPolicy();
                    if (!finalizing && (policy == null || ExecutionPolicySnapshot.Context.usesStableToolOrder(policy.context().projectionVersion())))
                        capabilities = run.execution().orderTools(context.availableTools(), capabilities);
                    var requestContext = context.withCapabilities(capabilities);
                    var instructions = taskPolicy.modelInstructions(requestContext);
                    var adaptive=policy==null?null:policy.context().adaptive();
                    var performance=adaptive==null || adaptive.response()==null?null:adaptive.response().performance();
                    if(performance!=null && performance.sufficiency()!=com.tianmu.agent.core.AdaptivePolicy.Dynamic.OFF
                            && !finalizing && instructions.toolChoice()==ModelInstructions.ToolChoice.AUTO
                            && taskPolicy.clarificationOnly(requestContext.withInstructions(instructions),performance)){
                        var name=tools.clarificationCall("").name();
                        return requestContext.restrictTo(name,instructions.withParallelToolCalls(false).withReasoning(performance.followup()));
                    }
                    boolean allowBatch = !finalizing && (run.preparedRequest()==null || !run.preparedRequest().light()) && instructions.toolChoice() == ModelInstructions.ToolChoice.AUTO
                            && tools.supportsBatchProposals(requestContext.availableTools());
                    return requestContext.withInstructions(instructions.withParallelToolCalls(allowBatch));
                });
    }
    private Decision decide(RunState run, ModelContext context) {
        for(var authority:contextAuthorities)authority.verify(run);
        return harness.stage(run, context.finalizing() ? "agent.model.finalize" : "agent.model", HookPoint.PRE_MODEL, HookPoint.POST_MODEL,
                Map.of("run.finalizing", context.finalizing(), "loop.step", run.snapshot().steps(),
                        "agent.available_tools", context.availableTools().stream().map(ToolDefinition::name).limit(32).toList()), () -> {
            TraceDetails.capture("input", context, "MODEL_CONTEXT");
            TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(), Map.of("model.name", run.modelOr(model).modelName() == null ? "unspecified" : run.modelOr(model).modelName(),
                    "model.streaming", run.modelOr(model).streamsText(), "model.first_token_state", run.modelOr(model).streamsText()?"PENDING":"NOT_APPLICABLE"));
            var calls = run.executionPolicy() == null ? null :
                    com.tianmu.agent.core.CallPolicy.of(run.executionPolicy().context());
            var intent = calls == null ? com.tianmu.agent.core.CallIntent.PROTECTED : taskPolicy.callIntent(context);
            Decision raw = harness.modelCall(run, context.finalizing(), intent, control -> {
                var guarded=control.withDispatchBarrier(()->{control.dispatchBarrier().run();for(var authority:contextAuthorities)authority.verify(run);});
                if(contextAuthorities.stream().anyMatch(authority->!authority.permitsStreaming(run)))guarded=guarded.withTextOutput(text->{});
                guarded.beforeDispatch();
                return context.finalizing()?run.modelOr(model).finalizeWithoutTools(context,guarded):run.modelOr(model).decide(context,guarded);
            });
            if (raw == null || raw.kind() == null) throw new AgentException("INVALID_DECISION", "Missing model decision");
            return harness.transform(run, TransformPoint.MODEL_RESULT, raw);
        });
    }
    private boolean executeBatch(RunState run, ModelContext context, List<ToolCall> requested, Progress progress,
            Predicate<List<ToolResult>> settle) {
        return harness.stage(run,"agent.tool.batch",null,null,Map.of("tool.batch_count",requested.size()),()->{
            try { tools.checkBatch(requested,run); }
            catch(ToolDispatcher.BatchAdmissionRejected | ToolDispatcher.BatchInputRejected rejected) {
                // No hooks or handlers have run. Pair every native call before asking the model to replan.
                String group=requested.get(0).providerGroupId();
                if(group==null || group.isBlank() || requested.stream().anyMatch(c->c.providerCallId()==null || c.providerCallId().isBlank() || !group.equals(c.providerGroupId()))
                        || requested.stream().map(ToolCall::providerCallId).distinct().count()!=requested.size())
                    throw new AgentException("INVALID_DECISION","Invalid native batch identities");
                if(requested.stream().anyMatch(c->context.availableTools().stream().noneMatch(t->t.name().equals(c.name()))))
                    throw new AgentException("TOOL_NOT_AVAILABLE","Tool is outside the exposed set");
                run.checkpoint();
                // A member refusal already carries the member and the validation that decided it;
                // a whole-group refusal has no member and is never attributed to the first tool.
                com.tianmu.agent.tool.ToolArguments.Validation issues=null;
                String tool,phase,failureClass;
                if(rejected instanceof ToolDispatcher.BatchInputRejected member){
                    tool=member.tool();phase="BATCH";failureClass="BATCH_MEMBER_SCHEMA";issues=member.validation();
                }else{
                    tool=ToolDispatcher.BATCH_GROUP_TOOL;phase="BATCH_GROUP";failureClass="BATCH_GROUP";
                }
                toolRejected(new com.tianmu.agent.runtime.spi.ToolArgumentObserver.Rejection(
                        run.id.toString(), run.execution().exchanges().size(), tool, phase,
                        rejected.code(),
                        issues==null?java.util.List.of():com.tianmu.agent.tool.ToolArguments.diagnosticPaths(issues),
                        issues==null?java.util.List.of():issues.issues().stream().map(issue->issue.code().name()).toList(),
                        issues==null?0:issues.issues().size(), issues!=null && issues.truncated(),
                        failureClass, false));
                if(progress.argumentCorrections>=2) {
                    toolStopped(run.id.toString(),tool,phase,"TOOL_FAILURE_LIMIT",progress.argumentCorrections);
                    throw new AgentException("TOOL_FAILURE_LIMIT","Tool correction limit reached");
                }
                int correction = progress.argumentCorrections + 1;
                toolCorrected(run.id.toString(),tool,phase,correction);
                var feedbacks=new ArrayList<ToolResult>();
                for(var call:requested) {
                    var feedback=new ToolResult(call.name(),Map.of("error_code",rejected.code(),"retryable",true,
                            "batch_validation",Map.of("phase","BEFORE_HANDLER","handler_executed",false,
                                    "correction",correction,"hint",rejected.getMessage())),null);
                    feedbacks.add(harness.transform(run,TransformPoint.TOOL_RESULT,feedback));
                }
                run.checkpoint();
                for (int i = 0; i < requested.size(); i++) {
                    run.execution().observe(requested.get(i), feedbacks.get(i));
                    progress.record(requested.get(i), feedbacks.get(i));
                }
                for(var call:requested) {
                    run.emit("PROGRESS",Map.of("stage","tool_failed","tool",call.name(),"code",rejected.code()));
                }
                TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("tool.batch_rejected",true,"tool.argument_correction",correction,
                        "tool.error_code",rejected.code(),"tool.handler_executed",false));
                return false;
            }
            var calls=new ArrayList<ToolCall>();
            for(var original:requested){
                harness.toolHook(run,HookPoint.PRE_TOOL,Map.of("tool.name",original.name()));
                var actual=harness.transform(run,TransformPoint.TOOL_CALL,original);
                if(!Objects.equals(original.providerCallId(),actual.providerCallId()) || !Objects.equals(original.providerGroupId(),actual.providerGroupId()))throw new AgentException("INVALID_DECISION","Hook changed tool call identity");
                if(progress.successfulCalls.contains(new ToolCall(actual.name(),actual.arguments())))throw new AgentException("NO_PROGRESS","Repeated successful tool call");
                calls.add(actual);
            }
            for(var call:calls)if(context.availableTools().stream().noneMatch(tool->tool.name().equals(call.name())))throw new AgentException("TOOL_NOT_AVAILABLE","Transformed tool is outside the exposed set");
            tools.checkBatch(calls,run); // transforms must not bypass frozen admission or execution-mode checks
            boolean parallel=toolBatches!=null && toolBatches.accepts(calls,run,tools);
            TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("tool.execution_mode",parallel?"PARALLEL":"SERIAL"));
            if(batchLedger!=null)batchLedger.prepare(run,calls,parallel);
            String batchId=ToolBatchLedger.id(run);
            TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("tool.batch_id",batchId));
            int limit = harness.policy(run).consecutiveToolFailures();
            List<ToolResult> results = new ArrayList<>(calls.size());
            while (results.size() < calls.size()) {
                int start = results.size();
                if (progress.consecutiveFailures >= limit) {
                    // The native batch was already admitted. Pair its unstarted tail without
                    // running handlers, fabricating successes or incrementing the streak.
                    for (var call : calls.subList(start, calls.size())) {
                        var skipped = new ToolResult(call.name(), Map.of("error_code", "TOOL_FAILURE_LIMIT",
                                "retryable", false, "handler_executed", false), null);
                        recordResult(run, progress, call, skipped, results.size());
                        results.add(skipped);
                    }
                    break;
                }
                if (!parallel) {
                    var item = invokeTool(run, context, calls.get(start), progress, false, true);
                    recordResult(run, progress, item.call(), item.result(), start);
                    results.add(item.result());
                    continue;
                }
                int end = progress.dispatchEnd(calls, start, limit);
                for (var item : toolBatches.execute(run, calls.subList(start, end), tools, start)) {
                    var result = item.result();
                    if (!item.success()) result = withAttempt(result, progress.nextAttempt(item.call().name()));
                    result = harness.transform(run, TransformPoint.TOOL_RESULT, result);
                    item.branch().validate(result);
                    if (item.success()) item.branch().commit(result);
                    harness.toolHook(run, HookPoint.POST_TOOL, Map.of("tool.name", item.call().name(), "tool.success", item.success()));
                    recordResult(run, progress, item.call(), result, results.size());
                    results.add(result);
                }
            }
            progress.checkLimit(limit);
            return settle.test(List.copyOf(results));
        });
    }

    private static ToolResult withAttempt(ToolResult result, int attempt) {
        var data = new HashMap<>(result.data());
        data.put("attempt", attempt);
        return result.withData(data);
    }

    private void recordResult(RunState run, Progress progress, ToolCall call, ToolResult result, int index) {
        boolean success = !result.data().containsKey("error_code");
        if (index >= 0 && batchLedger != null) batchLedger.complete(run, index, result, success);
        run.execution().observe(call, result);
        progress.record(call, result);

        var event = new HashMap<String, Object>();
        event.put("stage", success ? "tool_completed" : "tool_failed");
        event.put("tool", call.name());
        if (!success) {
            event.put("code", result.data().get("error_code"));
            if (result.data().containsKey("attempt")) event.put("attempt", result.data().get("attempt"));
            if (Boolean.FALSE.equals(result.data().get("handler_executed"))) event.put("handler_executed", false);
        }
        if (index >= 0) {
            event.put("batch_id", ToolBatchLedger.id(run));
            event.put("call_id", Objects.requireNonNullElse(call.providerCallId(), "native-" + index));
            event.put("call_index", index);
        }
        run.emit("PROGRESS", event);
    }

    private Optional<ToolResult> executeSingle(RunState run, ModelContext context, ToolCall call, Progress progress,
                                               boolean allowCorrection) {
        var item = invokeTool(run, context, call, progress, allowCorrection, false);
        recordResult(run, progress, item.call(), item.result(), -1);
        if (item.result().data().containsKey("error_code") && item.result().terminalClarification() == null) {
            progress.checkLimit(harness.policy(run).consecutiveToolFailures());
            return Optional.empty();
        }
        return Optional.of(item.result());
    }

    private ToolExchange invokeTool(RunState run, ModelContext context, ToolCall call, Progress progress,
                                    boolean allowCorrection, boolean prepared) {
        if (call == null) throw new AgentException("INVALID_DECISION", "Missing tool call");
        if (context.availableTools().stream().noneMatch(tool -> tool.name().equals(call.name())))
            throw new AgentException("TOOL_NOT_AVAILABLE", "Tool is not exposed in the current model context");
        String name = call.name();
        run.emit("PROGRESS", Map.of("stage", "tool", "tool", name));
        ToolResult result;
        var executed = new java.util.concurrent.atomic.AtomicReference<ToolCall>(call);
        try {
            int attempt = progress.nextAttempt(name);
            result = harness.stage(run, "agent.tool", prepared?null:HookPoint.PRE_TOOL, HookPoint.POST_TOOL,
                    Map.of("tool.name", name, "execution.attempt", attempt, "execution.retry_count", attempt - 1), () -> {
                TraceDetails.input(call);
                ToolCall actual = prepared?call:harness.transform(run, TransformPoint.TOOL_CALL, call);
                if (context.availableTools().stream().noneMatch(tool -> tool.name().equals(actual.name())))
                    throw new AgentException("TOOL_NOT_AVAILABLE", "Transformed tool is outside the exposed set");
                executed.set(actual);
                var adaptive=com.tianmu.agent.core.AdaptivePolicy.of(run.executionPolicy());
                var perf=adaptive==null || adaptive.response()==null?null:adaptive.response().performance();
                boolean alreadyCovered=!prepared && perf!=null
                        && perf.sufficiency()==com.tianmu.agent.core.AdaptivePolicy.Dynamic.ENFORCE
                        && taskPolicy.coveredRead(context,actual);
                if (alreadyCovered || progress.successfulCalls.contains(new ToolCall(actual.name(),actual.arguments()))) {
                    var question=taskPolicy.repeatedReadQuestion(context,actual);
                    if(prepared || question.isEmpty())throw new AgentException("NO_PROGRESS","Repeated successful tool call");
                    TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of(
                            "tool.handler_executed",false,"tool.error_code","NO_PROGRESS"));
                    var stopped=new ToolResult(actual.name(),Map.of("error_code","NO_PROGRESS","retryable",false),
                            null,null,null,question.get());
                    return harness.transform(run,TransformPoint.TOOL_RESULT,stopped);
                }
                ToolDispatcher.DispatchOutcome dispatched=allowCorrection?tools.dispatch(actual,run):new ToolDispatcher.Completed(tools.execute(actual,run));
                ToolResult raw;
                if(dispatched instanceof ToolDispatcher.ValidationRejected rejected) {
                    run.checkpoint();
                    int failure = progress.nextAttempt(actual.name());
                    if(progress.argumentCorrections>=2 || failure>=harness.policy(run).consecutiveToolFailures()) {
                        toolStopped(run.id.toString(),name,"","TOOL_FAILURE_LIMIT",progress.argumentCorrections);
                        throw new AgentException("TOOL_FAILURE_LIMIT","Tool argument correction limit reached");
                    }
                    int correction = progress.argumentCorrections + 1;
                    toolCorrected(run.id.toString(),name,"",correction);
                    TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("tool.validation_issue_count",rejected.validation().issues().size(),
                            "tool.argument_correction",correction));
                    raw=new ToolResult(actual.name(),Map.of("error_code","INVALID_ARGUMENTS","retryable",true,"attempt",failure,
                            "input_validation",Map.of("phase","BEFORE_HANDLER","handler_executed",false,
                                    "issues",rejected.validation().issues().stream().map(issue->Map.of("path",issue.path(),"code",issue.code().name(),"hint",issue.code().hint())).toList(),
                                    "issues_truncated",rejected.validation().truncated())),null);
                } else raw=((ToolDispatcher.Completed)dispatched).result();
                return harness.transform(run, TransformPoint.TOOL_RESULT, raw);
            });
        } catch (AgentException e) {
            run.checkpoint();
            if ("INVALID_ARGUMENTS".equals(e.code()))
                toolStopped(run.id.toString(), name, "", e.code(), progress.argumentCorrections);
            var feedback = ToolDispatcher.failureFeedback(executed.get().name(), e, prepared);
            int attempt = progress.nextAttempt(executed.get().name());
            if (!prepared && attempt >= harness.policy(run).consecutiveToolFailures())
                throw new AgentException("TOOL_FAILURE_LIMIT", "Consecutive tool failures reached the limit");
            result = harness.transform(run, TransformPoint.TOOL_RESULT, withAttempt(feedback, attempt));
        }
        return new ToolExchange(executed.get(), result);
    }
    private boolean settle(RunState run, AgentLoop.Proposal proposal) {
        return complete(run, proposal.answer(), proposal.clarification(), proposal.reason(), null);
    }
    private boolean complete(RunState run,Answer answer,String question,StopReason reason,TurnControl.Reservation reservation){
        run.checkpoint();
        var decision=completion.evaluate(completionInput(run, answer, question, reason, artifacts));
        if(decision instanceof com.tianmu.agent.runtime.spi.CompletionEvaluator.Deliver done){delivery.answer(run,done.draft(),reservation==null?delivery.reserve(run):reservation,done.reason());return true;}
        if(decision instanceof com.tianmu.agent.runtime.spi.CompletionEvaluator.Clarify clarify){delivery.clarification(run,clarify.question(),reservation==null?delivery.reserve(run):reservation);return true;}
        if(decision instanceof com.tianmu.agent.runtime.spi.CompletionEvaluator.Await waiting){run.waitFor(waiting.operation());return true;}
        if(decision instanceof com.tianmu.agent.runtime.spi.CompletionEvaluator.Reject rejected)throw new AgentException(rejected.code(),"Task completion requirements were not met");
        return false;
    }
    private void finalizeWithoutTools(RunState run, String message) {
        TurnControl.Reservation reservation = delivery.reserve(run);
        harness.stage(run, "agent.finalize", null, null, Map.of("run.finalizing", true), () -> {
            run.emit("PROGRESS", Map.of("stage", "finalizing"));
            ModelContext context = context(run, message, 0, true);
            Decision decision;
            try {
                decision = decide(run, context);
                if (decision.kind() == Kind.TOOL) throw new AgentException("FINALIZATION_TOOL_CALL", "Tools are disabled during finalization");
            } catch (AgentException e) {
                run.checkpoint();
                if (!Set.of("MODEL_CALL_TIMEOUT", "MODEL_ERROR", "INVALID_DECISION", "FINALIZATION_TOOL_CALL").contains(e.code())) throw e;
                if(!complete(run,EvidenceFallbackRenderer.render(run),null,StopReason.FINALIZED_ANSWER,reservation))throw new AgentException("INVALID_ANSWER","Finalization did not produce a terminal decision");
                return true;
            }
            if(!complete(run,decision.kind()==Kind.CLARIFY?null:decision.answer(),decision.kind()==Kind.CLARIFY?decision.clarification():null,StopReason.FINALIZED_ANSWER,reservation))throw new AgentException("INVALID_ANSWER","Finalization did not produce a terminal decision");
            return true;
        });
    }
    /** Observation is optional and must never replace the tool error being reported. */
    private void toolRejected(com.tianmu.agent.runtime.spi.ToolArgumentObserver.Rejection rejection) {
        var observer = argumentObserver != null ? argumentObserver
                : com.tianmu.agent.runtime.spi.ToolArgumentObserver.installed();
        if (observer == null) return;
        try { observer.rejected(rejection); } catch (RuntimeException ignored) { }
    }
    private void toolCorrected(String runId, String tool, String phase, int correction) {
        var observer = argumentObserver != null ? argumentObserver
                : com.tianmu.agent.runtime.spi.ToolArgumentObserver.installed();
        if (observer == null) return;
        try { observer.corrected(runId, tool, phase, correction); } catch (RuntimeException ignored) { }
    }
    private void toolStopped(String runId, String tool, String phase, String code, int corrections) {
        var observer = argumentObserver != null ? argumentObserver
                : com.tianmu.agent.runtime.spi.ToolArgumentObserver.installed();
        if (observer == null) return;
        try { observer.stopped(runId, tool, phase, code, corrections); } catch (RuntimeException ignored) { }
    }
}
