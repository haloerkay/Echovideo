package com.tianmu.agent.feedback;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import com.tianmu.agent.runtime.control.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;

/** Application workflow. The main agent never transports page history or chooses retry/lease policy. */
public final class FeedbackAnalysisService {
    private static final String QUICK_CHAT_REVISION="quick-compact-v4";
    private static final int QUICK_CHAT_MAX_KNOWN_TOPICS = 12;
    private static final int QUICK_CHAT_MAX_COMBINED_TOPICS = 15;
    private static final int SEARCH_TOP_DIRECT_LIMIT = 8;
    private static final int SEARCH_TOP_CONTEXT_LIMIT = 5;
    static final String QUICK_CHAT_OTHER_TITLE = "其他零散反馈";
    static final String UNCLASSIFIED_TOPIC_LABEL="(未归入主题)";
    private final com.tianmu.agent.feedback.FeedbackRuntimeProperties governance;
    private static final com.fasterxml.jackson.databind.ObjectMapper PRESENTATION=new com.fasterxml.jackson.databind.ObjectMapper().findAndRegisterModules().disable(com.fasterxml.jackson.databind.SerializationFeature.WRITE_DATES_AS_TIMESTAMPS);
    private final FeedbackJobStore store;private final FeedbackObjects objects;private final FeedbackSnapshotPort source;
    private final FeedbackModels models;private final FeedbackPolicy policy;private final FeedbackPlanner planner;
    private final FeedbackTopicDirectory directory;
    private FeedbackResultCache resultCache;
    public void resultCache(FeedbackResultCache cache){this.resultCache=Objects.requireNonNull(cache);}
    /** Business-date clock injection for the evaluation wiring (batch 3): ONLY the submit-time
     *  30-day rule reads it. Defaults to the system clock, so production behavior is unchanged.
     *  Execution deadlines and leases deliberately stay on the real clock and must not be frozen. */
    private Clock clock=Clock.systemUTC();
    public void clock(Clock value){this.clock=Objects.requireNonNull(value);}
    public Instant businessNow(){return clock.instant();}
    private final Map<UUID,Set<CancellationToken>> running=new ConcurrentHashMap<>();
    public int parallelism(){return policy.readParallelism();}
    public int dispatchSlots(FeedbackJobStore.Job job){return (pipeline(job.request()) || quickChat(job.request())) && job.phase()==Phase.ANALYZING && policy.readParallelism()>1 && store.completedRange(job.id(),0,0,1).size()==1?policy.readParallelism():1;}
    private record CacheKey(String tenant,String user,Request request,String snapshot,String model,String policy,VideoContent.Facts video){}
    private final com.github.benmanes.caffeine.cache.Cache<CacheKey,List<ResultNode>> completed=com.github.benmanes.caffeine.cache.Caffeine.newBuilder()
            .maximumSize(16).expireAfterWrite(Duration.ofHours(1)).build();
    private CacheKey cacheKey(FeedbackJobStore.Job j){return new CacheKey(j.owner().tenantId(),j.owner().userId(),j.request(),j.snapshot().contentHash(),j.model(),j.policyHash(),j.video());}
    public FeedbackAnalysisService(FeedbackJobStore store,FeedbackObjects objects,FeedbackSnapshotPort source,FeedbackModels models,FeedbackPolicy policy) { this(store, objects, source, models, policy, com.tianmu.agent.feedback.FeedbackRuntimeProperties.defaults()); }
    @org.springframework.beans.factory.annotation.Autowired
    public FeedbackAnalysisService(FeedbackJobStore store,FeedbackObjects objects,FeedbackSnapshotPort source,FeedbackModels models,FeedbackPolicy policy, com.tianmu.agent.feedback.FeedbackRuntimeProperties governance) { this.governance=governance;
        this.store=store;this.objects=objects;this.source=source;this.models=models;this.policy=policy;planner=new FeedbackPlanner(objects,policy);directory=new FeedbackTopicDirectory(store,objects,governance);
    }
    private String compressionRevision="disabled",fiveCompressionRevision="disabled",rerankCompressionRevision="disabled";
    private java.util.function.Function<UUID,Map<String,Object>> representativeMethod=id->{throw new AgentException("RESULT_NOT_FOUND","Representative method unavailable");};
    public void representativeMethodProvider(java.util.function.Function<UUID,Map<String,Object>> provider){representativeMethod=Objects.requireNonNull(provider);}
    public void fiveCompressionRevision(String revision){this.fiveCompressionRevision=Objects.requireNonNull(revision);}
    public void rerankCompressionRevision(String revision){this.rerankCompressionRevision=Objects.requireNonNull(revision);}
    public void compressionRevision(String revision){this.compressionRevision=Objects.requireNonNull(revision);}
    public void verifyProtocol(FeedbackJobStore.Job job){if(!job.model().equals(models.modelName()) || !job.policyHash().equals(policyHash(job.request())))throw new AgentException("RESOURCE_VERSION_MISMATCH","Feedback protocol changed");}
    public FeedbackJobStore.Job submit(UUID run,AccessScope owner,Request request,VideoContent.Facts video) {
        return submit(run,owner,request,video,Instant.now().plus(policy.timeout()));
    }
    public FeedbackJobStore.Job submit(UUID run,AccessScope owner,Request request,VideoContent.Facts video,Instant executionDeadline) {
        return submit(run,owner,request,video,executionDeadline,false);
    }
    FeedbackJobStore.Job submitPipelineScreening(UUID run,AccessScope owner,Request request,Instant deadline) {
        if (!FeedbackPreparationService.VERSION.equals(request.rulesVersion())) throw new AgentException("TASK_CONSTRAINT_VIOLATION","Source preparation required");
        return submit(run,owner,request,null,deadline,true);
    }
    private FeedbackJobStore.Job submit(UUID run,AccessScope owner,Request request,VideoContent.Facts video,Instant executionDeadline,boolean screening) {
        if(!owner.videoIds().contains(request.query().videoId()))throw new AgentException("FORBIDDEN","Video outside current authorization");
        if (FeedbackCompression.RANKED_COMMENTS_VERSION.equals(request.rulesVersion())
                && (!request.sources().equals(Set.of(Source.COMMENT)) || request.grounding()!=Grounding.FEEDBACK_ONLY))
            throw new AgentException("TASK_CONSTRAINT_VIOLATION","Ranking requires comments only");
        request.query().checkTime(clock.instant());source.authorize(owner,request.query().videoId());
        if (!screening && !FeedbackCompression.representativeVersion(request.rulesVersion()) || video != null) requireVideo(request,video);
        var now=Instant.now();var proposed=new FeedbackJobStore.Job(UUID.randomUUID(),run,owner,request,Phase.QUEUED,now,min(now.plus(policy.timeout()),executionDeadline),policy.maxTokens(),policy.maxModelCalls(),0,0,
                models.modelName(),policyHash(request),null,null,video,null,0,0);
        var job=store.create(proposed);
        if(!job.owner().tenantId().equals(owner.tenantId()) || !job.owner().userId().equals(owner.userId()) || !job.request().equals(request) || !Objects.equals(job.video(),video))throw new AgentException("TASK_CONSTRAINT_VIOLATION","An existing analysis has different frozen conditions");
        return job;
    }
    static void requireVideo(Request request, VideoContent.Facts video) {
        if(request.grounding()==Grounding.VIDEO_GROUNDED && (video==null || video.videoId()!=request.query().videoId()
                || request.videoStartMs()!=null && (video.startMs()!=request.videoStartMs() || video.endMs()!=request.videoEndMs())))
            throw new AgentException("INVALID_EVIDENCE","Read the required video evidence before starting analysis");
        if(request.grounding()==Grounding.FEEDBACK_ONLY && video!=null)throw new AgentException("TASK_CONSTRAINT_VIOLATION","Video was not selected");
    }
    public FeedbackJobStore.Job owned(UUID id,AccessScope caller) {
        var j=store.get(id);if(j==null || !j.owner().tenantId().equals(caller.tenantId()) || !j.owner().userId().equals(caller.userId()))throw new AgentException("RESULT_NOT_FOUND","Analysis not found");
        if(!caller.videoIds().contains(j.request().query().videoId()))throw new AgentException("FORBIDDEN","Analysis video outside current scope");
        source.authorize(caller,j.request().query().videoId());return j;
    }
    public FeedbackJobStore.Job forRun(UUID id){return store.forRun(id);}
    public FeedbackJobStore.Job forJob(UUID id){return store.get(id);}
    public SharedFeedbackSnapshot sharedSnapshots(){return new SharedFeedbackSnapshot(source,objects,policy);}
    boolean eligibleForReport(Unit unit) {
        return FeedbackTextQuality.exclusion(FeedbackTextQuality.normalized(unit.text()),unit.author(),reportCompression.minEffectiveChars())==null;
    }
    public void preparationFailed(UUID id,String code){
        var job=store.get(id);
        if(job!=null && Set.of("UNAUTHORIZED","AUTH_CONTEXT_EXPIRED","AUTHORIZATION_EXPIRED").contains(code))store.phase(id,job.version(),Phase.WAITING_AUTH);
        else store.fail(id,code);
    }
    public void initializePrepared(FeedbackJobStore.Job job,Snapshot snapshot,VideoContent.Facts video,List<Blob> inputs){
        if(!pipeline(job.request()))throw new AgentException("TASK_CONSTRAINT_VIOLATION","Prepared source contract required");
        requireVideo(job.request(),video);
        source.authorize(job.owner(),job.request().query().videoId());
        store.initialize(job.id(),job.version(),snapshot,video,inputs);
    }
    public void initializeCompressed(FeedbackJobStore.Job job,Snapshot snapshot,VideoContent.Facts video,List<Blob> inputs){
        if(!FeedbackCompression.representativeVersion(job.request().rulesVersion()))throw new AgentException("TASK_CONSTRAINT_VIOLATION","Representative contract required");
        source.authorize(job.owner(),job.request().query().videoId());store.initialize(job.id(),job.version(),snapshot,video,inputs);
    }
    private static boolean pipeline(Request r){return FeedbackPreparationService.VERSION.equals(r.rulesVersion()) || FeedbackCompression.representativeVersion(r.rulesVersion());}
    private static boolean quickChat(Request r){return FeedbackCompression.quickChatVersion(r.rulesVersion());}
    private static boolean reranked(Request r){return FeedbackCompression.RERANK_VERSION.equals(r.rulesVersion());}
    private String policyHash(Request r){
        if(reranked(r))return FeedbackObjects.sha((models.rerankConfirmationHash()+rerankCompressionRevision).getBytes(java.nio.charset.StandardCharsets.UTF_8));
        if(FeedbackCompression.representativeVersion(r.rulesVersion()))return FeedbackObjects.sha((models.pipelinePolicyHash()+(FeedbackCompression.FIVE_VERSION.equals(r.rulesVersion())?fiveCompressionRevision:compressionRevision)).getBytes(java.nio.charset.StandardCharsets.UTF_8));
        if(pipeline(r))return models.pipelinePolicyHash();
        if(quickChat(r))return FeedbackObjects.sha((models.policyHash()+"|"+r.rulesVersion()+"|"+QUICK_CHAT_REVISION).getBytes(java.nio.charset.StandardCharsets.UTF_8));
        return models.policyHash();
    }
    public List<FeedbackJobStore.Job> active(){return store.active(32);}
    public void cancel(UUID id){var active=running.get(id);if(active!=null)active.forEach(token->token.cancel(StopReason.USER_CANCELLED));store.cancel(id);directory.invalidate(id);}
    public void resume(UUID id,AccessScope caller){owned(id,caller);if(!store.reauthorize(id,caller))throw new AgentException("ANALYSIS_NOT_PAUSED","Analysis is not waiting for authorization");}
    public void advance(UUID id) {advance(id,null);}
    public void advance(UUID id,CancellationToken parent) { advance(id,parent,()->{}); }
    public Optional<AgentException> advance(UUID id,CancellationToken parent,Runnable accountAttempt) {
        var token=new CancellationToken();var entered=new java.util.concurrent.atomic.AtomicBoolean();
        running.compute(id,(key,active)->{if(active==null)active=ConcurrentHashMap.newKeySet();if(active.size()<policy.readParallelism()){active.add(token);entered.set(true);}return active;});if(!entered.get())return Optional.empty();
        // The callback only propagates the fast signal; durable cancellation stays on this worker.
        var registration=parent==null?null:parent.onCancel(()->token.cancel(parent.reason()));
        FeedbackJobStore.Work work=null;Input input=null;FeedbackResultCache.Lease reuseLease=null;FeedbackJobStore.Job observed=null;
        try {
            token.checkpoint();
            var j=store.get(id);observed=j;if(j==null || !MemoryFeedbackJobStore.active(j.phase()))return Optional.empty();
            if(!Instant.now().isBefore(j.deadline())){throw new AgentException("DEADLINE_EXCEEDED","Analysis deadline exceeded");}
            if(!j.model().equals(models.modelName()) || !j.policyHash().equals(policyHash(j.request()))){throw new AgentException("RESOURCE_VERSION_MISMATCH","Analysis resource version changed");}
            source.authorize(j.owner(),j.request().query().videoId());
            if(j.snapshot()==null) {
                if(pipeline(j.request()))return Optional.empty(); // Source tools own the shared snapshot and preparation barrier.
                var collector=planner.collector(id,j.request());
                var receipt=source.export(j.request(),j.owner(),new CallControl(min(j.deadline(),Instant.now().plusSeconds(governance.exportTimeoutSeconds())),token),rows->{token.checkpoint();collector.accept(rows);});
                var planned=collector.finish(receipt);token.checkpoint();
                if(store.initialize(id,j.version(),planned.snapshot(),j.video(),planned.inputs())){
                    var cached=completed.getIfPresent(cacheKey(store.get(id)));
                    if(cached!=null && cached.size()==planned.inputs().size())for(var result:cached){
                        token.checkpoint();var claim=store.claim(id,Instant.now(),Duration.ofSeconds(governance.snapshotLeaseSeconds()));if(claim==null)break;
                        var batch=objects.get(claim.input(),Input.class);
                        var proposals=result.topics().stream().map(t->new Proposal(topicKey(t),t.title(),t.observation(),t.recommendation(),t.members())).toList();
                        var verified=planner.validate(claim.id().toString(),batch,proposals);if(!store.complete(claim,objects.put(id,verified)))break;
                    }
                }
                return Optional.empty();
            }
            work=store.claim(id,Instant.now(),Duration.ofSeconds(policy.modelTimeout().toSeconds()+governance.modelLeaseMarginSeconds()),(pipeline(j.request()) || quickChat(j.request()))?policy.readParallelism():1);
            if(work!=null) {
                com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("analysis.work_id",work.id().toString(),"analysis.batch_ordinal",work.ordinal(),
                        "analysis.work_kind",work.kind().name(),"execution.attempt",work.attempts(),"execution.retry_count",Math.max(0,work.attempts()-1)));
                Input stored=objects.get(work.input(),Input.class);
                if(hasUnknownTopicCorrection(stored) && work.attempts()>Math.min(2,attemptCeiling(j))){
                    input=stored;
                    throw new AgentException("INVALID_ANALYSIS","The assignment correction attempt is exhausted");
                }
                if(reranked(j.request())){
                    input=stored;
                    if(work.kind()==WorkKind.MERGE){
                        writeConfirmedReport(j,work,stored,token,accountAttempt);
                    }
                    else confirmReranked(j,work,stored,token,accountAttempt);
                    return Optional.empty();
                }
                VideoContent.Facts batchVideo=null;
                if(stored.kind()==WorkKind.MERGE && !stored.groups().isEmpty())batchVideo=j.video();
                else if(stored.kind()==WorkKind.CLASSIFY){
                    if(quickChat(j.request())){
                        if(work.ordinal()==0 || stored.groups().stream().anyMatch(g->g.source()==Source.DANMAKU))batchVideo=compactVideo(j.video(),work.ordinal()==0);
                    }else if(!pipeline(j.request()) || FeedbackCompression.representativeVersion(j.request().rulesVersion()) || stored.groups().stream().anyMatch(g->g.source()==Source.DANMAKU)){
                        batchVideo=j.video();
                    }
                }
                List<KnownTopic> knownTopics = List.of();
                if (work.kind() == WorkKind.CLASSIFY) {
                    knownTopics = (pipeline(j.request()) || quickChat(j.request())) && policy.readParallelism() > 1
                            ? directory.seeded(work, token)
                            : directory.before(work, token);
                    if (quickChat(j.request())) {
                        knownTopics = selectQuickKnownTopics(knownTopics);
                    }
                }
                input=new Input(stored.kind(),stored.groups(),stored.kind()==WorkKind.CLASSIFY?List.of():stored.children(),batchVideo,stored.correction(),
                        knownTopics,stored.rerankDegraded(),stored.reportFocus().isBlank()?j.request().reportFocus():stored.reportFocus());
                com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),correctionAttributes(input));
                com.tianmu.agent.evaluation.admission.EvaluationFeeGate.beforeFeedbackAttempt(work.attempts());
                var claim=work;CallControl control=new CallControl(min(j.deadline(),Instant.now().plus(policy.modelTimeout())),token,new FeedbackBudget(store,work,governance.tokenReservation()),accountAttempt);
                List<Proposal> proposals=null;boolean cacheHit=false;
                String reuseKey=(pipeline(j.request()) || quickChat(j.request()) && input.kind()==WorkKind.CLASSIFY) && resultCache!=null?resultCache.key(j,input):null;
                if(reuseKey!=null && !j.request().forceReanalysis() && input.correction()==null){
                    reuseLease=resultCache.awaitOrLead(reuseKey,j,control);var cached=reuseLease.entry();
                    if(cached!=null)try{
                        var restored=FeedbackResultCache.restore(input,cached);planner.validate(work.id().toString(),input,restored);if(pipeline(j.request()))FeedbackNarrativePolicy.validate(input,restored);FeedbackRepresentativeReview.validate(input,restored);
                        proposals=restored;cacheHit=true;
                        try{var producer=store.get(cached.sourceJob());if(producer!=null && producer.owner().tenantId().equals(j.owner().tenantId()) && producer.owner().userId().equals(j.owner().userId()))com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("analysis.cache_source_job_model_calls",producer.modelCalls()));}catch(RuntimeException unavailable){/* Diagnostic lookup never changes an accepted cache hit. */}
                    }catch(AgentException rejected){resultCache.invalidate(reuseKey,j);throw new AgentException("INVALID_ANALYSIS","Cached analysis failed current evidence validation");}
                }
                com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("analysis.cache_hit",cacheHit,"analysis.force_reanalysis",j.request().forceReanalysis()));
                if(!cacheHit){
                if(input.kind()==WorkKind.MERGE && pipeline(j.request()) && input.children().size()==1 && input.groups().isEmpty()){
                    var child=input.children().get(0);
                    proposals=List.of(new Proposal("T1",child.title(),child.observation(),child.recommendation(),List.of(child.id())));
                }else if(input.kind()==WorkKind.MERGE && !pipeline(j.request())){
                    var leaves=new ArrayList<Topic>();
                    for(var batch:store.completedLevel(id,0))leaves.addAll(objects.get(batch.result(),ResultNode.class).topics());
                    if(!leaves.stream().map(Topic::id).toList().equals(input.children().stream().map(Topic::id).toList()))
                        throw new AgentException("STORAGE_CORRUPT","Aggregation references differ from accepted batch notes");
                    proposals=combine(leaves,quickChat(j.request())).stream().map(t->new Proposal(t.id(),t.title(),t.observation(),t.recommendation(),t.members())).toList();
                }
                else { var modelInput=input;var attrs=new HashMap<String,Object>(correctionAttributes(input));attrs.putAll(Map.of("analysis.job_id",id.toString(),"analysis.work_id",work.id().toString(),"analysis.batch_ordinal",work.ordinal(),"analysis.work_kind",work.kind().name(),"execution.attempt",work.attempts(),"execution.retry_count",Math.max(0,work.attempts()-1)));proposals=com.tianmu.agent.harness.trace.TraceModelCall.call("feedback.model",attrs,()->pipeline(j.request())?models.analyzePipeline(modelInput,control):models.analyze(modelInput,control)); }
                }
                token.checkpoint();source.authorize(j.owner(),j.request().query().videoId());var result=planner.validate(work.id().toString(),input,proposals);
                if(pipeline(j.request()))FeedbackNarrativePolicy.validate(input,proposals);
                FeedbackRepresentativeReview.validate(input,proposals);
                boolean accepted=store.complete(work,objects.put(id,result,control));
                if(input.correction()!=null)com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("correction.state",accepted?"ACCEPTED":"NOT_ACCEPTED"));
                if(accepted && !cacheHit && reuseKey!=null && proposals.stream().noneMatch(p->p.selection()!=null && "EXCLUDED".equals(p.selection().coherence())))resultCache.put(reuseKey,j,input,proposals,reuseLease);
                com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("analysis.result_accepted",accepted));return Optional.empty();
            }
            finishWithRecovery(j,token);
        } catch(FeedbackCorrectionException e) {
            com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("analysis.result_accepted",false,"analysis.validation_issue",e.correction().issue()));
            if(work!=null && input!=null && observed!=null && reranked(observed.request())
                    && (work.kind()==WorkKind.CLASSIFY || work.kind()==WorkKind.MERGE && FeedbackReportWriting.MISSING_TOPICS.equals(e.correction().issue()))){
                retryIncompleteReport(observed,work,input,token,e);
                return Optional.of(e);
            }
            boolean unknownTopic = FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC.equals(e.correction().issue())
                    || hasUnknownTopicCorrection(input);
            int ceiling = unknownTopic ? Math.min(2,attemptCeiling(observed)) : attemptCeiling(observed);
            boolean retried=false;
            if(token.cancelled())store.cancel(id);
            else {
                if(work!=null && input!=null && work.attempts()<ceiling){
                    Instant availableAt = retryAt(work);
                    if(!unknownTopic || availableAt.isBefore(observed.deadline()))
                        retried=store.retry(work,e.code(),availableAt,ceiling,
                                objects.put(id,new Input(input.kind(),input.groups(),input.children(),input.video(),nextCorrection(input,e.correction()),input.knownTopics(),input.rerankDegraded(),input.reportFocus(),input.videoTitle())));
                }
                if(!retried){
                    if(unknownTopic && work!=null)store.transitionClaim(work,Phase.FAILED,e.code());
                    else store.fail(id,e.code());
                }
            }
            com.tianmu.agent.evaluation.admission.EvaluationFeeGate.feedbackFailed(e.code(),diagnosticReason(e),diagnosticStage(work),retried);
            return Optional.of(e);
        } catch(AgentException e) {
            // The compensation decision is made ONCE here, at the boundary that knows the typed
            // cause and the durable job's remaining budget, and then used for the record, the
            // enqueue time, the attempt ceiling, the stop cause and the trace. In evaluation mode
            // the policy answers this same call; in production the same helper applies the
            // historical three-attempt rule.
            var fault=com.tianmu.agent.model.TransportFailure.faultOf(e);
            var dispatchCall=com.tianmu.agent.model.TransportFailure.callOf(e);
            var j=store.get(id);
            long remaining=j==null?-1:Math.max(0,Duration.between(Instant.now(),j.deadline()).toMillis());
            boolean rerankedJob=j!=null && reranked(j.request());
            boolean waitTimeout=fault!=null && fault.kind()==com.tianmu.agent.model.TransportFault.Kind.WAIT_TIMEOUT
                    || Set.of("MODEL_CALL_TIMEOUT","WAIT_TIMEOUT").contains(e.code());
            boolean quickChatJob=j!=null && quickChat(j.request());
            // Quick chat owns no report-level transient channel, yet its classification batches share
            // the same external 120s wait. Only a CLASSIFY batch that actually timed out may be sent
            // again, and only once; merge, 429, MODEL_ERROR and INVALID_ANALYSIS stay terminal here.
            boolean quickWaitTimeout=quickChatJob && work!=null && input!=null
                    && work.kind()==WorkKind.CLASSIFY && waitTimeout;
            boolean reportTransient=rerankedJob && work!=null && input!=null && (waitTimeout
                    || work.kind()==WorkKind.CLASSIFY && Set.of("MODEL_UNAVAILABLE","MODEL_ERROR").contains(e.code()));
            boolean boundedTransient=reportTransient || quickWaitTimeout;
            boolean correctionAttempt = hasUnknownTopicCorrection(input);
            int attemptCeiling=quickWaitTimeout || correctionAttempt?Math.min(2,attemptCeiling(j)):attemptCeiling(j);
            var plan=work!=null && (!correctionAttempt || work.attempts()<attemptCeiling) && (fault!=null && !boundedTransient
                    || boundedTransient && work.attempts()<attemptCeiling && remaining>0)
                    ? com.tianmu.agent.evaluation.admission.EvaluationFeeGate.planAnalysisRetry(
                            fault,dispatchCall,work.attempts(),attemptCeiling,remaining)
                    : null;
            Instant boundedRetryAt=boundedTransient && work.attempts()<attemptCeiling
                    ? (plan==null || fault==null || !plan.retryable()?retryAt(work):Instant.now().plusMillis(plan.delayMillis()))
                    : null;
            boolean boundedRetryAllowed=boundedRetryAt!=null && boundedRetryAt.isBefore(j.deadline()) && !token.cancelled()
                    && plan!=null && (plan.retryable() || waitTimeout && "NOT_RECOVERABLE_WAIT_TIMEOUT".equals(plan.reason()));
            boolean compensated=boundedTransient?boundedRetryAllowed:(plan!=null && plan.retryable());
            String diagnosticStopReason=boundedTransient
                    ? (work.attempts()>=attemptCeiling ? "ATTEMPTS_EXHAUSTED"
                            : plan!=null && !plan.retryable() && !(waitTimeout && "NOT_RECOVERABLE_WAIT_TIMEOUT".equals(plan.reason()))
                            ? plan.reason()
                            : !boundedRetryAllowed ? "RETRY_AFTER_BEYOND_WAIT_BUDGET" : diagnosticReason(e))
                    : (plan!=null && !plan.retryable()?plan.reason():diagnosticReason(e));
            if (work != null) com.tianmu.agent.evaluation.admission.EvaluationFeeGate.feedbackFailed(
                    e.code(),diagnosticStopReason,diagnosticStage(work),compensated);
            if (plan != null || quickWaitTimeout) com.tianmu.agent.harness.trace.TraceAttributes.apply(
                    io.opentelemetry.api.trace.Span.current(),Map.of(
                            "analysis.retry_allowed",compensated,
                            "analysis.retry_wait_ms",boundedRetryAllowed
                                    ? Math.max(0,Duration.between(Instant.now(),boundedRetryAt).toMillis())
                                    : plan==null?0L:plan.delayMillis(),
                            "analysis.retry_reason",boundedRetryAllowed && waitTimeout?"RECOVERABLE_WAIT_TIMEOUT":diagnosticStopReason,
                            "analysis.retry_ceiling",boundedTransient?attemptCeiling:plan.maxAttempts(),
                            "analysis.deadline_remaining_ms",remaining));
            if(rerankedJob && work!=null && !token.cancelled()){
                if("ANALYSIS_LEASE_LOST".equals(e.code()))return Optional.of(e);
                if(Set.of("UNAUTHORIZED","AUTH_CONTEXT_EXPIRED","AUTHORIZATION_EXPIRED").contains(e.code()))
                    store.transitionClaim(work,Phase.WAITING_AUTH,null);
                else if(reportTransient){
                    if(boundedRetryAllowed){
                        boolean enqueued=false;
                        try {
                            var correction=new Correction(List.of(),List.of(),List.of(),List.of(),"TEMPORARY_MODEL_FAILURE",1);
                            var retryInput=new Input(input.kind(),input.groups(),input.children(),input.video(),
                                    correction,null,input.rerankDegraded(),input.reportFocus(),input.videoTitle());
                            int maxTries=plan.retryable()?Math.min(attemptCeiling,plan.maxAttempts()):attemptCeiling;
                            var retryControl=new CallControl(j.deadline(),token);
                            enqueued=store.retry(work,e.code(),boundedRetryAt,maxTries,objects.put(id,retryInput,retryControl));
                        } finally {
                            if(!enqueued){
                                com.tianmu.agent.evaluation.admission.EvaluationFeeGate.feedbackFailed(
                                        e.code(),"RETRY_ENQUEUE_FAILED",diagnosticStage(work),false);
                                store.transitionClaim(work,Phase.FAILED,"RETRY_ENQUEUE_FAILED");
                            }
                        }
                    } else store.transitionClaim(work,Phase.FAILED,diagnosticStopReason);
                }
                else if(Set.of("BUSINESS_TIMEOUT","BUSINESS_UNAVAILABLE","OBJECT_STORE_UNAVAILABLE","STORAGE_UNAVAILABLE").contains(e.code()))
                    store.retry(work,e.code(),retryAt(work),attemptCeiling);
                else store.transitionClaim(work,Phase.FAILED,e.code());
                return Optional.of(e);
            }
            if(token.cancelled())store.cancel(id);
            else if(j!=null && Set.of("UNAUTHORIZED","AUTH_CONTEXT_EXPIRED","AUTHORIZATION_EXPIRED").contains(e.code()))
                store.phase(id,reranked(j.request()) && observed!=null?observed.version():j.version(),Phase.WAITING_AUTH);
            else if(correctionAttempt && work!=null && work.attempts()>=attemptCeiling)
                store.transitionClaim(work,Phase.FAILED,e.code());
            else if(quickWaitTimeout){
                // Re-queue ONLY the batch that timed out and keep the original batch input, so every
                // batch already marked COMPLETE stays complete and is never sent to the model again.
                if(boundedRetryAllowed){
                    int maxTries=plan.retryable()?Math.min(attemptCeiling,plan.maxAttempts()):attemptCeiling;
                    boolean enqueued=false;
                    try { enqueued=store.retry(work,e.code(),boundedRetryAt,maxTries); }
                    finally {
                        if(!enqueued){
                            com.tianmu.agent.evaluation.admission.EvaluationFeeGate.feedbackFailed(
                                    e.code(),"RETRY_ENQUEUE_FAILED",diagnosticStage(work),false);
                            store.fail(id,"RETRY_ENQUEUE_FAILED");
                        }
                    }
                }
                else store.fail(id,diagnosticStopReason);
            }
            else if(work!=null && plan!=null){
                if(plan.retryable()){
                    if(store.retry(work,e.code(),Instant.now().plusMillis(plan.delayMillis()),Math.min(attemptCeiling,plan.maxAttempts())))
                        return Optional.of(e);
                    // The grant was recorded before the enqueue; if the fence refused it, seal the
                    // envelope too so the unused grant cannot authorise a later unrelated attempt.
                    com.tianmu.agent.evaluation.admission.EvaluationFeeGate.feedbackFailed(
                            e.code(),plan.reason(),diagnosticStage(work),false);
                    store.fail(id,plan.reason());
                }
                else store.fail(id,plan.reason());
            }
            else if(work!=null && Set.of("MODEL_UNAVAILABLE","MODEL_ERROR","MODEL_CALL_TIMEOUT","INVALID_ANALYSIS","BUSINESS_TIMEOUT","BUSINESS_UNAVAILABLE","OBJECT_STORE_UNAVAILABLE","STORAGE_UNAVAILABLE").contains(e.code())){
                var schedule=durableSchedule(work.attempts(),attemptCeiling,governance.retryStepSeconds(),governance.retryMaxDelaySeconds(),null,remaining);
                if(schedule.retryable())store.retry(work,e.code(),Instant.now().plusMillis(schedule.waitMillis()),attemptCeiling);
                else store.fail(id,schedule.reason());
            }
            else store.fail(id,e.code());
            return Optional.of(e);
        } catch(RuntimeException e){org.slf4j.LoggerFactory.getLogger(getClass()).warn("feedback_work_failed job={} type={} location={}",id,e.getClass().getSimpleName(),Arrays.stream(e.getStackTrace()).filter(f->f.getClassName().startsWith("com.tianmu.")).limit(5).toList());
            var job=store.get(id);
            if(job!=null && reranked(job.request()) && work!=null)store.transitionClaim(work,Phase.FAILED,"ANALYSIS_FAILED");
            else store.fail(id,"ANALYSIS_FAILED");
            return Optional.of(new AgentException("ANALYSIS_FAILED","Analysis work failed"));}
        finally {if(reuseLease!=null)reuseLease.close();if(registration!=null)registration.close();running.computeIfPresent(id,(key,active)->{active.remove(token);return active.isEmpty()?null:active;});}
        return Optional.empty();
    }
    private void retryIncompleteReport(FeedbackJobStore.Job job,FeedbackJobStore.Work work,Input input,
                                       CancellationToken token,FeedbackCorrectionException failure){
        boolean queued=false;
        try {
            if(token.cancelled()){
                store.cancel(job.id());
                return;
            }
            int ceiling=attemptCeiling(job);
            if(work.attempts()<ceiling){
                var availableAt=retryAt(work);
                if(availableAt.isBefore(job.deadline())){
                    var corrected=new Input(input.kind(),input.groups(),input.children(),input.video(),
                            nextCorrection(input,failure.correction()),null,input.rerankDegraded(),input.reportFocus(),input.videoTitle());
                    var control=new CallControl(job.deadline(),token);
                    queued=store.retry(work,failure.code(),availableAt,ceiling,objects.put(job.id(),corrected,control));
                }
            }
        } finally {
            if(!queued && !token.cancelled())store.transitionClaim(work,Phase.FAILED,failure.code());
            com.tianmu.agent.evaluation.admission.EvaluationFeeGate.feedbackFailed(
                    failure.code(),diagnosticReason(failure),diagnosticStage(work),queued);
        }
    }
    private void confirmReranked(FeedbackJobStore.Job job,FeedbackJobStore.Work work,Input stored,CancellationToken token,Runnable accountAttempt){
        var control=new CallControl(min(job.deadline(),Instant.now().plus(policy.modelTimeout())),token,
                new FeedbackBudget(store,work,governance.tokenReservation()),accountAttempt)
                .withDispatchBarrier(()->source.authorize(job.owner(),job.request().query().videoId()));
        var confirmFocus = stored.reportFocus().isBlank() ? job.request().reportFocus() : stored.reportFocus();
        var input=new Input(WorkKind.CLASSIFY,stored.groups(),List.of(),job.video(),stored.correction(),null,stored.rerankDegraded(),confirmFocus,stored.videoTitle());
        String key=resultCache!=null && input.correction()==null && !stored.rerankDegraded() && !job.request().forceReanalysis()?resultCache.key(job,input):null;
        List<Proposal> proposals=List.of();
        FeedbackResultCache.Entry cached=key==null?null:resultCache.get(key,job);
        if(cached!=null)proposals=FeedbackResultCache.restore(input,cached);
        else if(!input.groups().isEmpty() && work.attempts()<=attemptCeiling(job)
                && (store.get(job.id()).modelCalls()==0 || work.attempts()==2 && input.correction()!=null)){
            try{
                com.tianmu.agent.evaluation.admission.EvaluationFeeGate.beforeFeedbackAttempt(work.attempts());
                reductionBarrier(control);
                proposals=com.tianmu.agent.harness.trace.TraceModelCall.call("feedback.model",
                        Map.of("analysis.job_id",job.id().toString(),"analysis.work_id",work.id().toString(),
                                "analysis.work_kind","CONFIRM_RERANKED","execution.attempt",work.attempts()),
                        ()->models.confirmReranked(input,control));
            }catch(AgentException failure){
                if(!Set.of("MODEL_UNAVAILABLE","MODEL_ERROR","MODEL_CALL_TIMEOUT","MODEL_OUTPUT_LIMIT","MODEL_CONTEXT_TOO_LARGE",
                        "MODEL_TOKEN_BUDGET_EXCEEDED","MODEL_CALL_BUDGET_EXCEEDED","MODEL_QUOTA_EXHAUSTED","MODEL_DISPATCH_ALREADY_RESERVED",
                        "INVALID_ANALYSIS").contains(failure.code()))throw failure;
                com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                        Map.of("analysis.validation_issue",failure instanceof FeedbackCorrectionException corr?corr.correction().issue():failure.code()));
                throw failure; // A provider failure must not become a successful empty report.
            }
        } else if(!input.groups().isEmpty()) {
            throw new AgentException("ANALYSIS_CONFIRMATION_UNAVAILABLE","Confirmation has no durable result; report generation did not complete");
        }
        var completion=new CallControl(job.deadline(),token)
                .withDispatchBarrier(()->source.authorize(job.owner(),job.request().query().videoId()));
        reductionBarrier(completion);
        var result=FeedbackRerankConfirmation.validate(work.id().toString(),input,proposals);
        if(!proposals.isEmpty() && result.topics().isEmpty())
            throw FeedbackRerankConfirmation.correction(FeedbackRerankConfirmation.CONFIRMATION_VALIDATION_EMPTY);
        boolean completed=store.complete(work,objects.put(job.id(),result,completion));
        if(completed && cached==null && key!=null && !result.topics().isEmpty() && result.topics().size()==proposals.size()){
            // A substituted observation was not approved for reuse in its original form.
            for(int i=0;i<proposals.size();i++)
                if(!result.topics().get(i).observation().equals(proposals.get(i).observation()))return;
            resultCache.put(key,job,input,proposals);
        }
    }
    private void writeConfirmedReport(FeedbackJobStore.Job job,FeedbackJobStore.Work work,Input input,CancellationToken token,Runnable accountAttempt){
        if(work.attempts()>attemptCeiling(job))
            throw new AgentException("ATTEMPTS_EXHAUSTED","Report writing attempt limit reached");
        com.tianmu.agent.evaluation.admission.EvaluationFeeGate.beforeFeedbackAttempt(work.attempts());
        var control=new CallControl(min(job.deadline(),Instant.now().plus(policy.modelTimeout())),token,
                new FeedbackBudget(store,work,governance.tokenReservation()),accountAttempt)
                .withDispatchBarrier(()->source.authorize(job.owner(),job.request().query().videoId()));
        reductionBarrier(control);
        var writeInput = input.videoTitle().isBlank() && reportPages != null
                ? input.withVideoTitle(resolveReportVideoTitle(job))
                : input;
        var draft=com.tianmu.agent.harness.trace.TraceModelCall.call("feedback.model",
                Map.of("analysis.job_id",job.id().toString(),"analysis.work_id",work.id().toString(),"analysis.work_kind","WRITE_REPORT",
                        "execution.attempt",work.attempts(),"execution.retry_count",Math.max(0,work.attempts()-1)),
                ()->models.writeReportDraft(writeInput,control));
        var result=FeedbackReportWriting.validate(work.id().toString(),writeInput,draft);
        var completion=new CallControl(job.deadline(),token).withDispatchBarrier(()->source.authorize(job.owner(),job.request().query().videoId()));
        reductionBarrier(completion);store.complete(work,objects.put(job.id(),result,completion));
    }
    /** Retry deterministic reduction only, never a paid model call. */
    private void finishWithRecovery(FeedbackJobStore.Job initial,CancellationToken token){
        var control=new CallControl(initial.deadline(),token).withDispatchBarrier(()->source.authorize(initial.owner(),initial.request().query().videoId()));
        for(int attempt=1;attempt<=governance.maxAttempts();attempt++){
            reductionBarrier(control);
            try{var job=store.get(initial.id());if(job==null || !MemoryFeedbackJobStore.active(job.phase()))return;finishLevel(job,control);return;}
            catch(AgentException failure){
                if(!Set.of("OBJECT_STORE_UNAVAILABLE","STORAGE_UNAVAILABLE").contains(failure.code()) || attempt==governance.maxAttempts())throw failure;
                long delay=Math.min(governance.retryMaxDelaySeconds(),attempt*(long)governance.retryStepSeconds())*1000;
                delay=Math.min(delay,Math.max(0,Duration.between(Instant.now(),initial.deadline()).toMillis()));
                var wake=new java.util.concurrent.CountDownLatch(1);
                try(var registration=token.onCancel(wake::countDown)){wake.await(delay,java.util.concurrent.TimeUnit.MILLISECONDS);}
                catch(InterruptedException interrupted){Thread.currentThread().interrupt();throw new AgentException("CANCELLED","Reduction interrupted");}
                control.checkpoint();
            }
        }
    }
    private static void reductionBarrier(CallControl control){control.beforeDispatch();if(!Instant.now().isBefore(control.deadline()))throw new AgentException("DEADLINE_EXCEEDED","Reduction deadline exceeded");}
    private void finishLevel(FeedbackJobStore.Job job,CallControl control) {
        if(job==null || !MemoryFeedbackJobStore.active(job.phase()))return;
        if(pipeline(job.request())){finishPipeline(job,control);return;}
        if (job.snapshot().counts().total()==0 || FeedbackCompression.RANKED_COMMENTS_VERSION.equals(job.request().rulesVersion())) {
            saveAsset(job,List.of(),control);
            return;
        }
        var rows=store.completedLevel(job.id(),0);
        if(rows.isEmpty())return;
        if(store.hasLevel(job.id(),1)){
            rows=store.completedLevel(job.id(),1);if(rows.isEmpty())return;
            if(rows.size()!=1)throw new AgentException("STORAGE_CORRUPT","Expected one code aggregation result");
        }
        if(rows.size()==1){
            var root=objects.get(rows.get(0).result(),ResultNode.class);
            long expectedCovered=job.snapshot().counts().total();
            long expectedAuthors=job.snapshot().counts().authorComments()+job.snapshot().counts().authorDanmaku();
            if(quickChat(job.request())){
                long[] planned=plannedQuickCoverage(job);
                expectedCovered=planned[0];expectedAuthors=planned[1];
            }
            if(root.covered()!=expectedCovered || root.authorCovered()!=expectedAuthors)
                throw new AgentException("INVALID_ANALYSIS","Root coverage differs from snapshot");
            saveAsset(job,List.of(rows.get(0).result()),control);return;
        }
        // One deterministic fold by stable topic key. Historical leaf detail stays in its own result object.
        var children=new ArrayList<Topic>();
        for(var row:rows)children.addAll(objects.get(row.result(),ResultNode.class).topics());
        // Store references and weights, not another potentially huge copy of all accepted prose.
        var compact=children.stream().map(t->new Topic(t.id(),t.title(),"","",t.members(),t.messages(),t.authorMessages())).toList();
        var prepared=objects.put(job.id(),new Input(WorkKind.MERGE,List.of(),compact,null,null,null,false,job.request().reportFocus()),control);reductionBarrier(control);store.planLevel(job.id(),job.version(),1,List.of(prepared));
    }
    /** Planned quick-chat coverage: only the deterministic selected groups were sent to the model. */
    private long[] plannedQuickCoverage(FeedbackJobStore.Job job) {
        long covered=0,authors=0;
        for(var row:store.completedLevel(job.id(),0)){
            var input=objects.get(row.input(),Input.class);
            if(input==null)continue;
            for(var group:input.groups()){
                covered=Math.addExact(covered,group.messages());
                if(group.author())authors=Math.addExact(authors,group.messages());
            }
        }
        return new long[]{covered,authors};
    }
    private void finishPipeline(FeedbackJobStore.Job job,CallControl control) {
        if(reranked(job.request())){
            var completed=store.completedLevel(job.id(),0);
            if(store.hasLevel(job.id(),1)){
                var written=store.completedLevel(job.id(),1);
                if(written.size()==1)saveAsset(job,List.of(written.get(0).result()),control);
            }else if(completed.size()==1){
                var topics=objects.get(completed.get(0).result(),ResultNode.class).topics();
                if(topics.isEmpty()){saveAsset(job,List.of(completed.get(0).result()),control);return;}
                var confirmInput=objects.get(completed.get(0).input(),Input.class);
                var evidence=confirmInput.groups();
                var reportFocus=confirmInput.reportFocus().isBlank()?job.request().reportFocus():confirmInput.reportFocus();
                var prepared=objects.put(job.id(),new Input(WorkKind.MERGE,evidence,topics,job.video(),null,null,false,reportFocus,resolveReportVideoTitle(job)),control);
                reductionBarrier(control);store.planLevel(job.id(),job.version(),1,List.of(prepared));
            }
            return;
        }
        if(job.snapshot().counts().total()==0){saveAsset(job,List.of(),control);return;}
        int level=0;while(store.hasLevel(job.id(),level+1))level++;
        var rows=store.completedLevel(job.id(),level);if(rows.isEmpty())return;
        if(FeedbackCompression.FIVE_VERSION.equals(job.request().rulesVersion()) && level==0){
            long covered=0,authors=0;var roots=new ArrayList<Blob>();
            for(var row:rows){var node=objects.get(row.result(),ResultNode.class);covered+=node.covered();authors+=node.authorCovered();roots.add(row.result());}
            if(covered!=job.snapshot().counts().total() || authors!=job.snapshot().counts().authorComments()+job.snapshot().counts().authorDanmaku())throw new AgentException("INVALID_ANALYSIS","Bucket coverage differs from snapshot");
            if(models.representativeReviewEnabled()){
                var children=new ArrayList<Topic>();var groups=new ArrayList<Group>();
                for(var row:rows){children.addAll(objects.get(row.result(),ResultNode.class).topics());groups.addAll(objects.get(row.input(),Input.class).groups());}
                var prepared=objects.put(job.id(),new Input(WorkKind.MERGE,groups,children,job.video(),null,null,false,job.request().reportFocus()),control);reductionBarrier(control);store.planLevel(job.id(),job.version(),1,List.of(prepared));
            }else saveAsset(job,roots,control);return;
        }
        if(rows.size()==1 && level>0){
            var result=objects.get(rows.get(0).result(),ResultNode.class);
            if(result.covered()!=job.snapshot().counts().total() || result.authorCovered()!=job.snapshot().counts().authorComments()+job.snapshot().counts().authorDanmaku())
                throw new AgentException("INVALID_ANALYSIS","Report synthesis coverage differs from shared snapshot");
            saveAsset(job,List.of(rows.get(0).result()),control);return;
        }
        if(level>=16)throw new AgentException("FULL_ANALYSIS_TOO_LARGE","Report reduction exceeded bounded depth");
        var children=new ArrayList<Topic>();for(var row:rows)children.addAll(objects.get(row.result(),ResultNode.class).topics());
        var inputs=FeedbackSynthesis.batches(children,objects::bytes).stream().map(input->objects.put(job.id(),input,control)).toList();
        reductionBarrier(control);store.planLevel(job.id(),job.version(),level+1,inputs);
    }
    static Correction nextCorrection(Input input,Correction correction){int round=input.correction()==null?1:input.correction().round()==0?0:input.correction().round()+1;return new Correction(correction.previousTopics(),correction.missing(),correction.duplicates(),correction.unknown(),correction.issue(),round);}
    static Map<String,Object> correctionAttributes(Input input){var c=input.correction();if(c==null)return Map.of("correction.state","NOT_APPLICABLE");var attrs=new HashMap<String,Object>();attrs.put("correction.state","REQUESTED");attrs.put("correction.kind",c.issue().startsWith("REPRESENTATIVE_")?"THEME_REVIEW":"ANALYSIS_VALIDATION");attrs.put("correction.round_state",c.round()==0?"LEGACY_UNKNOWN":"RECORDED");if(c.round()>0)attrs.put("correction.round",c.round());return attrs;}
    private Instant retryAt(FeedbackJobStore.Work work){
        var schedule=durableSchedule(work.attempts(),governance.maxAttempts(),governance.retryStepSeconds(),
                governance.retryMaxDelaySeconds(),null,-1);
        com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                Map.of("analysis.retry_wait_ms",schedule.waitMillis(),"execution.retryable",schedule.retryable()));
        return Instant.now().plusMillis(schedule.waitMillis());
    }
    private int attemptCeiling(FeedbackJobStore.Job job){
        return job!=null && reranked(job.request())?Math.min(2,governance.maxAttempts()):governance.maxAttempts();
    }
    private static boolean hasUnknownTopicCorrection(Input input){
        return input!=null && input.correction()!=null
                && FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC.equals(input.correction().issue());
    }
    /**
     * One durable retry decision: how long to wait, whether the entry may be retried at all, and the
     * fixed reason when it may not. A wait that cannot be honoured is refused here rather than
     * silently shortened; callers must use {@code retryable}, not just {@code waitMillis}.
     */
    record Schedule(long waitMillis,boolean retryable,String reason){}
    static Schedule durableSchedule(int attempts,int maxAttempts,int stepSeconds,int maxDelaySeconds,
            com.tianmu.agent.model.TransportFault fault,long remainingMillis){
        boolean attemptsLeft=attempts<maxAttempts;
        if(fault==null){
            long wait=attemptsLeft?Math.min(maxDelaySeconds,attempts*(long)stepSeconds)*1000:0;
            if(attemptsLeft && remainingMillis>=0 && wait>=remainingMillis)
                return new Schedule(0,false,"RETRY_BEYOND_DEADLINE");
            return new Schedule(wait,attemptsLeft,attemptsLeft?"RETRYABLE_BACKOFF":"ATTEMPTS_EXHAUSTED");
        }
        if(!fault.recoverable())
            return new Schedule(0,false,"NOT_RECOVERABLE_"+fault.kind().name());
        if(!attemptsLeft)
            return new Schedule(0,false,"ATTEMPTS_EXHAUSTED");
        long wait=com.tianmu.agent.model.ModelRecovery.compensationDelayMillis(fault,remainingMillis);
        if(wait==com.tianmu.agent.model.ModelRecovery.UNPAYABLE_DELAY){
            // The provider asked for longer than one logical call may wait. Never schedule a
            // shortened retry: it would look like the provider's interval had been honoured.
            return new Schedule(0,false,"RETRY_AFTER_BEYOND_WAIT_BUDGET");
        }
        return new Schedule(wait,true,"RECOVERABLE_"+fault.kind().name());
    }
    static Schedule durableSchedule(int attempts,int maxAttempts,int stepSeconds,int maxDelaySeconds,
            com.tianmu.agent.model.TransportFault fault){
        return durableSchedule(attempts,maxAttempts,stepSeconds,maxDelaySeconds,fault,-1);
    }
    private static VideoContent.Facts compactVideo(VideoContent.Facts video,boolean includeTranscript){
        if(video==null)return null;
        String summary=preview(video.summary(),200);
        if(summary.isBlank())summary=video.summary();
        var moments=video.moments().stream().map(m->{
            String obs=preview(m.observation(),120);
            return new VideoContent.Moment(m.atMs(),obs.isBlank()?m.observation():obs);
        }).toList();
        String transcript=includeTranscript && video.transcript()!=null?preview(video.transcript(),600):"";
        String coverage=transcript.isBlank()?"SAMPLED_FRAMES":video.coverage();
        return new VideoContent.Facts(video.kind(),video.videoId(),video.sourceVersion(),video.startMs(),video.endMs(),
                summary,moments,transcript,coverage,video.sampledAtMs(),video.model(),video.analyzedAt(),"CLIP",List.of(),video.sampling());
    }
    static List<KnownTopic> selectQuickKnownTopics(List<KnownTopic> topics) {
        if (topics == null || topics.isEmpty()) return List.of();
        return topics.stream()
                .sorted(Comparator.comparingLong(KnownTopic::messages).reversed())
                .limit(QUICK_CHAT_MAX_KNOWN_TOPICS)
                .toList();
    }
    private static String topicKey(Topic t){return t.id().substring(t.id().lastIndexOf(':')+1);}
    static List<Topic> combine(List<Topic> topics,boolean quick){
        int obsLimit=quick?800:2400;
        int recLimit=quick?400:1200;
        var grouped=new LinkedHashMap<String,List<Topic>>();
        for(var t:topics)grouped.computeIfAbsent(topicKey(t),ignored->new ArrayList<>()).add(t);
        var merged = grouped.entrySet().stream().map(entry->{var rows=entry.getValue();
            return new Topic(entry.getKey(),rows.get(0).title(),
                    FeedbackTopicNotes.present(rows.stream().map(Topic::observation).toList(),obsLimit,"观察"),
                    FeedbackTopicNotes.present(rows.stream().map(Topic::recommendation).toList(),recLimit,"建议"),
                    rows.stream().map(Topic::id).toList(),rows.stream().mapToLong(Topic::messages).reduce(0,Math::addExact),
                    rows.stream().mapToLong(Topic::authorMessages).reduce(0,Math::addExact));
        }).sorted(Comparator.comparingLong(Topic::messages).reversed()).toList();
        if (!quick || merged.size() <= QUICK_CHAT_MAX_COMBINED_TOPICS) {
            return merged;
        }
        int headCount = QUICK_CHAT_MAX_COMBINED_TOPICS - 1;
        var out = new ArrayList<Topic>(QUICK_CHAT_MAX_COMBINED_TOPICS);
        var usedKeys = new HashSet<String>();
        for (int i = 0; i < headCount; i++) {
            var bucket = merged.get(i);
            out.add(bucket);
            usedKeys.add(bucket.id());
        }
        var tailLeaves = new ArrayList<Topic>();
        for (int i = headCount; i < merged.size(); i++) {
            tailLeaves.addAll(grouped.get(merged.get(i).id()));
        }
        String otherKey = null;
        for (int k = QUICK_CHAT_MAX_COMBINED_TOPICS; k <= 100; k++) {
            String candidate = "T" + k;
            if (!usedKeys.contains(candidate)) { otherKey = candidate; break; }
        }
        if (otherKey == null) {
            for (int k = 1; k < QUICK_CHAT_MAX_COMBINED_TOPICS; k++) {
                String candidate = "T" + k;
                if (!usedKeys.contains(candidate)) { otherKey = candidate; break; }
            }
        }
        out.add(new Topic(otherKey, QUICK_CHAT_OTHER_TITLE,
                FeedbackTopicNotes.present(tailLeaves.stream().map(Topic::observation).toList(), obsLimit, "观察"),
                FeedbackTopicNotes.present(tailLeaves.stream().map(Topic::recommendation).toList(), recLimit, "建议"),
                tailLeaves.stream().map(Topic::id).toList(),
                tailLeaves.stream().mapToLong(Topic::messages).reduce(0L, Math::addExact),
                tailLeaves.stream().mapToLong(Topic::authorMessages).reduce(0L, Math::addExact)));
        return List.copyOf(out);
    }
    private void saveAsset(FeedbackJobStore.Job j,List<Blob> roots,CallControl control) {
        var batches=store.completedLevel(j.id(),0).stream().map(w->objects.get(w.result(),ResultNode.class)).toList();
        var asset=new Asset(j.id(),j.runId(),j.owner().tenantId(),j.owner().userId(),j.request(),j.snapshot(),roots,j.model(),j.policyHash(),j.video(),
                batches.stream().map(b->b.topics().size()).toList());
        var prepared=objects.put(j.id(),asset,control);reductionBarrier(control);
        if(store.ready(j.id(),j.version(),prepared)){completed.put(cacheKey(j),batches);directory.invalidate(j.id());}
    }
    public Asset asset(UUID id,AccessScope caller,Request expected) {
        var j=owned(id,caller);if(j.phase()!=Phase.READY || j.asset()==null)throw new AgentException("ANALYSIS_NOT_READY","Analysis is not complete");
        Asset asset=objects.get(j.asset(),Asset.class);asset.requireCompatible(caller,expected);
        if(!asset.model().equals(models.modelName()) || !asset.policyHash().equals(policyHash(asset.request())))throw new AgentException("RESOURCE_VERSION_MISMATCH","Analysis rules or model changed");
        return asset;
    }
    public List<Topic> topics(Asset asset){return FeedbackCompression.FIVE_VERSION.equals(asset.request().rulesVersion())?asset.roots().stream().flatMap(root->objects.get(root,ResultNode.class).topics().stream()).toList():asset.roots().isEmpty()?List.of():objects.get(asset.roots().get(0),ResultNode.class).topics();}
    public Asset historicalAsset(UUID id,AccessScope caller){
        var job=owned(id,caller);if(job.phase()!=Phase.READY || job.asset()==null)throw new AgentException("RESULT_NOT_FOUND","Completed analysis not found");
        var asset=objects.get(job.asset(),Asset.class);asset.requireCompatible(caller,asset.request());return asset;
    }
    public record HistoricalQuote(Unit original,String parentText){}
    public record HistoricalQuotes(List<HistoricalQuote> rows,int matched,int offset){}

    /** Host presentation only. Selected replies can expose a parent only when it is present in the same snapshot. */
    public HistoricalQuotes historicalQuotes(Asset asset,String query,Long exactLikes,Integer topLiked,int offset,int limit,CallControl control){
        return historicalQuotes(query,exactLikes,topLiked,offset,limit,sink->{
            for(var chunk:asset.snapshot().chunks()){
                control.checkpoint();
                for(var unit:objects.get(chunk,Unit[].class))sink.accept(unit);
            }
        });
    }
    HistoricalQuotes historicalQuotes(String query,Long exactLikes,Integer topLiked,int offset,int limit,
                                       java.util.function.Consumer<java.util.function.Consumer<Unit>> originals){
        var literal=feedbackSearchPattern(query,offset,limit);
        if (topLiked != null) {
            if (topLiked < 1 || topLiked > 10 || exactLikes != null)
                throw new AgentException("INVALID_ARGUMENTS", "Invalid historical quote ranking");
            return rankedHistoricalQuotes(literal, topLiked, offset, limit, originals);
        }
        int[] matches={0};
        var picked=new ArrayList<Unit>();
        var exact = new ArrayList<Unit>(2);
        originals.accept(unit->{
            if (exactLikes != null) {
                if (unit.source() != Source.COMMENT || !exactLikes.equals(unit.likeCount())) return;
                if (exact.size() < 2) exact.add(unit);
            }
            if(!literal.matcher(unit.text()).find())return;
            if(matches[0]>=offset && picked.size()<limit)picked.add(unit);
            matches[0]++;
        });
        if (matches[0] == 0 && exact.size() == 1) {
            matches[0] = 1;
            if (offset == 0) picked.add(exact.get(0));
        }
        return quotePage(picked, matches[0], offset, originals);
    }

    private HistoricalQuotes rankedHistoricalQuotes(java.util.regex.Pattern literal, int topLiked, int offset, int limit,
            java.util.function.Consumer<java.util.function.Consumer<Unit>> originals) {
        var ranking = Comparator.<Unit>comparingLong(Unit::likeCount).reversed().thenComparing(Unit::id);
        var best = new PriorityQueue<Unit>(topLiked, ranking.reversed());
        originals.accept(unit -> {
            if (unit.source() != Source.COMMENT || unit.likeCount() == null || !literal.matcher(unit.text()).find()) return;
            if (best.size() < topLiked) best.offer(unit);
            else if (ranking.compare(unit, best.element()) < 0) {
                best.remove();
                best.offer(unit);
            }
        });
        var page = best.stream().sorted(ranking).skip(offset).limit(limit).toList();
        return quotePage(page, best.size(), offset, originals);
    }

    private HistoricalQuotes quotePage(List<Unit> picked, int matched, int offset,
            java.util.function.Consumer<java.util.function.Consumer<Unit>> originals) {
        var parentIds=new HashMap<String,String>();
        for(var unit:picked){
            String parentId=directParentId(unit);
            if(parentId!=null)parentIds.put(unit.id(),parentId);
        }
        var pending=new HashSet<>(parentIds.values());
        var parentTexts=new HashMap<String,String>();
        if(!pending.isEmpty())
            originals.accept(unit->{if(pending.remove(unit.id()))parentTexts.put(unit.id(),unit.text());});
        return new HistoricalQuotes(picked.stream()
                .map(unit->new HistoricalQuote(unit,parentTexts.get(parentIds.get(unit.id())))).toList(),matched,offset);
    }
    private static String directParentId(Unit unit){
        if(unit.source()!=Source.COMMENT || unit.replyContext().isBlank())return null;
        try{
            var root=PRESENTATION.readTree(unit.replyContext());
            if(root==null || !root.isArray() || root.isEmpty() || root.get(0).path("parentUnavailable").asBoolean())return null;
            String id=root.get(0).path("id").asText();
            return id.matches("[1-9][0-9]{0,18}")?"C:"+id:null;
        }catch(java.io.IOException malformed){return null;}
    }
    private static java.util.regex.Pattern feedbackSearchPattern(String query,int offset,int limit){
        if(query==null || query.isBlank() || query.length()>120 || offset<0 || offset>100000 || limit<1 || limit>10)
            throw new AgentException("INVALID_ARGUMENTS","Invalid feedback search");
        return java.util.regex.Pattern.compile(java.util.regex.Pattern.quote(query.strip()),
                java.util.regex.Pattern.CASE_INSENSITIVE|java.util.regex.Pattern.UNICODE_CASE);
    }
    private record ReplyCounts(Map<String, Integer> direct, Map<String, Integer> thread) {}

    private ReplyCounts replyCounts(Snapshot snapshot) {
        var direct = new HashMap<String, Integer>();
        var thread = new HashMap<String, Integer>();
        for (Blob chunk : snapshot.chunks()) {
            for (Unit u : objects.get(chunk, Unit[].class)) {
                accumulateReplyCounts(u, direct, thread);
            }
        }
        return new ReplyCounts(direct, thread);
    }

    private static void accumulateReplyCounts(Unit u, Map<String, Integer> direct, Map<String, Integer> thread) {
        if (u.source() != Source.COMMENT || u.replyContext() == null || u.replyContext().isBlank()) return;
        String raw = u.replyContext().stripLeading();
        if (!raw.startsWith("[")) return;
        try {
            var root = PRESENTATION.readTree(raw);
            if (root == null || !root.isArray() || root.isEmpty()) return;
            String firstId = root.get(0).path("id").asText("");
            if (!root.get(0).path("parentUnavailable").asBoolean() && firstId.matches("[1-9][0-9]{0,18}")) {
                direct.merge("C:" + firstId, 1, Integer::sum);
            }
            var seen = new HashSet<String>();
            for (var entry : root) {
                String aid = entry.path("id").asText("");
                if (!entry.path("parentUnavailable").asBoolean() && aid.matches("[1-9][0-9]{0,18}") && seen.add(aid)) {
                    thread.merge("C:" + aid, 1, Integer::sum);
                }
            }
        } catch (java.io.IOException ignored) {
            // Plain-text context entries have no structured ancestor IDs.
        }
    }


    private static String matchedReplyContextText(String replyContext, java.util.regex.Pattern literal) {
        if (replyContext == null || replyContext.isBlank()) return null;
        String raw = replyContext.stripLeading();
        if (raw.startsWith("[")) {
            try {
                var root = PRESENTATION.readTree(raw);
                if (root != null && root.isArray()) {
                    for (var entry : root) {
                        if (entry == null || !entry.isObject() || entry.path("parentUnavailable").asBoolean()) continue;
                        var textNode = entry.get("text");
                        if (textNode != null && textNode.isTextual()) {
                            String text = textNode.asText();
                            if (!text.isEmpty() && literal.matcher(text).find()) return text;
                        }
                    }
                    return null;
                }
            } catch (java.io.IOException ignored) {
                // Legacy plain-text context that starts with '[' falls back to plain-text matching below.
            }
        }
        return literal.matcher(replyContext).find() ? replyContext : null;
    }

    private static void offerTopMatch(PriorityQueue<Unit> heap, Unit candidate, int limit, Comparator<Unit> bestFirst) {
        if (heap.size() < limit) {
            heap.offer(candidate);
        } else if (bestFirst.compare(candidate, heap.element()) < 0) {
            heap.remove();
            heap.offer(candidate);
        }
    }

    public Map<String,Object> search(Asset asset,String query,int offset,int limit){
        representativeReadBarrier(asset);
        var literal=feedbackSearchPattern(query,offset,limit);
        int matches=0,direct=0;var selected=new ArrayList<Unit>();
        var byLikes = Comparator.comparing(Unit::likeCount, Comparator.nullsLast(Comparator.reverseOrder()))
                .thenComparing(Unit::id);
        PriorityQueue<Unit> topDirectHeap = offset == 0 ? new PriorityQueue<>(SEARCH_TOP_DIRECT_LIMIT, byLikes.reversed()) : null;
        PriorityQueue<Unit> topContextHeap = offset == 0 ? new PriorityQueue<>(SEARCH_TOP_CONTEXT_LIMIT, byLikes.reversed()) : null;
        var directReplyCounts = new HashMap<String, Integer>();
        var threadReplyCounts = new HashMap<String, Integer>();
        for(var chunk:asset.snapshot().chunks())for(var unit:objects.get(chunk,Unit[].class)){
            accumulateReplyCounts(unit, directReplyCounts, threadReplyCounts);
            boolean body=literal.matcher(unit.text()).find();
            boolean ctx=!body && matchedReplyContextText(unit.replyContext(), literal) != null;
            if(body) direct++;
            if(body || ctx){
                if(matches>=offset && selected.size()<limit)selected.add(unit);
                if(offset==0) {
                    if(body) offerTopMatch(topDirectHeap, unit, SEARCH_TOP_DIRECT_LIMIT, byLikes);
                    else offerTopMatch(topContextHeap, unit, SEARCH_TOP_CONTEXT_LIMIT, byLikes);
                }
                matches++;
            }
        }
        var replyCounts = new ReplyCounts(directReplyCounts, threadReplyCounts);
        var wanted=new HashSet<String>();
        selected.forEach(u -> wanted.add(u.id()));
        List<Unit> topDirect = offset == 0 ? topDirectHeap.stream().sorted(byLikes).toList() : List.of();
        List<Unit> topContext = offset == 0 ? topContextHeap.stream().sorted(byLikes).toList() : List.of();
        if (offset == 0) {
            topDirect.forEach(u -> wanted.add(u.id()));
            topContext.forEach(u -> wanted.add(u.id()));
        }
        var leafByOriginal=new HashMap<String,String>();
        for(var work:wanted.isEmpty()?List.<FeedbackJobStore.Work>of():store.completedLevel(asset.jobId(),0)){
            var input=objects.get(work.input(),Input.class);var result=objects.get(work.result(),ResultNode.class);
            for(var topic:result.topics())for(var group:input.groups())if(topic.members().contains(group.id()))for(String original:group.originalIds())if(wanted.contains(original))leafByOriginal.put(original,topic.id());
            if(leafByOriginal.size()==wanted.size())break;
        }
        if(leafByOriginal.size()!=wanted.size())org.slf4j.LoggerFactory.getLogger(getClass()).debug("feedback_search_unclassified_hits job={} total={} classified={}",asset.jobId(),wanted.size(),leafByOriginal.size());
        var records=selected.stream().map(u -> searchRow(asset, u, literal, leafByOriginal, replyCounts)).toList();
        int next=Math.min(matches,offset+records.size());
        var result=new LinkedHashMap<String,Object>(Map.of("query",query,"matches",records,"matched_records",matches,"snapshot_counts",asset.snapshot().counts(),"request",asset.request(),"data_as_of",asset.snapshot().dataAsOf(),
                "coverage","MATCHED_RECORDS_ONLY","match_method","LITERAL_TEXT_OR_REPLY_CONTEXT","next_offset",next,"complete",next==matches));
        result.put("direct_text_matches",direct);
        result.put("context_only_matches",matches-direct);
        result.put("reply_context_scope","PARENT_CHAIN_ONLY");result.put("child_reply_presence","NOT_QUERIED");result.put("reply_counts_scope","SNAPSHOT_ANCESTOR_CHAINS_ONLY");
        if (offset == 0) {
            result.put("top_direct_matches", topDirect.stream()
                    .map(u -> searchRow(asset, u, literal, leafByOriginal, replyCounts)).toList());
            result.put("top_context_only_matches", topContext.stream()
                    .map(u -> searchRow(asset, u, literal, leafByOriginal, replyCounts)).toList());
        }
        return com.tianmu.agent.core.LookupFacts.normalize(result);
    }

    private static Map<String, Object> searchRow(Asset asset, Unit u, java.util.regex.Pattern literal,
                                                 Map<String, String> leafByOriginal, ReplyCounts counts) {
        var row = new LinkedHashMap<String, Object>(originalView(u, counts));
        row.put("topic_id", leafByOriginal.getOrDefault(u.id(), UNCLASSIFIED_TOPIC_LABEL));
        row.put("video_id", Long.toString(asset.request().query().videoId()));
        boolean body = literal.matcher(u.text()).find();
        row.put("match_source", body ? "TEXT" : "REPLY_CONTEXT_ONLY");
        String text = body ? u.text() : matchedReplyContextText(u.replyContext(), literal);
        if (text != null) {
            var hit = literal.matcher(text);
            if (hit.find()) {
                int from = Math.max(0, hit.start() - 60), to = Math.min(text.length(), hit.end() + 60);
                if (from > 0 && Character.isLowSurrogate(text.charAt(from))) from--;
                if (to < text.length() && Character.isLowSurrogate(text.charAt(to))) to++;
                row.put("match_excerpt", text.substring(from, to));
            }
        }
        return row;
    }
    public Map<String,Object> notes(Asset asset,int offset,int limit){
        if(offset<0 || limit<1 || limit>10)throw new AgentException("INVALID_ARGUMENTS","Invalid observation page");
        if(asset.observationCounts()==null){
            // Old assets have no counts: stream only through the requested page, without rewriting history.
            var topics=store.completedLevel(asset.jobId(),0).stream().flatMap(w->objects.get(w.result(),ResultNode.class).topics().stream()).iterator();
            int from=0;while(from<offset && topics.hasNext()){topics.next();from++;}
            return page("observations",topics,from,limit,FeedbackAnalysisService::topicView);
        }
        var counts=asset.observationCounts();
        int total=counts.stream().mapToInt(Integer::intValue).sum(),from=Math.min(offset,total),to=Math.min(total,from+limit);
        if(from==total)return Map.of("observations",List.of(),"next_offset",total,"complete",true);
        int first=0,start=0;
        while(start+counts.get(first)<=from){start+=counts.get(first);first++;}
        int last=first,end=start;
        while(end<to){end+=counts.get(last);last++;}
        final int firstBatch=first;
        var batches=store.completedRange(asset.jobId(),0,first,last-first);
        if(batches.size()!=last-first)throw new AgentException("STORAGE_CORRUPT","Observation index differs from accepted batches");
        for(int i=0;i<batches.size();i++)if(batches.get(i).ordinal()!=first+i)
            throw new AgentException("STORAGE_CORRUPT","Observation batch sequence is incomplete");
        // The durable ledger supplies ordered references; only intersecting result objects are fetched.
        var topics=new AbstractList<Topic>(){
            int loaded=-1;List<Topic> current;
            public int size(){return total;}
            public Topic get(int index){
                Objects.checkIndex(index,total);int start=0;
                for(int batch=0;batch<counts.size();batch++){
                    int end=start+counts.get(batch);
                    if(index<end){
                        if(loaded!=batch){
                            current=objects.get(batches.get(batch-firstBatch).result(),ResultNode.class).topics();loaded=batch;
                            if(current.size()!=counts.get(batch))throw new AgentException("STORAGE_CORRUPT","Observation count differs from accepted result");
                        }
                        return current.get(index-start);
                    }
                    start=end;
                }
                throw new IndexOutOfBoundsException(index);
            }
        };
        return page("observations",topics,offset,limit,FeedbackAnalysisService::topicView);
    }
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private com.tianmu.agent.query.VideoPagePort reportPages;
    void reportPages(com.tianmu.agent.query.VideoPagePort pages){this.reportPages=pages;}
    private String resolveReportVideoTitle(FeedbackJobStore.Job job){
        if(reportPages==null)return "";
        try{
            long videoId=job.request().query().videoId();
            var page=reportPages.reportPage(videoId,job.owner());
            if(page!=null && Long.toString(videoId).equals(page.videoId()) && page.title()!=null){
                return page.title().strip();
            }
        }catch(RuntimeException ignored){
            // Absent or unavailable video metadata must not block report generation.
        }
        return "";
    }
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private com.tianmu.agent.video.VideoAnalysisService reportVideo;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private FeedbackCompressionProperties reportCompression=FeedbackCompressionProperties.defaults();

    public FeedbackReportJson pipelineReport(Asset asset,AccessScope owner,CallControl control){
        var eligible=new EnumMap<Source,List<Unit>>(Source.class);
        for(var kind:asset.request().sources())eligible.put(kind,new ArrayList<>());
        var rows=new ArrayList<FeedbackReportJson.Original>();
        var query=asset.request().query();
        source.authorize(owner,query.videoId());
        for(var chunk:asset.snapshot().chunks()){
            for(Unit unit:objects.get(chunk,Unit[].class)){
                control.checkpoint();
                rows.add(new FeedbackReportJson.Original(unit.text(),unit.source(),unit.playbackMs(),unit.likeCount(),
                        unit.createdAt(),unit.authorNickname(),unit.reply()));
                if(eligibleForReport(unit))
                    eligible.get(unit.source()).add(unit);
            }
        }
        long comments=eligible.getOrDefault(Source.COMMENT,List.of()).size();
        long danmaku=eligible.getOrDefault(Source.DANMAKU,List.of()).size();
        var counts=asset.snapshot().counts();
        var scope=new LinkedHashMap<String,Object>(Map.<String,Object>of("video_id",Long.toString(query.videoId()),"start",query.start().toString(),"end",query.end().toString(),
                "sources",asset.request().sources().stream().map(Enum::name).sorted().toList()));
        if(!asset.request().reportFocus().isBlank())scope.put("report_focus",asset.request().reportFocus());
        var document=comments+danmaku==0?null:reportDocument(asset);
        var topics=new ArrayList<FeedbackReportJson.TopicView>();
        if(document!=null)for(var card:document.mainCards()){
            var representatives=new ArrayList<FeedbackCompression.Representative>();
            for(var quote:card.quotes()){
                if(quote.author())continue;
                var row=eligible.getOrDefault(quote.source(),List.of()).stream()
                        .filter(unit->unit.text().equals(quote.text()) && Objects.equals(unit.playbackMs(),quote.playbackMs())).findFirst();
                row.ifPresent(unit->representatives.add(new FeedbackCompression.Representative(unit.id(),unit.source(),unit.text(),
                        unit.replyContext(),unit.playbackMs(),unit.likeCount(),1,false,null,null,List.of(),unit.createdAt(),unit.authorNickname(),unit.reply())));
            }
            if(!representatives.isEmpty()){
                var topic=card.topic();
                topics.add(new FeedbackReportJson.TopicView(topic.id(),topic.title(),topic.observation(),topic.recommendation(),
                        card.comments(),card.danmaku(),representatives));
            }
        }
        var video=asset.video();
        var details=video==null?null:new FeedbackReportJson.VideoDetails(video.startMs(),video.endMs(),
                video.sampledAtMs(),video.moments(),!video.transcript().isBlank(),reportCompression.momentMatchMaxGapMs());
        var value=new FeedbackReportJson("feedback-report-json-v1","观众反馈报告",
                topics.isEmpty()?"本次反馈尚未形成明确的话题。":document.chatSummary(),topics,List.of(),
                Map.of("eligible_comments",comments,"eligible_danmaku",danmaku,"topics",topics.size(),"raw_comments",counts.comments(),
                        "raw_danmaku",counts.danmaku(),"raw_unique_audience",counts.uniqueAudience()),
                video==null?null:video.summary(),scope,asset.snapshot().dataAsOf(),video==null?null:video.coverage(),
                List.of(),Map.of(),document==null?null:document.playback(),details,
                comments+danmaku>=10 && !topics.isEmpty()?FeedbackReportKeywords.count(sink->rows.forEach(row->sink.accept(row.text())),control):List.of(),rows);
        if(comments+danmaku==0 || comments+danmaku>=10 && topics.isEmpty())return value;
        if(reportPages!=null){
            var page=reportPages.reportPage(query.videoId(),owner);
            if(page!=null){
                if(!scope.get("video_id").equals(page.videoId()))throw new AgentException("INVALID_EVIDENCE","Video metadata identity mismatch");
                value=value.withVideoMetadata(page.title(),page.durationMs(),page.creatorNickname());
            }
        }
        value=value.attachVideoPictures(reportVideo,video,owner,control);
        source.authorize(owner,query.videoId());
        return value;
    }
    byte[] report(Asset asset){return FeedbackReportRenderer.render(reportDocument(asset));}
    public FeedbackReportDocument reportDocument(Asset asset){
        if(FeedbackCompression.representativeVersion(asset.request().rulesVersion()))throw new AgentException("STRUCTURED_REPORT_REQUIRED","Render the persisted representative report JSON");
        var roots=topics(asset);var graph=new LinkedHashMap<String,Topic>();
        var leaves=new LinkedHashMap<String,List<Group>>();var loaded=new HashSet<UUID>();
        var batches=store.completedLevel(asset.jobId(),0);
        if(asset.snapshot().counts().total()>0 && batches.isEmpty())throw new AgentException("STORAGE_CORRUPT","Accepted batch notes are missing");
        for(var work:batches){
            loaded.add(work.id());var input=objects.get(work.input(),Input.class);var result=objects.get(work.result(),ResultNode.class);
            for(var topic:result.topics()){
                graph.put(topic.id(),topic);
                leaves.put(topic.id(),input.groups().stream().filter(g->topic.members().contains(g.id())).toList());
            }
        }
        var pending=new ArrayDeque<Topic>(roots);var visited=new HashSet<String>();
        while(!pending.isEmpty()){
            var topic=pending.remove();if(!visited.add(topic.id()))throw new AgentException("STORAGE_CORRUPT","Cyclic report topic references");
            graph.putIfAbsent(topic.id(),topic);if(leaves.containsKey(topic.id()))continue;
            for(var id:topic.members()){
                if(!graph.containsKey(id)){
                    var work=topicWork(asset,id);
                    if(loaded.add(work.id()))for(var child:objects.get(work.result(),ResultNode.class).topics())graph.put(child.id(),child);
                }
                var child=graph.get(id);if(child==null)throw new AgentException("STORAGE_CORRUPT","Missing report child topic");pending.add(child);
            }
        }
        var daily=new TreeMap<String,Long>();
        for(var chunk:asset.snapshot().chunks())for(Unit unit:objects.get(chunk,Unit[].class))if(unit.createdAt()!=null)daily.merge(unit.createdAt().atZone(DanmakuTypes.ZONE).toLocalDate().toString(),1L,Long::sum);
        // All-retained ranges may span years; collapse older days into monthly buckets before rendering.
        if(daily.size()>90){var monthly=new TreeMap<String,Long>();daily.forEach((day,n)->monthly.merge(day.substring(0,7),n,Long::sum));daily=monthly;}
        return FeedbackReportDocument.build(asset,roots,graph,leaves,daily);
    }
    public FeedbackReportJson compressedReport(Asset asset,FeedbackCompression.Material material){
        if(!FeedbackCompression.representativeVersion(asset.request().rulesVersion()))throw new AgentException("INVALID_EVIDENCE","Representative analysis required");
        if(reranked(asset.request()) && !asset.roots().isEmpty()){
            var result=objects.get(asset.roots().get(0),ResultNode.class);
            return FeedbackReportJson.build(asset,material,result.topics(),result.overallSummary(),topic->representativeGroups(asset,topic,new HashSet<>()));
        }
        return FeedbackReportJson.build(asset,material,topics(asset),topic->representativeGroups(asset,topic,new HashSet<>()));
    }
    private List<Group> representativeGroups(Asset asset,Topic topic,Set<String> seen){
        if(!seen.add(topic.id()))throw new AgentException("STORAGE_CORRUPT","Cyclic report references");
        var work=topicWork(asset,topic.id());var input=objects.get(work.input(),Input.class);
        if(work.kind()==WorkKind.CLASSIFY)return input.groups().stream().filter(g->topic.members().contains(g.id())).toList();
        var groups=new ArrayList<Group>();for(var id:topic.members()){var childWork=topicWork(asset,id);var child=objects.get(childWork.result(),ResultNode.class).topics().stream().filter(t->t.id().equals(id)).findFirst().orElseThrow(()->new AgentException("STORAGE_CORRUPT","Missing child topic"));groups.addAll(representativeGroups(asset,child,seen));}return groups;
    }
    public Map<String,Object> read(Asset asset,String section,int offset,int limit) {
        return read(asset,section,null,offset,limit);
    }
    private FeedbackJobStore.Work topicWork(Asset asset,String topic){
        try{
            int at=topic.lastIndexOf(":T");var work=store.work(UUID.fromString(topic.substring(0,at)));
            if(work==null || !work.jobId().equals(asset.jobId()) || !work.state().equals("COMPLETE"))throw new IllegalArgumentException();return work;
        }catch(RuntimeException invalid){throw new AgentException("RESULT_NOT_FOUND","Topic is not part of this analysis");}
    }
    private List<String> topicOriginalIds(Asset asset,Topic selected){
        var seenTopics=new HashSet<String>();
        var orderedIds=new LinkedHashSet<String>();
        collectTopicOriginalIds(asset,selected,seenTopics,orderedIds);
        return List.copyOf(orderedIds);
    }
    private void collectTopicOriginalIds(Asset asset,Topic topic,Set<String> seenTopics,Set<String> out){
        if(!seenTopics.add(topic.id()))throw new AgentException("STORAGE_CORRUPT","Cyclic report references");
        var work=topicWork(asset,topic.id());
        if(work.kind()==WorkKind.CLASSIFY){
            var input=objects.get(work.input(),Input.class);
            var members=new HashSet<>(topic.members());
            for(var group:input.groups())if(members.contains(group.id()))out.addAll(group.originalIds());
            return;
        }
        for(var childId:topic.members()){
            var childWork=topicWork(asset,childId);
            var child=objects.get(childWork.result(),ResultNode.class).topics().stream().filter(t->t.id().equals(childId)).findFirst().orElseThrow(()->new AgentException("STORAGE_CORRUPT","Missing child topic"));
            collectTopicOriginalIds(asset,child,seenTopics,out);
        }
    }
    public Topic topic(Asset asset,String id){return objects.get(topicWork(asset,id).result(),ResultNode.class).topics().stream().filter(t->t.id().equals(id)).findFirst().orElseThrow(()->new AgentException("RESULT_NOT_FOUND","Topic not found"));}
    private static String preview(String s,int max){return s.substring(0,s.offsetByCodePoints(0,Math.min(max,s.codePointCount(0,s.length()))));}
    private static Map<String,Object> topicView(Topic t){return Map.of("id",t.id(),"title",t.title(),"observation",t.observation(),"recommendation",t.recommendation(),"messages",t.messages(),"author_messages",t.authorMessages());}
    private static Map<String,Object> groupView(Group g){return Map.of("id",g.id(),"source",g.source().name(),"text_preview",preview(g.text(),240),"context_preview",preview(g.replyContext(),240),"messages",g.messages(),"author",g.author());}
    private static Map<String,Object> originalView(Unit u){return originalView(u,null);}
    private static Map<String,Object> originalView(Unit u,ReplyCounts counts){
        var m=new LinkedHashMap<String,Object>();m.put("id",u.id());m.put("source",u.source().name());m.put("text_preview",preview(u.text(),240));m.put("context_preview",preview(u.replyContext(),240));m.put("author",u.author());m.put("playback_ms",u.playbackMs());m.put("likes",u.likeCount());
        if(counts!=null && u.source()==Source.COMMENT){
            m.put("direct_reply_count",counts.direct().getOrDefault(u.id(),0));
            m.put("thread_reply_count",counts.thread().getOrDefault(u.id(),0));
        }
        return m;
    }
    private static <T> Map<String,Object> page(String key,List<T> all,int offset,int limit,java.util.function.Function<T,Map<String,Object>> view){
        int from=Math.min(offset,all.size());
        return page(key,all.listIterator(from),from,limit,view);
    }
    private static <T> Map<String,Object> page(String key,Iterator<T> items,int from,int limit,java.util.function.Function<T,Map<String,Object>> view){
        int end=from,bytes=0;var out=new ArrayList<Map<String,Object>>();boolean withheld=false;
        while(out.size()<limit && items.hasNext()){
            var item=view.apply(items.next());int n=PRESENTATION.valueToTree(item).toString().getBytes(java.nio.charset.StandardCharsets.UTF_8).length;
            if(!out.isEmpty() && bytes+n>16000){withheld=true;break;}
            out.add(item);bytes+=n;end++;
        }
        return Map.of(key,out,"next_offset",end,"complete",!withheld && !items.hasNext());
    }
    public Map<String,Object> originalText(Asset asset,String topicId,String originalId,int offset,int limit){
        representativeReadBarrier(asset);
        if (topicId == null) {
            if (!quickChat(asset.request())) throw new AgentException("INVALID_ARGUMENTS", "Topic ID is required");
            for (Blob chunk : asset.snapshot().chunks()) {
                for (Unit unit : objects.get(chunk, Unit[].class)) {
                    if (unit.id().equals(originalId)) {
                        try {
                            var visible = new LinkedHashMap<String, Object>();
                            visible.put("id", unit.id()); visible.put("source", unit.source());
                            visible.put("text", unit.text()); visible.put("reply_context", unit.replyContext());
                            visible.put("author", unit.author()); visible.put("playback_ms", unit.playbackMs());
                            visible.put("likes", unit.likeCount()); visible.put("created_at", unit.createdAt());
                            return Map.of("original_id", originalId, "format", "json",
                                    "page", com.tianmu.agent.resource.TextPage.read(PRESENTATION.writeValueAsString(visible), offset, limit));
                        } catch (com.fasterxml.jackson.core.JsonProcessingException invalid) {
                            throw new AgentException("STORAGE_CORRUPT", "Invalid original");
                        }
                    }
                }
            }
            throw new AgentException("RESULT_NOT_FOUND", "Original is outside this snapshot");
        }
        var selected=topic(asset,topicId);
        if(!topicOriginalIds(asset,selected).contains(originalId))throw new AgentException("RESULT_NOT_FOUND","Original is outside this topic");
        for(Blob chunk:asset.snapshot().chunks())for(Unit unit:objects.get(chunk,Unit[].class))if(unit.id().equals(originalId)){
            try{var visible=new LinkedHashMap<String,Object>();visible.put("id",unit.id());visible.put("source",unit.source());visible.put("text",unit.text());visible.put("reply_context",unit.replyContext());visible.put("author",unit.author());visible.put("playback_ms",unit.playbackMs());visible.put("likes",unit.likeCount());visible.put("created_at",unit.createdAt());
                return Map.of("original_id",originalId,"format","json","page",com.tianmu.agent.resource.TextPage.read(PRESENTATION.writeValueAsString(visible),offset,limit));}
            catch(com.fasterxml.jackson.core.JsonProcessingException invalid){throw new AgentException("STORAGE_CORRUPT","Invalid original");}
        }
        throw new AgentException("STORAGE_CORRUPT","Original not found");
    }
    private static void representativeReadBarrier(Asset asset){if(FeedbackCompression.representativeVersion(asset.request().rulesVersion()))throw new AgentException("REPRESENTATIVE_ONLY","This analysis exposes sealed representatives; full-original model expansion is disabled");}
    public Map<String,Object> read(Asset asset,String section,String topicId,int offset,int limit) {
        return PRESENTATION.convertValue(readRaw(asset,section,topicId,offset,limit),new com.fasterxml.jackson.core.type.TypeReference<Map<String,Object>>(){});
    }
    private Map<String,Object> readRaw(Asset asset,String section,String topicId,int offset,int limit) {
        if(section.equals("originals") || section.equals("original_text"))representativeReadBarrier(asset);
        if(offset<0 || limit<1 || limit>10)throw new AgentException("INVALID_ARGUMENTS","Invalid analysis result page");
        if(section.equals("summary")){
            if(reranked(asset.request())){
                var method=new LinkedHashMap<>(representativeMethod.apply(asset.jobId()));
                long confirmed=topics(asset).stream().flatMap(topic->representativeGroups(asset,topic,new HashSet<>()).stream())
                        .flatMap(group->group.originalIds().stream()).distinct().count();
                method.put("confirmed_records",confirmed);
                method.put("unclassified",((Number)method.get("eligible")).longValue()-confirmed);
                return Map.of("job_id",asset.jobId(),"status","READY","method",method,"request",asset.request(),
                        "data_as_of",asset.snapshot().dataAsOf(),"model",asset.model(),"grounding",asset.request().grounding(),
                        "limitations","Topic counts cover confirmed evidence only; unconfirmed feedback remains in the snapshot.");
            }
            if(FeedbackCompression.FIVE_VERSION.equals(asset.request().rulesVersion()))return Map.of("job_id",asset.jobId(),"status","READY","assigned_counts",asset.snapshot().counts(),"method",representativeMethod.apply(asset.jobId()),"request",asset.request(),"data_as_of",asset.snapshot().dataAsOf(),"model",asset.model(),"grounding",asset.request().grounding(),"limitations","Assigned counts are approximate vector-bucket membership; unclassified feedback is excluded from these counts. The model did not read every original.");
            if(quickChat(asset.request())){
                long analyzed=topics(asset).stream().mapToLong(Topic::messages).sum();
                boolean sampled=analyzed<asset.snapshot().counts().total();
                var summary=new LinkedHashMap<String,Object>();
                summary.put("job_id",asset.jobId());summary.put("status","READY");
                summary.put("counts",asset.snapshot().counts());summary.put("request",asset.request());
                summary.put("data_as_of",asset.snapshot().dataAsOf());summary.put("model",asset.model());
                summary.put("grounding",asset.request().grounding());
                if (FeedbackCompression.RANKED_COMMENTS_VERSION.equals(asset.request().rulesVersion())) {
                    summary.put("sampled",false);
                    summary.put("analyzed_records",0);
                    summary.put("sampling_strategy","RANKED_ORIGINALS");
                    summary.put("limitations","No topic classification. Read read_result section=originals from offset 0 without topic_id for comments by descending likes. Use search_feedback for literal matches. Do not infer a full semantic count.");
                    return summary;
                }
                summary.put("sampled",sampled);summary.put("analyzed_records",analyzed);
                summary.put("sampling_strategy",sampled?"AUTHOR_AND_TOP_LIKES_THEN_DANMAKU_THEN_STRATIFIED_COMMENTS":"FULL");
                summary.put("limitations",sampled
                        ?"Quick chat analyzed a deterministic bounded sample of distinct groups; all original comments and danmaku remain stored for search_feedback and section=originals. Counts describe the full snapshot, not only analyzed records."
                        :"Coverage is checked by code; topic meaning is model-generated. Sampled video frames do not verify sound or continuous actions.");
                return summary;
            }
            return Map.of("job_id",asset.jobId(),"status","READY","counts",asset.snapshot().counts(),"request",asset.request(),"data_as_of",asset.snapshot().dataAsOf(),"model",asset.model(),"grounding",asset.request().grounding(),"limitations",FeedbackCompression.representativeVersion(asset.request().rulesVersion())?"Representative-based interpretation; full original texts were not read. Counts represent cluster membership, not individually verified semantic agreement.":"Coverage is checked by code; topic meaning is model-generated. Sampled video frames do not verify sound or continuous actions.");
        }
        if(section.equals("children")){
            if(topicId==null)throw new AgentException("INVALID_ARGUMENTS","Select a topic before reading its children");
            var selected=topic(asset,topicId);var work=topicWork(asset,topicId);
            if(work.kind()==WorkKind.MERGE)
                return page("topics",selected.members(),offset,limit,id->topicView(topic(asset,id)));
            var input=objects.get(work.input(),Input.class);var groups=input.groups().stream().filter(g->selected.members().contains(g.id())).toList();
            return page("groups",groups,offset,limit,FeedbackAnalysisService::groupView);
        }
        if(section.equals("originals")){
            if(topicId==null && quickChat(asset.request())){
                var counts = replyCounts(asset.snapshot());
                var all=new ArrayList<Unit>();
                for(Blob chunk:asset.snapshot().chunks())all.addAll(java.util.Arrays.asList(objects.get(chunk,Unit[].class)));
                all.sort(Comparator.comparing(Unit::likeCount,Comparator.nullsLast(Comparator.reverseOrder())));
                var paged=new LinkedHashMap<String,Object>(page("originals",all,offset,limit,u -> originalView(u, counts)));
                paged.put("total",all.size());
                if (offset >= 20) {
                    paged.put("reading_guidance", "已查看按赞排序靠前的留言及每条直接/整楼回复数；如要查找特定内容或相似吐槽数量，请立即改用 search_feedback（查看 top_direct_matches 与 direct_text_matches），不要继续连续翻页，保留轮次输出完整回答。");
                }
                return paged;
            }
            if(topicId==null)throw new AgentException("INVALID_ARGUMENTS","Select a topic before reading originals");
            var selected=topic(asset,topicId);
            var ids=topicOriginalIds(asset,selected);
            var wanted=new HashSet<>(ids);Map<String,Unit> found=new HashMap<>();
            for(Blob chunk:asset.snapshot().chunks()){
                for(Unit unit:objects.get(chunk,Unit[].class))if(wanted.contains(unit.id()))found.put(unit.id(),unit);
                if(found.size()==wanted.size())break;
            }
            if(found.size()!=wanted.size())throw new AgentException("STORAGE_CORRUPT","Original evidence coverage mismatch");
            var ordered=new ArrayList<Unit>(ids.size());
            for(String id:ids)ordered.add(found.get(id));
            ordered.sort(Comparator.comparing(Unit::likeCount,Comparator.nullsLast(Comparator.reverseOrder())));
            var paged=new LinkedHashMap<String,Object>(page("originals",ordered,offset,limit,FeedbackAnalysisService::originalView));
            paged.put("total",ordered.size());
            return paged;
        }
        if(!section.equals("topics"))throw new AgentException("INVALID_ARGUMENTS","Read summary, topics, children or originals");
        return page("topics",topics(asset),offset,limit,FeedbackAnalysisService::topicView);
    }
    /** Fixed-enum reason for the evaluation observer; never the raw exception text. */
    private static String diagnosticReason(AgentException failure) {
        if (failure instanceof FeedbackCorrectionException correction)
            return safeReason(correction.correction().issue());
        // Typed transport cause, when the client recorded one at the boundary that knew it. The
        // fixed enum is already diagnostic-safe, so the reason does not depend on message prose or
        // on trace details being enabled.
        com.tianmu.agent.model.TransportFault fault = com.tianmu.agent.model.TransportFailure.faultOf(failure);
        if (fault != null) return fault.kind().name();
        String message = failure.getMessage() == null ? "" : failure.getMessage();
        var provider = java.util.regex.Pattern.compile(
                "^Provider analysis validation failed: ([A-Z0-9_]{1,64})(?:\\s.*)?$").matcher(message);
        if (provider.matches()) return safeReason(provider.group(1));
        String planner = "Planner rejected: ";
        if (message.startsWith(planner)) return safeReason(message.substring(planner.length()));
        return switch (message) {
            case "Cached analysis failed current evidence validation" -> "CACHED_ANALYSIS_REJECTED";
            case "No proposed topics passed evidence validation; no report was delivered" -> "CONFIRMATION_EMPTY";
            case "Root coverage differs from snapshot" -> "ROOT_COVERAGE";
            case "Bucket coverage differs from snapshot" -> "BUCKET_COVERAGE";
            case "Report synthesis coverage differs from shared snapshot" -> "SYNTHESIS_COVERAGE";
            case "Incomplete report writing" -> "REPORT_TOPIC_COUNT";
            case "Unknown report topic" -> "REPORT_TOPIC_ALIAS";
            case "Invalid report prose" -> "REPORT_PROSE";
            case "Invalid confirmation schema" -> "CONFIRMATION_SCHEMA";
            default -> "UNCLASSIFIED";
        };
    }
    private static String diagnosticStage(FeedbackJobStore.Work work) {
        return work == null ? "UNKNOWN" : work.kind().name() + ":" + work.ordinal() + ":attempt" + work.attempts();
    }
    private static String safeReason(String reason) {
        if (reason == null) return "UNCLASSIFIED";
        String text = reason.trim();
        return text.matches("[A-Z0-9_]{1,64}") ? text : "UNCLASSIFIED";
    }
    private static Instant min(Instant a,Instant b){return a.isBefore(b)?a:b;}
}
