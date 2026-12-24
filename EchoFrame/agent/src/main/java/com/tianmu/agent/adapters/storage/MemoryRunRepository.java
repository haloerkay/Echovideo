package com.tianmu.agent.adapters.storage;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.application.ClarificationInputs;
import com.tianmu.agent.application.RequestMessages;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.store.*;
import com.tianmu.agent.runtime.events.InMemoryRunEventStore;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import java.time.*;
import java.util.*;

/** Explicitly ephemeral development mode; durable mode never falls back to this adapter. */
@Component
@ConditionalOnProperty(name="agent.storage.mode", havingValue="memory", matchIfMissing=true)
public final class MemoryRunRepository implements RunRepository, ReportStore, ConversationStore {
    @org.springframework.beans.factory.annotation.Autowired(required=false) private com.tianmu.agent.config.ExecutionPolicyFactory policyFactory;
    private volatile Clock businessClock;
    public void businessClock(Clock value){businessClock=Objects.requireNonNull(value);}
    private final Map<UUID, RunState> runs = new HashMap<>();
    private final Map<String, UUID> keys = new HashMap<>();
    private final Map<UUID, RequestContext> contexts = new HashMap<>();
    private final Set<UUID> resumedClarifications = new HashSet<>();
    private final Map<UUID,UUID> replyOrigins = new HashMap<>();
    private record FocusAt(long turn, MemoryTypes.Focus value) {}
    private final Map<UUID,FocusAt> focuses = new HashMap<>();
    private record Report(UUID runId, byte[] html,String evidenceId,Instant createdAt) {}
    private final Map<String, Report> reports = new HashMap<>();
    public synchronized Created create(String message, AccessScope owner, UUID session, String key, UUID reply, RequestContext context) {return create(message,owner,session,key,reply,context,null);}
    public synchronized Created create(String message, AccessScope owner, UUID session, String key, UUID reply, RequestContext context, com.tianmu.agent.model.RuntimeModelCatalog.Choice model) {
        String query = RequestMessages.execution(message, context);
        runs.values().removeIf(r -> r.createdAt.isBefore(Instant.now().minusSeconds(3600)) && AgentTypes.terminal(r.snapshot().status()));
        keys.values().removeIf(id -> !runs.containsKey(id));
        contexts.keySet().removeIf(id -> !runs.containsKey(id));
        resumedClarifications.retainAll(runs.keySet());
        replyOrigins.keySet().retainAll(runs.keySet());
        focuses.keySet().removeIf(sid -> runs.values().stream().noneMatch(r->r.sessionId.equals(sid)));
        reports.values().removeIf(report -> !runs.containsKey(report.runId()));
        if (runs.size() >= 200) throw new AgentException("CAPACITY_EXCEEDED", "Ephemeral run capacity reached");
        String identity = owner.tenantId() + ":" + owner.userId() + ":" + key;
        if (key != null && keys.containsKey(identity)) {
            RunState existing = load(keys.get(identity), owner);
            if (!Objects.equals(existing.modelChoice()==null?null:existing.modelChoice().id(),model==null?null:model.id()) || !existing.message.equals(message) || !Objects.equals(contexts.get(existing.id), context) || !Objects.equals(replyOrigins.get(existing.id),reply) || session != null && !session.equals(existing.sessionId))
                throw new AgentException("IDEMPOTENCY_CONFLICT", "Idempotency key has a different request");
            return new Created(existing, false);
        }
        if (reply != null && session == null) throw new AgentException("INVALID_REQUEST", "sessionId is required with replyToRunId");
        if (session != null) {
            UUID requested = session;
            if (runs.values().stream().noneMatch(r -> r.sessionId.equals(requested) && r.owner.tenantId().equals(owner.tenantId()) && r.owner.userId().equals(owner.userId())))
                throw new AgentException("SESSION_NOT_FOUND", "Session not found");
        } else session = UUID.randomUUID();
        RequestContext executionContext=context;
        if(reply!=null){
            var origin=load(reply,owner);
            if(!origin.sessionId.equals(session) || origin.snapshot().status()!=Status.NEEDS_INPUT || resumedClarifications.contains(reply))
                throw new AgentException("CLARIFICATION_CONFLICT","Clarification does not belong to this session or was already resumed");
            var selection=com.tianmu.agent.application.ResourceSelection.chosenCandidate(origin.snapshot(),message);
            if(!ClarificationInputs.isReport(origin.query())
                    && !ClarificationInputs.isFeedbackAnalysis(origin.query())
                    && !ClarificationInputs.isVideoClarification(origin.snapshot())
                    && !ClarificationInputs.isBoundaryClarification(origin.snapshot())
                    && selection.isEmpty())
                throw new AgentException("STORAGE_REQUIRED","This clarification requires persistent storage");
            var originPage=selection.isPresent()?null:origin.pageContext();
            if(originPage!=null && context!=null && !originPage.videoId().equals(context.videoId()))
                throw new AgentException("CLARIFICATION_CONFLICT","Current page changed while answering a pending clarification");
            if(executionContext==null)executionContext=originPage;
            if(selection.isPresent()){
                var chosen=selection.get();
                if(!owner.videoIds().contains(chosen.videoId()))throw new AgentException("FORBIDDEN","Video outside report scope");
                query=ClarificationInputs.combineSelection(origin.query(),message,origin.businessDate,origin.businessAcceptedAt(),chosen);
                executionContext=null;
            } else query=ClarificationInputs.combine(RequestMessages.forParsing(origin.query(),originPage),message,origin.businessDate,origin.businessAcceptedAt());
        }
        UUID finalSession = session;
        runs.values().stream().filter(r -> r.sessionId.equals(finalSession) && !AgentTypes.terminal(r.snapshot().status()))
                .forEach(r -> r.cancel(StopReason.SUPERSEDED));
        long turn = runs.values().stream().filter(r -> r.sessionId.equals(finalSession)).count() + 1;
        Instant now = Instant.now();
        var clock = businessClock;
        RunState run = new RunState(UUID.randomUUID(), session, turn, owner, message, query, now, now.plusSeconds(30),
                RunBackend.MEMORY, new InMemoryRunEventStore(), new InMemoryEvidenceStore(), false, clock==null?now:clock.instant());
        run.pageContext(executionContext);run.modelChoice(model);run.initializePolicy(policyFactory==null?null:policyFactory.capture(now,model,session));
        run.emit("PROGRESS", Map.of("stage", "queued", "run_id", run.id.toString()));
        runs.put(run.id, run); if (context != null) contexts.put(run.id, context); if (key != null) keys.put(identity, run.id);
        if(reply!=null){resumedClarifications.add(reply);replyOrigins.put(run.id,reply);}
        return new Created(run, true);
    }
    @Override public synchronized Set<Long> resourcesForRun(UUID id, AccessScope caller) {
        RunState run = runs.get(id);
        if (run == null || !run.owner.tenantId().equals(caller.tenantId()) || !run.owner.userId().equals(caller.userId()))
            throw new AgentException("RUN_NOT_FOUND", "Run not found");
        return run.owner.readableVideoIds();
    }
    @Override public synchronized Optional<String> reportClarificationTitle(UUID id,UUID session,AccessScope caller,String reply) {
        var origin=load(id,caller);
        if(!origin.sessionId.equals(session) || origin.snapshot().status()!=Status.NEEDS_INPUT || origin.pageContext()!=null
                || origin.createdAt.isBefore(Instant.now().minusSeconds(3600)))return Optional.empty();
        return ClarificationInputs.reportTitle(origin.query(),reply);
    }
    @Override public synchronized Optional<Long> reportClarificationVideo(UUID id,UUID session,AccessScope caller,String reply){
        var origin=load(id,caller);
        var snapshot=origin.snapshot();
        if(!origin.sessionId.equals(session) || snapshot.status()!=Status.NEEDS_INPUT || resumedClarifications.contains(id)
                || origin.createdAt.isBefore(Instant.now().minusSeconds(3600)))return Optional.empty();
        return com.tianmu.agent.application.ResourceSelection.chosenCandidate(snapshot,reply)
                .map(com.tianmu.agent.application.ResourceSelection.Choice::videoId);
    }
    @Override public synchronized Set<Long> resourcesForSession(UUID session, AccessScope caller, long before) {
        boolean exists = runs.values().stream().anyMatch(r -> r.sessionId.equals(session) && r.owner.tenantId().equals(caller.tenantId()) && r.owner.userId().equals(caller.userId()));
        if (!exists) throw new AgentException("SESSION_NOT_FOUND", "Session not found");
        Set<Long> result = new HashSet<>();
        runs.values().stream().filter(r -> r.sessionId.equals(session) && r.owner.tenantId().equals(caller.tenantId()) && r.owner.userId().equals(caller.userId()) && r.turnSeq < before)
            .sorted(Comparator.comparingLong((RunState r) -> r.turnSeq).reversed()).limit(50).forEach(r -> result.addAll(r.owner.readableVideoIds()));
        return Set.copyOf(result);
    }
    public synchronized RunState load(UUID id, AccessScope caller) {
        RunState run = runs.get(id);
        if (run == null || !run.owner.tenantId().equals(caller.tenantId()) || !run.owner.userId().equals(caller.userId()))
            throw new AgentException("RUN_NOT_FOUND", "Run not found");
        if (!caller.covers(run.owner)) throw new AgentException("FORBIDDEN", "Historical scope is no longer accessible");
        return run;
    }
    private List<MemoryTypes.Message> history(UUID session, AccessScope owner, long beforeTurn) {
        List<MemoryTypes.Message> result = new ArrayList<>();
        runs.values().stream().filter(r -> r.sessionId.equals(session) && r.turnSeq < beforeTurn
                && r.owner.tenantId().equals(owner.tenantId()) && r.owner.userId().equals(owner.userId()))
                .sorted(Comparator.comparingLong(r -> r.turnSeq)).forEach(r -> {
                    var snapshot = r.snapshot();
                    result.add(new MemoryTypes.Message(UUID.nameUUIDFromBytes((r.id+":user").getBytes(java.nio.charset.StandardCharsets.UTF_8)),r.id,r.turnSeq*2-1,"user",r.message,r.createdAt));
                    String answer = snapshot.answer() != null ? snapshot.answer().modelText() : snapshot.clarification();
                    if (answer != null) result.add(new MemoryTypes.Message(UUID.nameUUIDFromBytes((r.id+":assistant").getBytes(java.nio.charset.StandardCharsets.UTF_8)),r.id,r.turnSeq*2,"assistant",
                            owner.covers(r.owner) ? answer : "[先前视频结果当前无权限，已隐藏]",r.createdAt));
                });
        return result;
    }
    @Override public synchronized MemoryTypes.View memory(RunState run) {
        var focus = focuses.get(run.sessionId);
        var policy=com.tianmu.agent.core.AdaptivePolicy.of(run.executionPolicy());
        var builder=new com.tianmu.agent.application.MemoryBuilder();
        var messages=history(run.sessionId,run.owner,run.turnSeq);
        if(policy!=null && policy.enforced())return builder.scoped(run.turnSeq,messages,
                focus!=null && focus.turn()<run.turnSeq?focus.value():null,run.pageContext());
        return builder.build(run.turnSeq,messages)
                .withContext(run.pageContext(),focus != null && focus.turn()<run.turnSeq ? focus.value() : null);
    }
    @Override public synchronized void focus(RunState run, MemoryTypes.Focus value) {
        var old = focuses.get(run.sessionId);
        if (old == null || old.turn() <= run.turnSeq) focuses.put(run.sessionId,new FocusAt(run.turnSeq,value));
    }
    @Override public synchronized List<MemoryTypes.Message> messages(UUID session, AccessScope owner, long before) {
        if (before < 1) throw new AgentException("INVALID_CURSOR","Invalid history cursor");
        if (runs.values().stream().noneMatch(r -> r.sessionId.equals(session) && r.owner.tenantId().equals(owner.tenantId()) && r.owner.userId().equals(owner.userId())))
            throw new AgentException("SESSION_NOT_FOUND","Session not found");
        var all = history(session,owner,Long.MAX_VALUE).stream().filter(m -> m.sequence()<before).toList();
        return all.subList(Math.max(0,all.size()-MESSAGE_PAGE_SIZE),all.size());
    }
    @Override public synchronized com.tianmu.agent.core.DanmakuTypes.ReportRef saveReport(UUID runId, AccessScope owner, String evidenceId, byte[] html) {
        return saveReport(runId,owner,evidenceId,html,false);
    }
    @Override public synchronized com.tianmu.agent.core.DanmakuTypes.ReportRef reuseOrSaveReport(UUID runId, AccessScope owner, String evidenceId, byte[] html) {
        return saveReport(runId,owner,evidenceId,html,true);
    }
    private com.tianmu.agent.core.DanmakuTypes.ReportRef saveReport(UUID runId, AccessScope owner, String evidenceId, byte[] html, boolean reuse) {
        RunState run = load(runId, owner); run.checkpoint();
        Evidence evidence = run.execution().evidence().get(evidenceId);
        if (evidence == null || evidence.analysis() == null && evidence.videoContent() == null && evidence.feedback()==null || !evidence.owner().equals(owner) || !evidence.runId().equals(runId) || html.length > com.tianmu.agent.runtime.store.ReportStore.MAX_REPORT_BYTES)
            throw new AgentException("INVALID_EVIDENCE", "Invalid report");
        if (AgentTypes.terminal(run.snapshot().status())) throw new AgentException("RUN_TERMINATED", "Task is terminal");
        if (reuse) {
            var existing = reports.entrySet().stream().filter(entry -> entry.getValue().runId().equals(runId)
                    && entry.getValue().evidenceId().equals(evidenceId))
                    .max(Comparator.<Map.Entry<String,Report>,Instant>comparing(entry -> entry.getValue().createdAt()).thenComparing(Map.Entry::getKey));
            if (existing.isPresent()) return ReportStore.reference(runId, existing.get().getKey());
        }
        if (reports.values().stream().filter(r -> r.runId().equals(runId)).count() >= 2) throw new AgentException("CAPACITY_EXCEEDED", "Report limit reached");
        String id = "rp_" + UUID.randomUUID(); reports.put(id, new Report(runId, html.clone(),evidenceId,Instant.now()));
        return ReportStore.reference(runId,id);
    }
    @Override public synchronized byte[] report(UUID runId, AccessScope caller, String artifactId) {
        load(runId, caller); Report report = reports.get(artifactId);
        if (report == null || !report.runId().equals(runId)) throw new AgentException("RESULT_NOT_FOUND", "Report not found");
        return report.html().clone();
    }
    @Override public synchronized com.tianmu.agent.runtime.store.ReportStore.Description describeReport(UUID runId,AccessScope caller,String artifact){
        load(runId,caller);var value=reports.get(artifact);
        if(value==null || !value.runId().equals(runId))throw new AgentException("RESULT_NOT_FOUND","Report not found");
        return new com.tianmu.agent.runtime.store.ReportStore.Description(value.evidenceId(),value.createdAt(),"STORED_REPORT_SOURCE");
    }
}
