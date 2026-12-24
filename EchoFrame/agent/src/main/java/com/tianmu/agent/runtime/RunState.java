package com.tianmu.agent.runtime;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.PreparedTask;
import com.tianmu.agent.core.StopReason;
import com.tianmu.agent.runtime.control.*;
import com.tianmu.agent.runtime.events.*;
import com.tianmu.agent.runtime.store.*;
import com.tianmu.agent.core.MemoryTypes;
import java.time.*;
import java.util.*;
import java.util.function.Consumer;

/** Task state and terminal arbitration. Execution data, event storage and transport are separate. */
public class RunState implements EvidenceContext {
    private com.tianmu.agent.model.RuntimeModelCatalog.Selection selectedModel;
    private com.tianmu.agent.model.RuntimeModelCatalog.Choice modelChoice;
    private void verifyChoice(com.tianmu.agent.model.RuntimeModelCatalog.Choice value) {
        verifyChoice(value,executionPolicy);
    }
    private void verifyChoice(com.tianmu.agent.model.RuntimeModelCatalog.Choice value,com.tianmu.agent.core.ExecutionPolicySnapshot policy) {
        if(policy==null)return;
        var fixed=policy.model();
        if("host-default".equals(fixed.id())?value!=null:value==null || !fixed.id().equals(value.id()) || !fixed.name().equals(value.model()) || !fixed.revision().equals(value.revision()))
            throw new AgentException("MODEL_REVISION_UNAVAILABLE","Model does not match the accepted execution policy");
    }
    public synchronized void modelChoice(com.tianmu.agent.model.RuntimeModelCatalog.Choice value){verifyChoice(value);modelChoice=value;}
    public synchronized com.tianmu.agent.model.RuntimeModelCatalog.Choice modelChoice(){return modelChoice;}
    public synchronized boolean modelBound(){return selectedModel!=null;}
    public synchronized void selectModel(com.tianmu.agent.model.RuntimeModelCatalog.Selection selection) {
        if(selectedModel!=null)throw new IllegalStateException("Model already selected");if(modelChoice!=null && (selection==null || !modelChoice.equals(selection.choice())))throw new com.tianmu.agent.core.AgentException("MODEL_REVISION_UNAVAILABLE","Pinned model configuration is no longer available");
        verifyChoice(selection==null?null:selection.choice());selectedModel=selection;if(selection!=null)modelChoice=selection.choice();
        if(selection!=null)emit("MODEL_SELECTED",selection.choice());
    }
    public synchronized com.tianmu.agent.model.ModelPort modelOr(com.tianmu.agent.model.ModelPort fallback){if(modelChoice!=null && selectedModel==null)throw new com.tianmu.agent.core.AgentException("MODEL_REVISION_UNAVAILABLE","Pinned model must be restored before execution");return selectedModel==null?fallback:selectedModel.model();}
    public final UUID id;
    public final UUID sessionId;
    public final long turnSeq;
    private final String executionQuery;
    private final RunBackend backend;
    private MemoryTypes.View memory = MemoryTypes.View.empty();
    private boolean memoryPacketReady;
    private boolean memoryBoundaryReady;
    public synchronized boolean memoryPacketReady(){return memoryPacketReady;}
    public synchronized void memoryPacketReady(boolean value){memoryPacketReady=value;}
    public synchronized boolean memoryBoundaryReady(){return memoryBoundaryReady;}
    public synchronized void memoryBoundaryReady(boolean value){memoryBoundaryReady=value;}
    private volatile Runnable memoryGuard=()->{};
    private volatile Runnable memoryBarrier=()->{};
    private volatile Runnable projectionBarrier=()->{};
    public void projectionBarrier(Runnable guard){projectionBarrier=Objects.requireNonNull(guard);}
    public void memoryGuard(Runnable guard){memoryGuard=Objects.requireNonNull(guard);memoryBarrier=guard;}
    public void memoryGuard(Runnable guard,Runnable barrier){memoryGuard=Objects.requireNonNull(guard);memoryBarrier=Objects.requireNonNull(barrier);}
    public void verifyMemory(){memoryBarrier.run();projectionBarrier.run();}
    private com.tianmu.agent.core.RequestContext pageContext;
    private Snapshot restored;
    public final AccessScope owner;
    public final String message;
    public final Instant createdAt;
    public final LocalDate businessDate;
    private final Instant businessAcceptedAt;
    private final ExecutionState execution;
    private final RunEventStore events;
    private volatile Status status = Status.QUEUED;
    private com.tianmu.agent.core.PendingOperation.Continuation continuation;
    private com.tianmu.agent.core.PendingOperation operation;
    private int steps, modelCalls, preparationCalls, externalModelCalls, backgroundModelCalls, modelCallLimit = 16;
    private StopReason stopReason;
    private Result prepared;
    private PreparedTask task;
    private com.tianmu.agent.core.ExecutionPolicySnapshot executionPolicy;
    public synchronized com.tianmu.agent.core.ExecutionPolicySnapshot executionPolicy(){return executionPolicy;}
    public synchronized void initializePolicy(com.tianmu.agent.core.ExecutionPolicySnapshot value){
        if(value==null)return;
        if(status!=Status.QUEUED || executionPolicy!=null || controlBound || task!=null)throw new IllegalStateException("Policy capture is only allowed at new run creation");
        value.verify();verifyChoice(modelChoice,value);if(!createdAt.equals(value.acceptedAt()))throw new IllegalArgumentException("Policy accepted time mismatch");
        executionPolicy=value;deadline=value.initialDeadline();persistedControl=true;modelCallLimit=value.foreground().maxCalls();
        modelBudget=new ModelBudget(value.foreground().tokenLimit(),value.foreground().tokenReservation());
    }
    private String traceId;
    private final TurnControl turnControl = new TurnControl();
    private final CancellationToken cancellation = new CancellationToken();
    private volatile Instant deadline;
    private boolean controlBound;
    private ModelBudget modelBudget = new ModelBudget(0, 8192);
    private boolean persistedControl;
    private Answer answer;
    private String clarification, errorCode;
    private final List<Consumer<Snapshot>> terminalObservers = new ArrayList<>();
    // Process-local stop intent. Durable status/events remain unchanged until commit succeeds.
    private record PendingTerminal(Snapshot snapshot, String event, Object data, Object done) {}
    private PendingTerminal pendingTerminal;
    private Instant terminalRetryAt = Instant.MIN;
    private int terminalCommitFailures;
    private volatile boolean discarded;

    public RunState(AccessScope owner, String message) { this(owner, message, Clock.systemUTC()); }
    public RunState(AccessScope owner, String message, Clock clock) {
        this(UUID.randomUUID(), UUID.randomUUID(), 1, owner, message, message, clock.instant(),
                clock.instant().plusSeconds(30), RunBackend.MEMORY, new InMemoryRunEventStore(), new InMemoryEvidenceStore(), false);
        emit("PROGRESS", Map.of("run_id", id.toString(), "stage", "queued"));
    }
    public RunState(UUID id, UUID sessionId, long turnSeq, AccessScope owner, String message, String query,
                    Instant created, Instant deadline, RunBackend backend, RunEventStore events, EvidenceStore evidence, boolean restored) {
        this(id, sessionId, turnSeq, owner, message, query, created, deadline, backend, events, evidence, restored, created);
    }
    public RunState(UUID id, UUID sessionId, long turnSeq, AccessScope owner, String message, String query,
                    Instant created, Instant deadline, RunBackend backend, RunEventStore events, EvidenceStore evidence,
                    boolean restored, Instant businessAcceptedAt) {
        this.id = id; this.sessionId = sessionId; this.turnSeq = turnSeq; this.owner = owner; this.message = message;
        this.executionQuery = query; this.createdAt = created; this.deadline = deadline; this.backend = backend;
        this.businessAcceptedAt = Objects.requireNonNull(businessAcceptedAt);
        this.businessDate = businessAcceptedAt.atZone(ZoneId.of("Asia/Shanghai")).toLocalDate();
        this.events = events; this.execution = new ExecutionState(evidence); this.persistedControl = restored;
    }
    public synchronized void bindPersistedControl(int limit) { persistedControl = true; modelCallLimit = limit; }
    public String query() { return executionQuery; }
    public synchronized void pageContext(com.tianmu.agent.core.RequestContext value) {
        if (pageContext != null && !pageContext.equals(value)) throw new IllegalStateException("Page context already bound");
        pageContext = value;
    }
    public synchronized com.tianmu.agent.core.RequestContext pageContext() { return pageContext; }
    public synchronized void memory(MemoryTypes.View value) { memory = Objects.requireNonNull(value); }
    public synchronized MemoryTypes.View memory() { return memory; }
    public synchronized void restore(Snapshot value) {
        var policy=value.executionPolicy();
        if(policy==null && value.task()!=null && value.task().policyHash()!=null)throw new AgentException("POLICY_SNAPSHOT_INVALID","Versioned task has no policy");
        if(policy!=null){policy.verify();verifyChoice(modelChoice,policy);
            if(!policy.acceptedAt().equals(createdAt)
                    || value.task()!=null && (!Objects.equals(value.task().policyHash(),policy.contentHash()) || !value.task().deadline().equals(policy.effectiveDeadline())
                        || value.task().maxModelCalls()!=policy.foreground().maxCalls() || !value.task().resourceVersions().equals(policy.business().resources())))
                throw new AgentException("POLICY_SNAPSHOT_INVALID","Stored task and policy disagree");
            deadline=policy.effectiveDeadline();
            if(executionPolicy==null)modelBudget=new ModelBudget(policy.foreground().tokenLimit(),policy.foreground().tokenReservation());
        }
        restored = value; status = value.status(); steps = value.steps(); answer = value.answer(); clarification = value.clarification();
        errorCode = value.errorCode(); stopReason = value.stopReason(); modelCalls = value.modelCalls(); preparationCalls = value.preparationCalls();
        backgroundModelCalls = value.backgroundModelCalls();
        externalModelCalls = Math.max(0, value.totalModelCalls() - modelCalls - preparationCalls - backgroundModelCalls);
        traceId = value.traceId(); task = value.task();
        operation=value.operation();executionPolicy=value.executionPolicy();
        if (task != null) modelCallLimit = task.maxModelCalls();
    }
    public void adoptTerminal(Snapshot value) {
        if (!com.tianmu.agent.core.AgentTypes.terminal(value.status())) return;
        List<Consumer<Snapshot>> observers;
        synchronized (this) {
            if (com.tianmu.agent.core.AgentTypes.terminal(status)) return;
            restore(value); pendingTerminal = null; turnControl.interrupt(value.stopReason()); observers = List.copyOf(terminalObservers); terminalObservers.clear();
        }
        cancellation.cancel(value.stopReason()); observers.forEach(observer -> notifyObserver(observer, value));
    }
    public ExecutionState execution() { return execution; }
    public UUID runId() { return id; }
    public AccessScope scope() { return owner; }
    public LocalDate businessDate() { return businessDate; }
    public Instant businessAcceptedAt() { return businessAcceptedAt; }
    public EvidenceStore evidenceStore() { return execution.evidence(); }
    public RunEventStore events() { return events; }
    public synchronized Snapshot snapshot() {
        if (restored != null && com.tianmu.agent.core.AgentTypes.terminal(status)) return restored;
        return new Snapshot(id, status, createdAt, steps, answer, clarification, errorCode, traceId, stopReason, modelCalls,
                prepared == null ? restored==null?null:restored.route() : prepared.route(), prepared == null || prepared.faq() == null ? restored==null?null:restored.faqId() : prepared.faq().id(),
                prepared == null || prepared.faq() == null ? restored==null?null:restored.faqVersion() : prepared.faq().version(), prepared == null ? restored==null?null:restored.preparation() : prepared.request(), task,
                preparationCalls, preparationCalls + modelCalls + externalModelCalls + backgroundModelCalls, sessionId, turnSeq, operation, backgroundModelCalls,executionPolicy);
    }
    public synchronized com.tianmu.agent.core.PendingOperation.Continuation continuation(){return continuation;}
    public synchronized void restoreContinuation(com.tianmu.agent.core.PendingOperation.Continuation value){
        if(value==null)return;
        if(status!=Status.WAITING_OPERATION || !value.operation().equals(operation))throw new IllegalArgumentException("Invalid durable continuation");
        if(!Objects.equals(value.policyHash(),executionPolicy==null?null:executionPolicy.contentHash()))throw new com.tianmu.agent.core.AgentException("POLICY_SNAPSHOT_INVALID","Continuation policy mismatch");
        if(executionPolicy!=null && (value.budget().limit()!=executionPolicy.foreground().tokenLimit() || value.budget().reservation()!=executionPolicy.foreground().tokenReservation()))throw new com.tianmu.agent.core.AgentException("POLICY_SNAPSHOT_INVALID","Continuation budget mismatch");
        execution.restore(value);continuation=value;memory=value.memory();modelBudget=new ModelBudget(value.budget());
    }
    public synchronized void executionWindow(Duration timeout){
        checkpoint();if(executionPolicy!=null)throw new IllegalStateException("Versioned policy must bind task and window atomically");if(task!=null || prepared==null || timeout.compareTo(Duration.ofHours(6))>0 || timeout.isNegative())throw new IllegalStateException("Execution window must be fixed before task assembly");
        deadline=createdAt.plus(timeout);backend.save(this);
    }
    public synchronized void waitFor(com.tianmu.agent.core.PendingOperation pending){
        checkpoint();if(status!=Status.RUNNING || pending.deadline().isAfter(deadline))throw new IllegalStateException("Invalid operation wait");
        var recorded = execution.snapshot();
        if (recorded.exchanges().stream().noneMatch(exchange -> pending.equals(exchange.result().pending())))
            throw new IllegalStateException("Operation wait requires a recorded tool call");
        var span=io.opentelemetry.api.trace.Span.current().getSpanContext();
        String traceParent=span.isValid()?"00-"+span.getTraceId()+"-"+span.getSpanId()+"-"+span.getTraceFlags().asHex():null;
        var frame = new com.tianmu.agent.core.PendingOperation.Continuation(pending,recorded.skills(),recorded.exchanges(),memory.withPersistent(List.of()).withCompaction(List.of()),modelBudget.snapshot(),traceParent,executionPolicy==null?null:executionPolicy.contentHash(),recorded.toolOrder());
        operation=pending;continuation=frame;
        status=Status.WAITING_OPERATION;
        try{backend.save(this);}catch(RuntimeException failure){status=Status.RUNNING;operation=null;continuation=null;throw failure;}
        emit("PROGRESS",Map.of("stage","waiting_operation","operation_id",pending.id().toString()));
    }
    public synchronized boolean completeOperation(com.tianmu.agent.core.PendingOperation expected,ToolResult result){
        return completeOperations(expected,java.util.List.of(result));
    }
    public synchronized boolean completeOperations(com.tianmu.agent.core.PendingOperation expected,java.util.List<ToolResult> results){
        checkpoint();if(status!=Status.WAITING_OPERATION || !expected.equals(operation))return false;
        var saved=continuation;
        var beforeCompletion=execution.snapshot();
        execution.completeOperations(expected,results);status=Status.RUNNING;operation=null;continuation=null;
        try{backend.save(this);}catch(RuntimeException failure){
            status=Status.WAITING_OPERATION;operation=expected;continuation=saved;execution.rollbackOperation(beforeCompletion);throw failure;
        }
        return true;
    }
    public synchronized void prepared(Result result) { checkpoint(); prepared = Objects.requireNonNull(result); backend.save(this); }
    public synchronized PreparedRequest preparedRequest() { return prepared == null ? restored == null ? null : restored.preparation() : prepared.request(); }
    public synchronized void bindPreparedTask(PreparedTask value,com.tianmu.agent.core.ExecutionPolicySnapshot policy) {
        checkpoint();policy.verify();
        if(executionPolicy==null || task!=null || !policy.acceptedAt().equals(createdAt) || !policy.initialDeadline().equals(executionPolicy.initialDeadline())
                || !executionPolicy.finalized(policy.effectiveDeadline(),policy.windowReason(),policy.foreground().effectiveTurns(),executionPolicy.business().resources()).equals(policy)
                || !value.runId().equals(id) || !value.scope().equals(owner) || !value.businessDate().equals(businessDate)
                || !value.deadline().equals(policy.effectiveDeadline()) || value.maxModelCalls()!=modelCallLimit || !Objects.equals(value.policyHash(),policy.contentHash()))throw new IllegalStateException("Invalid atomic task policy binding");
        var oldPolicy=executionPolicy;var oldDeadline=deadline;
        executionPolicy=policy;deadline=policy.effectiveDeadline();task=value;
        try{backend.save(this);}catch(RuntimeException failure){executionPolicy=oldPolicy;deadline=oldDeadline;task=null;throw failure;}
    }
    public synchronized void task(PreparedTask value) {
        if(executionPolicy!=null)throw new IllegalStateException("Versioned policy requires atomic task binding");
        checkpoint();
        if (task != null || !value.runId().equals(id) || !value.scope().equals(owner) || !value.businessDate().equals(businessDate)
                || !value.deadline().equals(deadline) || value.maxModelCalls() != modelCallLimit) throw new IllegalStateException("Invalid prepared task binding");
        task = value; backend.save(this);
    }
    public synchronized PreparedTask task() { return task; }
    public synchronized void traceId(String value) {
        if (traceId != null && !traceId.equals(value)) throw new IllegalStateException("Trace is already bound");
        if (value.equals(traceId)) return;
        traceId = value; backend.save(this);
    }
    public CancellationToken cancellation() { return cancellation; }
    public Instant deadline() { return deadline; }
    public CallControl callControl() { return callControl(deadline, cancellation); }
    public CallControl callControl(Instant until, CancellationToken token) { return new CallControl(until, token, modelBudget, this::externalModelCallStarted).withDispatchBarrier(this::verifyMemory).withContextPolicy(executionPolicy==null?null:executionPolicy.context()); }
    public synchronized ModelBudget modelBudget() { return modelBudget; }
    public synchronized void configureBudget(LoopPolicy policy) { if (!controlBound && continuation==null) modelBudget = new ModelBudget(policy.maxTokens(), policy.tokenReservation()); }
    public synchronized boolean bindControl(Duration timeout) {
        return bindControl(timeout, 16);
    }
    public synchronized boolean bindControl(Duration timeout, int callLimit) {
        if (controlBound) return false;
        controlBound = true;
        if (!persistedControl) { deadline = createdAt.plus(timeout); modelCallLimit = callLimit; backend.save(this); }
        return true;
    }
    public synchronized int modelCallLimit() { return modelCallLimit; }
    public void modelCallStarted() { checkpoint(); synchronized (this) { reserveModelCall(); modelCalls++; backend.save(this); } }
    public void preparationCallStarted() { checkpoint(); synchronized (this) { reserveModelCall(); preparationCalls++; backend.save(this); } }
    /** Reconcile the durable analysis ledger; repeated scheduler ticks cannot double-count.
     * Analysis admission remains governed by its own persisted budget. */
    public synchronized void backgroundModelCalls(int calls) {
        if(calls<0)throw new IllegalArgumentException("Invalid background call count");
        if(calls<=backgroundModelCalls || com.tianmu.agent.core.AgentTypes.terminal(status))return;
        int previous=backgroundModelCalls;backgroundModelCalls=calls;
        try{backend.save(this);}catch(RuntimeException failure){backgroundModelCalls=previous;throw failure;}
    }
    public void externalModelCallStarted() { checkpoint(); synchronized (this) { reserveModelCall(); externalModelCalls++; backend.save(this); } }
    private void reserveModelCall() {
        cancellation.checkpoint();
        if (pendingTerminal != null || discarded || com.tianmu.agent.core.AgentTypes.terminal(status))
            throw new AgentException("RUN_TERMINATED", "Execution has already stopped");
        if (modelCalls + preparationCalls + externalModelCalls >= modelCallLimit) throw new AgentException("MODEL_CALL_BUDGET_EXCEEDED", "Request model-call budget exhausted");
    }
    public TurnControl.Reservation reserveFinalResponse() { return turnControl.reserve(); }
    public void onTerminal(Consumer<Snapshot> observer) {
        Snapshot completed;
        synchronized (this) {
            if (!com.tianmu.agent.core.AgentTypes.terminal(status)) { terminalObservers.add(observer); return; }
            completed = snapshot();
        }
        notifyObserver(observer, completed);
    }
    public synchronized boolean start() {
        if (status != Status.QUEUED || pendingTerminal != null || discarded || turnControl.state().phase() == TurnControl.Phase.COMMITTED) return false;
        status = Status.RUNNING; restored = null; backend.save(this); emit("PROGRESS", Map.of("stage", "running")); return true;
    }
    public void checkpoint() {
        cancellation.checkpoint();
        backend.checkpoint(this);
        memoryGuard.run();
        cancellation.checkpoint();
        if (!Instant.now().isBefore(deadline)) { timeout(); cancellation.checkpoint(); }
        if (turnControl.state().phase() == TurnControl.Phase.COMMITTED)
            throw new AgentException("RUN_TERMINATED", "Run already reached a terminal decision");
    }
    public synchronized void nextStep() { steps++; backend.save(this); }
    public void emit(String type, Object data) { events.append(type, data); }
    public void succeed(Answer value) { succeed(reserveFinalResponse(), value, StopReason.ANSWER); }
    public boolean succeed(TurnControl.Reservation reservation, Answer value, StopReason reason) {
        return publish(reservation, Status.SUCCEEDED, value, null, null, reason);
    }
    public void clarify(String text) { clarify(reserveFinalResponse(), text); }
    public boolean clarify(TurnControl.Reservation reservation, String text) {
        return publish(reservation, Status.NEEDS_INPUT, null, text, null, StopReason.CLARIFICATION);
    }
    public void fail(String code) { failWithMessage(code,null); }
    public void failWithMessage(String code,String message) {
        StopReason reason = switch (code) {
            case "DEADLINE_EXCEEDED" -> StopReason.DEADLINE_EXCEEDED;
            case "TOOL_FAILURE_LIMIT" -> StopReason.TOOL_FAILURE_LIMIT;
            case "STEP_LIMIT" -> StopReason.STEP_LIMIT;
            case "MODEL_CALL_BUDGET_EXCEEDED" -> StopReason.MODEL_CALL_BUDGET_EXCEEDED;
            case "MODEL_TOKEN_BUDGET_EXCEEDED" -> StopReason.MODEL_TOKEN_BUDGET_EXCEEDED;
            case "NO_PROGRESS" -> StopReason.NO_PROGRESS;
            default -> StopReason.ERROR;
        };
        stop(Status.FAILED,code,reason,message);
    }
    public void timeout() { fail("DEADLINE_EXCEEDED"); }
    /** Watchdog-only fast path: no aggregate monitor, storage, terminal observers or public DONE. */
    public boolean signalTimeout() {
        if (com.tianmu.agent.core.AgentTypes.terminal(status) || discarded
                || !turnControl.interrupt(StopReason.DEADLINE_EXCEEDED)) return false;
        cancellation.cancel(StopReason.DEADLINE_EXCEEDED);
        return true;
    }
    public void cancel() { cancel(StopReason.USER_CANCELLED); }
    public void cancel(StopReason reason) {
        if (!Set.of(StopReason.USER_CANCELLED, StopReason.SUPERSEDED, StopReason.SHUTDOWN).contains(reason))
            throw new IllegalArgumentException("Invalid cancellation reason");
        publish(null, Status.CANCELLED, null, null, null, reason);
    }
    private boolean publish(TurnControl.Reservation reservation, Status target, Answer value, String text, String code, StopReason reason) {
        if (target == Status.FAILED || target == Status.CANCELLED) return stop(target, code, reason, null);
        List<Consumer<Snapshot>> observers; Snapshot completed; boolean won;
        synchronized (this) {
            if (com.tianmu.agent.core.AgentTypes.terminal(status)) return false;
            if (target == Status.SUCCEEDED || target == Status.NEEDS_INPUT) {
                var current = turnControl.state();
                if (reservation == null || current.phase() != TurnControl.Phase.RESERVED || !reservation.id().equals(current.reservation())) return false;
            }
            Object data = switch (target) {
                case SUCCEEDED -> value;
                case NEEDS_INPUT -> Map.of("message", text);
                case FAILED -> Map.of("code", code);
                case CANCELLED -> Map.of("reason", reason.name().toLowerCase(Locale.ROOT));
                default -> throw new IllegalArgumentException("Not terminal");
            };
            String event = switch (target) {
                case SUCCEEDED -> "ANSWER"; case NEEDS_INPUT -> "CLARIFICATION"; case FAILED -> "ERROR"; case CANCELLED -> "ABORT";
                default -> throw new IllegalArgumentException("Not terminal");
            };
            Snapshot base = snapshot();
            Snapshot proposed = new Snapshot(id, target, createdAt, steps, value, text, code, base.traceId(), reason, modelCalls,
                    base.route(), base.faqId(), base.faqVersion(), base.preparation(), task, preparationCalls, modelCalls + preparationCalls + externalModelCalls + backgroundModelCalls, sessionId, turnSeq, null, backgroundModelCalls,executionPolicy);
            // No terminal status or DONE is exposed before this durable transaction succeeds.
            completed = backend.commit(this, proposed, event, data,
                    Map.of("status", target.name(), "run_id", id.toString(), "stop_reason", reason.name()));
            won = completed.equals(proposed);
            restore(completed); turnControl.interrupt(completed.stopReason());
            observers = List.copyOf(terminalObservers); terminalObservers.clear();
        }
        if (completed.status() == Status.FAILED || completed.status() == Status.CANCELLED) cancellation.cancel(completed.stopReason());
        observers.forEach(observer -> notifyObserver(observer, completed));
        return won;
    }
    private boolean stop(Status target, String code, StopReason reason, String message) {
        if (!requestStop(target, code, reason, message)) return false;
        return commitPendingTerminal(Instant.now());
    }
    private boolean requestStop(Status target, String code, StopReason reason, String message) {
        synchronized (this) {
            if (com.tianmu.agent.core.AgentTypes.terminal(status) || pendingTerminal != null || discarded) return false;
            // A worker woken by watchdog cancellation must not replace the timeout with CANCELLED/SHUTDOWN.
            if (turnControl.state().reason() == StopReason.DEADLINE_EXCEEDED) {
                target = Status.FAILED; code = "DEADLINE_EXCEEDED"; reason = StopReason.DEADLINE_EXCEEDED; message = null;
            }
            Snapshot base = snapshot();
            Answer failureAnswer = message == null ? null : new Answer(message,List.of());
            Snapshot proposed = new Snapshot(id, target, createdAt, steps, failureAnswer, null, code, base.traceId(), reason, modelCalls,
                    base.route(), base.faqId(), base.faqVersion(), base.preparation(), task, preparationCalls,
                    modelCalls + preparationCalls + externalModelCalls + backgroundModelCalls, sessionId, turnSeq, null, backgroundModelCalls,executionPolicy);
            pendingTerminal = new PendingTerminal(proposed, target == Status.FAILED ? "ERROR" : "ABORT",
                    target == Status.FAILED ? Map.of("code", code) : Map.of("reason", reason.name().toLowerCase(Locale.ROOT)),
                    Map.of("status", target.name(), "run_id", id.toString(), "stop_reason", reason.name()));
            turnControl.interrupt(reason);
        }
        // Stop adapters before potentially slow/failing storage I/O. This is not a published terminal.
        cancellation.cancel(reason);
        return true;
    }
    public synchronized boolean terminalPending() {
        return !discarded && !com.tianmu.agent.core.AgentTypes.terminal(status)
                && (pendingTerminal != null || turnControl.state().reason() == StopReason.DEADLINE_EXCEEDED);
    }
    /** Due time also covers tasks whose worker/watchdog exited without committing any terminal. */
    public synchronized Instant terminalReconciliationAt() {
        return discarded || com.tianmu.agent.core.AgentTypes.terminal(status) ? Instant.MAX
                : pendingTerminal == null ? deadline : terminalRetryAt;
    }
    /** The authority has purged this run. Release local execution without inventing a durable terminal/event. */
    void discard() {
        synchronized (this) {
            discarded = true; pendingTerminal = null; terminalObservers.clear();
            turnControl.interrupt(StopReason.USER_CANCELLED);
        }
        cancellation.cancel(StopReason.USER_CANCELLED);
    }
    public void reconcileTerminal(Instant now) {
        prepareTerminalReconciliation(now);
        commitPendingTerminal(now);
    }
    void prepareTerminalReconciliation(Instant now) {
        boolean expired;
        synchronized (this) {
            if (now.isBefore(terminalReconciliationAt())) return;
            expired = pendingTerminal == null;
        }
        if (expired) requestStop(Status.FAILED, "DEADLINE_EXCEEDED", StopReason.DEADLINE_EXCEEDED, null);
    }
    synchronized void deferTerminalReconciliation(Instant now) {
        if (pendingTerminal == null || now.isBefore(terminalRetryAt)) return;
        terminalCommitFailures = Math.min(6, terminalCommitFailures + 1);
        Instant failedAt = Instant.now();
        terminalRetryAt = (now.isAfter(failedAt) ? now : failedAt)
                .plusSeconds(Math.min(30, 1L << (terminalCommitFailures - 1)));
    }
    private boolean commitPendingTerminal(Instant now) {
        Snapshot completed; List<Consumer<Snapshot>> observers; boolean won;
        synchronized (this) {
            if (pendingTerminal == null || com.tianmu.agent.core.AgentTypes.terminal(status) || now.isBefore(terminalRetryAt)) return false;
            PendingTerminal intent = pendingTerminal;
            try {
                completed = backend.commit(this, intent.snapshot(), intent.event(), intent.data(), intent.done());
            } catch (RuntimeException error) {
                // At most one intent per admitted run, no background replay of model/tool operations.
                deferTerminalReconciliation(now);
                throw error;
            }
            won = completed.equals(intent.snapshot());
            restore(completed); pendingTerminal = null; turnControl.interrupt(completed.stopReason());
            observers = List.copyOf(terminalObservers); terminalObservers.clear();
        }
        if (completed.status() == Status.FAILED || completed.status() == Status.CANCELLED) cancellation.cancel(completed.stopReason());
        observers.forEach(observer -> notifyObserver(observer, completed));
        return won;
    }
    private void notifyObserver(Consumer<Snapshot> observer, Snapshot completed) {
        try { observer.accept(completed); }
        catch (RuntimeException e) { org.slf4j.LoggerFactory.getLogger(RunState.class).warn("terminal_observer_failed run_id={} type={}", id, e.getClass().getSimpleName()); }
    }
}
