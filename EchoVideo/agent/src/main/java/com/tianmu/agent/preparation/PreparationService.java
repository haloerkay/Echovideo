package com.tianmu.agent.preparation;

import com.tianmu.agent.core.StopReason;
import com.tianmu.agent.core.AdaptivePolicy;
import com.tianmu.agent.core.TurnScope;
import com.tianmu.agent.application.PreparationContextResolver;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskConditions;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.*;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.stereotype.Service;
import jakarta.annotation.PreDestroy;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.Function;
import java.util.regex.Pattern;

/** Bounded fan-out/fan-in. Only the coordinator prepares or delivers; policy denial uses the terminal arbiter. */
@Service
@EnableConfigurationProperties(PreparationPolicy.class)
public class PreparationService implements AutoCloseable {
    @org.springframework.beans.factory.annotation.Autowired private com.tianmu.agent.application.ContextLifecycle contexts;
    @org.springframework.beans.factory.annotation.Autowired
    private com.tianmu.agent.application.MetricFollowUp metricFollowUp;
    private final FaqPort faq;
    private final PreparationModelPort model;
    private final PreparationPolicy policy;
    private final RuntimeHarness harness;
    private final List<QueryReadinessPolicy> validators;
    private final TaskMeaning meaning;
    @org.springframework.beans.factory.annotation.Autowired private com.tianmu.agent.application.PreparationContextResolver contextResolver=new com.tianmu.agent.application.PreparationContextResolver((com.tianmu.agent.query.VideoPagePort)null,(com.tianmu.agent.query.VideoSearchPort)null);
    private org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor calls = com.tianmu.agent.config.ExecutionConfiguration.standalone("agent-preparation", 6, 6, 48);
    private boolean ownsExecutor = true;
    private IntentCandidateCatalog intentCandidates;
    private record Completed<T>(T value, Instant at) {}
    private record Branch<T>(FutureTask<Completed<T>> future, CancellationToken token, CancellationToken.Registration registration, Runnable submitted) {}
    public PreparationService(FaqPort faq, PreparationModelPort model, PreparationPolicy policy, RuntimeHarness harness) {
        this(faq, model, policy, harness, List.of());
    }
    public PreparationService(FaqPort faq, PreparationModelPort model, PreparationPolicy policy, RuntimeHarness harness,
                              List<QueryReadinessPolicy> validators) {
        this(faq, model, policy, harness, validators, TaskMeaning.defaults());
    }
    public PreparationService(FaqPort faq, PreparationModelPort model, PreparationPolicy policy, RuntimeHarness harness,
                              List<QueryReadinessPolicy> validators, TaskMeaning meaning) {
        this(faq, model, policy, harness, validators, meaning, null);
    }
    public PreparationService(FaqPort faq, PreparationModelPort model, PreparationPolicy policy, RuntimeHarness harness,
                              List<QueryReadinessPolicy> validators, TaskMeaning meaning, com.tianmu.agent.runtime.store.ConversationStore repository) {
        this.faq = faq; this.model = model; this.policy = policy; this.harness = harness; this.validators = List.copyOf(validators); this.meaning = meaning; this.contexts=new com.tianmu.agent.application.ContextLifecycle(repository,harness);
    }
    @org.springframework.beans.factory.annotation.Autowired
    public PreparationService(FaqPort faq, PreparationModelPort model, PreparationPolicy policy, RuntimeHarness harness,
            List<QueryReadinessPolicy> validators, TaskMeaning meaning, com.tianmu.agent.runtime.store.ConversationStore repository,
            @org.springframework.beans.factory.annotation.Qualifier("preparationExecutor") org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor executor,
            IntentCandidateCatalog intentCandidates) {
        this(faq, model, policy, harness, validators, meaning, repository);
        this.intentCandidates=intentCandidates;
        calls.shutdown(); calls = executor; ownsExecutor = false;
    }
    private java.time.Clock businessClock;
    public void businessClock(java.time.Clock value){businessClock=Objects.requireNonNull(value);}

    public Result prepare(RunState run, String query) {
        Result result=resolveRequest(run,query);
        var policy=AdaptivePolicy.of(run.executionPolicy());
        var request=result.request();
        if (policy==null || request==null || result.route()!=Route.HARNESS) return result;
        if (policy.enforced() && request.decision()==null) {
            // A planner or report route may finish before the adaptive branch. Preserve the
            // host decision and bind the same visibility floor before assembling the task.
            var scope=PreparationContextResolver.scope(run.message,run.turnSeq,run.memory(),run.pageContext(),
                    request.specification()!=null && "resource.lookup".equals(request.specification().type()));
            request=request.decided(new DecisionRecord(Strategy.RECOGNIZE,"COMPAT",scope));
            result=new Result(result.route(),request,result.faq(),result.clarification(),result.reply());
        }
        if(policy.response()==null || request.decision()==null)return result;
        var decision=request.decision();
        var plan=ResponsePlanner.plan(request,run.memory());
        trace(Map.of("answer.mode",plan.mode().name(),"answer.source",plan.source().name(),
                "answer.requested_chars",plan.characters(),"answer.requested_sentences",plan.sentences(),
                "answer.requested_items",plan.items(),"context.reference_need",plan.need().name()));
        return new Result(result.route(),request.decided(new DecisionRecord(decision.strategy(),decision.reason(),decision.scope(),plan)),
                result.faq(),result.clarification(),result.reply());
    }
    private Result resolveRequest(RunState run, String query) {
        var requestedAt=businessClock==null?run.businessAcceptedAt():businessClock.instant();
        var businessDate=businessClock==null?run.businessDate:requestedAt.atZone(com.tianmu.agent.core.DanmakuTypes.ZONE).toLocalDate();
        var runPolicy=RunPolicies.preparation(run,policy);
        var executionPolicy = run.executionPolicy();
        var features=AdaptivePolicy.of(executionPolicy);
        if(executionPolicy != null && !executionPolicy.model().preparationRevision().equals(
                model.effectiveRevision(executionPolicy.context().projectionVersion(),features,runPolicy)))
            throw new AgentException("MODEL_REVISION_UNAVAILABLE","Pinned preparation model is unavailable");
        contexts.load(run);
        var memoryReply=contexts.memoryRequest(run);
        if(memoryReply.isPresent())return new Result(Route.DIRECT,new PreparedRequest(run.message,query,Emotion.UNKNOWN,Set.of(),Set.of("intent","understanding","emotion")),null,null,memoryReply.get());
        boolean enforce=features!=null && features.enforced();
        boolean protectedContent=features!=null && contexts.boundedContent(run);
        var before=run.memory();
        if(enforce) {
            var initialScope=PreparationContextResolver.scope(run.message,run.turnSeq,before,run.pageContext(),false);
            var filtered=initialScope.filter(before,false);
            if(initialScope.topic()==TurnScope.Topic.RESET || initialScope.resource()==TurnScope.Resource.CONFLICT)
                filtered=filtered.withContext(filtered.environment(),null);
            run.memory(filtered);
        }
        Input input = new Input(query, businessDate, run.owner, run.memory().withContext(run.pageContext(),run.memory().focus()), requestedAt);
        Set<String> degraded = new LinkedHashSet<>(), skipped = new LinkedHashSet<>();
        Optional<FaqAnswer> hit;
        if(contexts.memoryManagement(query)) {
            skip(run,"faq","MEMORY_MANAGEMENT");hit=Optional.empty();
        } else {
            Instant faqDeadline = deadline(run, runPolicy.faqTimeout());
            Branch<Optional<FaqAnswer>> lookup = submit(run, "faq", faqDeadline, input, c -> faq.find(input, c));
            try { hit = await(run, lookup, faqDeadline); }
            catch (PreparationUnavailable e) { degraded.add("faq"); hit = Optional.empty(); }
            finally { dispose(lookup); }
        }
        run.checkpoint();
        if (hit.isPresent()) {
            skip(run, "intent", "FAQ_HIT"); skip(run, runPolicy.deterministicRouting() ? "validate" : "clarification", "FAQ_HIT");
            skipEmotion(run, "FAQ_HIT");
            return new Result(Route.FAQ,
                new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, Set.of("intent", "understanding", "emotion")), hit.get(), null);
        }

        if(crossAccountPrivateRequest(query) || crossAccountPrivateRequest(run.query())){
            String refusal="我只能读取当前账号有权限的创作者反馈。请告诉我要分析你自己账号下的哪个视频，或者提供这条视频的时间范围。";
            skipped.addAll(Set.of("intent","understanding","emotion","rewrite"));
            harness.stage(run,runPolicy.deterministicRouting()?"agent.prepare.validate":"agent.prepare.readiness",null,null,rule(),
                    ()->Optional.of(new Clarification(true,refusal)));
            skip(run,"intent","CROSS_ACCOUNT_FORBIDDEN");skipEmotion(run,"CROSS_ACCOUNT_FORBIDDEN");
            return new Result(Route.CLARIFY,new PreparedRequest(run.message,query,Emotion.UNKNOWN,degraded,skipped),null,refusal);
        }
        if (runPolicy.aiFirst() && (features==null || !features.adaptive())) return prepareWithPlanner(run, query, input, runPolicy, degraded, skipped);
        if (runPolicy.reportRuleRouting()) {
            String conflict = AnalysisSourceSelection.visualConflictRequest(query);
            if (conflict != null) {
                String question = AnalysisSourceSelection.visualConflictQuestion(conflict);
                skipped.addAll(Set.of("intent", "understanding", "emotion", "rewrite"));
                harness.stage(run, "agent.prepare.validate", null, null, rule(),
                        () -> Optional.of(new Clarification(true, question)));
                skip(run, "intent", "CLARIFICATION_REQUIRED");
                skipEmotion(run, "CLARIFICATION_REQUIRED");
                return new Result(Route.CLARIFY,
                        new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped), null, question);
            }
        }
        var contextResolution=contextResolver.resolve(new com.tianmu.agent.application.PreparationContextResolver.Request(
                run.id,run.message,query,businessDate,run.owner,run.memory(),run.pageContext(),!runPolicy.deterministicRouting()),
                ()->run.callControl(deadline(run,runPolicy.understandingTimeout()),run.cancellation()),new com.tianmu.agent.application.PreparationContextResolver.Stages(){
                    public <T>T call(String name,java.util.function.Supplier<T> action){return harness.stage(run,name,null,null,Map.of(),action);}
                });
        var scope=features==null?null:PreparationContextResolver.scope(run.message,run.turnSeq,before,contextResolution.memory().environment(),contextResolution.lookup()!=null);
        run.memory(enforce?scope.filter(contextResolution.memory(),false):contextResolution.memory());
        if (contextResolution.clarification() != null) {
            String question = contextResolution.clarification();
            skipped.addAll(Set.of("intent", "understanding", "emotion", "rewrite"));
            harness.stage(run, runPolicy.deterministicRouting() ? "agent.prepare.validate" : "agent.prepare.readiness",
                    null, null, rule(), () -> Optional.of(new Clarification(true, question)));
            skip(run, "intent", "PREPARATION_CLARIFICATION");
            skipEmotion(run, "PREPARATION_CLARIFICATION");
            return new Result(Route.CLARIFY,
                    new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped), null, question);
        }
        String analysisQuery=contextResolution.analysisQuery();
        Input contextInput = new Input(analysisQuery, businessDate, run.owner, run.memory(), requestedAt,
                intentCandidates==null?List.of():intentCandidates.candidates(run.owner));
        run.emit("PROGRESS", Map.of("stage", "preparing"));
        if (features!=null && features.adaptive() && !protectedContent && metricFollowUp!=null
                && run.message.equals(query) && contextResolution.lookup()==null) {
            var follow=metricFollowUp.resolve(run,scope);
            if (follow.isPresent()) {
                var binding=follow.get();
                var decision=binding.decision();
                var bound=decision.scope();
                var spec=binding.task();
                String reason=decision.reason();
                skipped.addAll(Set.of("intent","understanding","emotion","rewrite"));
                skip(run,"intent",reason);
                skip(run,"clarification",reason);
                skipEmotion(run,reason);
                trace(Map.of("routing.mode",features.routing().name(),"routing.strategy",decision.strategy().name(),
                        "routing.version","adaptive-v2","routing.reason",reason,"scope.history_floor",bound.historyFloor(),
                        "scope.topic_mode",bound.topic().name(),"scope.resource_mode",bound.resource().name(),
                        "routing.effect",spec==null?"CLARIFIED":"NOT_RUN"));
                String effective=query;
                if (spec!=null) {
                    PreparationResolver.authorizeTask(spec,run.owner);
                    var metric=(com.tianmu.agent.core.TaskConditions.Metric)spec.typed();
                    if(decision.strategy()==Strategy.BOUND_TASK)
                        effective="查询视频"+metric.videoId()+"在"+metric.date()+"的弹幕数";
                    var focus=new com.tianmu.agent.core.MemoryTypes.Focus(effective,run.id,Long.toString(metric.videoId()));
                    run.memory(run.memory().withContext(run.memory().environment(),focus));
                    bindFocus(run,spec);
                }
                var request=new PreparedRequest(run.message,effective,Emotion.UNKNOWN,degraded,skipped,
                        Intent.VIDEO_METRIC,spec,null,new Resolution("video.metric","video.metric",reason,List.of(),
                        spec==null?"REQUIRED_CONDITIONS":"NONE"),decision);
                return new Result(spec==null?Route.CLARIFY:Route.HARNESS,request,null,binding.question());
            }
        }
        boolean resourceLookup = contextResolution.lookup()!=null;
        boolean historicalReport = resourceLookup && Boolean.TRUE.equals(contextResolution.lookup().conditions().get("report_reference_required"));
        boolean selectionRequired = resourceLookup && Boolean.TRUE.equals(contextResolution.lookup().conditions().get("selection_required"));
        boolean semanticLookup = resourceLookup && !historicalReport
                && Boolean.TRUE.equals(contextResolution.lookup().conditions().get("semantic_video_lookup"));
        if (semanticLookup && !runPolicy.deterministicRouting()) {
            var direct = semanticOwnedVideo(run, query, contextInput, analysisQuery, businessDate, requestedAt,
                    contextResolution, runPolicy, degraded, skipped);
            if (direct.isPresent()) return direct.get();
        }
        if (resourceLookup && (runPolicy.deterministicRouting()
                || runPolicy.reportRuleRouting() && (historicalReport || selectionRequired))) {
            skipped.addAll(Set.of("intent","understanding","emotion","rewrite"));
            skip(run, "intent", "RESOURCE_LOOKUP"); skip(run, "validate", "RESOURCE_LOOKUP"); skipEmotion(run, "RESOURCE_LOOKUP");
            return new Result(Route.HARNESS,new PreparedRequest(run.message,query,Emotion.UNKNOWN,degraded,skipped,Intent.OTHER,
                    contextResolution.lookup(),null,null,enforce?new DecisionRecord(Strategy.RECOGNIZE,"RESOURCE_LOOKUP",scope):null),null,null);
        }
        com.tianmu.agent.core.TaskTypes.Specification resolved;
        Clarification meaningClarification = null;
        try { resolved = meaning.resolve(run.query(), businessDate, requestedAt,run.memory(),contextResolution.videoDurationMs()); }
        catch (AgentException error) {
            if (!"AMBIGUOUS_ANALYSIS_SOURCES".equals(error.code())) throw error;
            if(runPolicy.deterministicRouting() || runPolicy.reportRuleRouting()) {
                skipped.addAll(Set.of("intent", "understanding", "emotion", "rewrite"));
                harness.stage(run, "agent.prepare.validate", null, null, rule(), () -> Optional.of(new Clarification(true, error.getMessage())));
                skip(run, "intent", "CLARIFICATION_REQUIRED"); skipEmotion(run, "CLARIFICATION_REQUIRED");
                return new Result(Route.CLARIFY, new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped), null, error.getMessage());
            }
            meaningClarification = new Clarification(true,error.getMessage());
            resolved = new com.tianmu.agent.core.TaskTypes.Specification("unclassified",Map.of(),Map.of());
        }
        final var specification = resourceLookup ? contextResolution.lookup() : resolved;
        if (!resourceLookup && meaningClarification == null && !specification.equals(meaning.resolve(query, businessDate, requestedAt,run.memory(),contextResolution.videoDurationMs())))
            throw new AgentException("TASK_CONSTRAINT_VIOLATION", "Input transformation changed the task conditions");
        String validationQuery=analysisQuery;
        var currentFocus=run.memory().focus();
        if(currentFocus!=null && !currentFocus.request().equals(query)
                && (AnalysisSourceSelection.mentions(query) || AnalysisSourceSelection.asksReport(query)
                        || TaskTimeText.hasTime(query) || TaskTimeText.hasAllTime(query))
                && com.tianmu.agent.application.ConversationFocus.continuation(query)) {
            boolean replacesTime = TaskTimeText.hasTime(query) || TaskTimeText.hasAllTime(query);
            String priorRequest = replacesTime ? TaskTimeText.withoutTime(currentFocus.request()) : currentFocus.request();
            if (AnalysisSourceSelection.asksReport(query)) {
                priorRequest = AnalysisSourceSelection.stripReportNegation(priorRequest);
            }
            validationQuery = priorRequest + "，" + com.tianmu.agent.core.DanmakuTarget.matcher(query).replaceAll("");
            String focusVideoId = focusVideoId(currentFocus);
            if (focusVideoId != null && !com.tianmu.agent.core.DanmakuTarget.matcher(validationQuery).find()) {
                validationQuery = "视频" + focusVideoId + " " + validationQuery;
            }
        }
        var validationInput=new Input(features!=null && features.adaptive()?PreparationPlanner.metricGoal(validationQuery):validationQuery,businessDate,run.owner,run.memory(),requestedAt);
        final var ruleClarification = meaningClarification;
        var assessment = harness.stage(run, runPolicy.deterministicRouting() ? "agent.prepare.validate" : "agent.prepare.readiness", null, null, rule(),
                () -> {
                    if(features==null || !features.adaptive()) {
                        Optional<Clarification> question = Optional.ofNullable(ruleClarification);
                        if (question.isEmpty() && !resourceLookup && (runPolicy.deterministicRouting() || !specification.type().equals("unclassified")))
                            question = validators.stream().filter(v -> runPolicy.deterministicRouting() || validatorAppliesForSpec(v, specification.type()))
                                    .map(v -> v.validate(validationInput)).flatMap(Optional::stream).filter(Clarification::required).findFirst();
                        trace(Map.of("clarification.required",question.isPresent()));
                        return new QueryReadinessPolicy.Readiness(QueryReadinessPolicy.State.REVIEW,"COMPAT",question);
                    }
                    var result=assess(validationInput,ruleClarification,resourceLookup);
                    trace(Map.of("clarification.required",result.question().isPresent()));
                    return result;
                });
        var required=assessment.question();
        var plan=features==null?null:new PreparationPlanner().plan(new PreparationPlanner.RoutingFacts(run.message,query,
                specification.type(),scope,assessment,protectedContent || resourceLookup || meaningClarification!=null));
        boolean adaptive=features!=null && features.adaptive();
        var decision=enforce?new DecisionRecord(adaptive?plan.strategy():Strategy.RECOGNIZE,
                adaptive?plan.reason():"COMPAT",scope):null;
        if(features!=null)trace(Map.of("routing.mode",features.routing().name(),
                "routing.version","adaptive-v1","scope.history_floor",scope.historyFloor(),
                "routing.strategy",adaptive?plan.strategy().name():"LEGACY",
                "routing.shadow_strategy",plan.strategy().name(),"routing.reason",plan.reason(),
                "scope.topic_mode",scope.topic().name(),"scope.resource_mode",scope.resource().name()));
        if(adaptive && plan.strategy()!=Strategy.RECOGNIZE) {
            PreparationResolver.authorizeTask(specification,run.owner);
            boolean ask=plan.strategy()==Strategy.ASK;
            skipped.addAll(Set.of("intent","understanding","emotion","rewrite"));
            skip(run,"intent",plan.reason());skip(run,"clarification",plan.reason());skipEmotion(run,plan.reason());
            var intent=ask?Intent.UNKNOWN:decision.light()?Intent.KNOWLEDGE:Intent.VIDEO_METRIC;
            var resolution=new Resolution(specification.type(),specification.type(),plan.reason(),
                    PreparationResolver.defaultFields(specification,contextInput),ask?"REQUIRED_CONDITIONS":"NONE");
            run.checkpoint();
            if(!ask)bindFocus(run,specification);
            var request=new PreparedRequest(run.message,query,Emotion.UNKNOWN,degraded,skipped,intent,
                    ask?null:specification,null,resolution,decision);
            trace(Map.of("routing.effect","NOT_RUN"));
            return new Result(ask?Route.CLARIFY:Route.HARNESS,request,null,ask?required.orElseThrow().question():null);
        }
        boolean localReport = runPolicy.reportRuleRouting() && !resourceLookup
                && specification.typed() instanceof TaskConditions.Report
                && specification.reading() != null
                && specification.reading().reportRequired()
                && !specification.reading().textSources().isEmpty()
                && AudienceReportTask.isPureLocalReport(query, analysisQuery);
        if (runPolicy.deterministicRouting() || localReport) {
            if (required.isPresent()) {
                skipped.addAll(Set.of("intent", "understanding", "emotion", "rewrite"));
                skip(run, "intent", "CLARIFICATION_REQUIRED"); skipEmotion(run, "CLARIFICATION_REQUIRED");
                return new Result(Route.CLARIFY, new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped), null, required.get().question());
            }
            authorizeTask(specification, run.owner);
            Intent known = harness.stage(run, "agent.prepare.intent", null, null, rule(), () -> intentFor(specification.type()));
            var recognition = hostSelection(new IntentRecognition(known, null, List.of(), contextInput.intentCandidates()), specification.type(), known);
            var resolution = new Resolution(specification.type(), specification.type(), "RULE_MATCHED", defaultFields(specification, contextInput), "NONE")
                    .withRewrite("SKIPPED", "RULE_ROUTE");
            skipEmotion(run, "RULE_ROUTE");
            skipped.addAll(Set.of("understanding", "emotion", "rewrite"));
            bindFocus(run,specification);
            return new Result(Route.HARNESS, new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped,
                    known, specification, recognition, resolution), null, null);
        }
        authorizeTask(specification, run.owner);
        Instant end = deadline(run, runPolicy.understandingTimeout());
        Instant intentEnd = deadline(run, runPolicy.intentTimeout());
        Instant emotionEnd = deadline(run, runPolicy.emotionTimeout());
        // All branches read the same immutable snapshot. Only this coordinator merges results.
        boolean combined=adaptive && features.jointRecognition() && !contextInput.intentCandidates().isEmpty()
                && (features.jointV2()?model.supportsJointV2():model.supportsJoint());
        boolean unified=combined && features.jointV2();
        trace(Map.of("preparation.mode",unified?"JOINT_V2":combined?"JOINT_V1":"SPLIT",
                "preparation.candidate_count",contextInput.intentCandidates().size()));
        Instant jointEnd=end.isBefore(intentEnd)?end:intentEnd;
        Branch<PreparationModelPort.Joint> joint=combined?submit(run,"joint",jointEnd,contextInput,
                c->{
                    if(!unified)return model.joint(contextInput,specification,required.isPresent(),c);
                    try {
                        return model.jointV2(contextInput,specification,required.isPresent(),runPolicy.emotionEnabled(),scope,c);
                    } catch(PreparationModelPort.MalformedJoint invalid) {
                        c.checkpoint();
                        if(features.tuning().repairLimit()==0 || required.isPresent()
                                || run.snapshot().totalModelCalls()+1>=run.modelCallLimit()
                                || c.budget()!=null && !c.budget().canRetryWithHeadroom())throw invalid;
                        run.preparationCallStarted();
                        trace(Map.of("preparation.repair_count",1));
                        return model.jointV2(contextInput,specification,false,runPolicy.emotionEnabled(),scope,c);
                    }
                }):null;
        Branch<Understanding> understanding = combined?null:submit(run, "clarification", end, contextInput,
                c -> model.clarification(contextInput, specification, required.isPresent(), c));
        Branch<IntentRecognition> intent = combined?null:submit(run, "intent", intentEnd, contextInput,
                c -> IntentCandidateCatalog.validate(contextInput,model.recognizeIntent(contextInput,c)));
        if (!runPolicy.emotionEnabled()) skipEmotion(run, "CONFIG_DISABLED");
        Branch<Emotion> emotion = !unified && runPolicy.emotionEnabled()
                ? submit(run, "emotion", emotionEnd, contextInput, c -> model.emotion(contextInput, c)) : null;
        final var initialRequired=required;
        return harness.stage(run,"agent.prepare.merge",null,null,Map.of("node.type","ROUTING"),()->{
            try {
                IntentRecognition recognition;
                Understanding result;
                Emotion jointEmotion=Emotion.UNKNOWN;
                if(combined) {
                    try {
                        var pair=await(run,joint,jointEnd);
                        recognition=IntentCandidateCatalog.validate(contextInput,pair.recognition());
                        result=Objects.requireNonNull(pair.understanding());
                        if(unified && runPolicy.emotionEnabled()) {
                            jointEmotion=pair.emotion();
                            if(pair.emotionInvalid())degraded.add("emotion");
                        }
                    } catch(PreparationUnavailable | IllegalArgumentException failure) {
                        if(!unified || required.isEmpty())
                            throw new AgentException("MODEL_UNAVAILABLE","联合识别暂不可用，请稍后重试。");
                        degraded.addAll(Set.of("intent","understanding"));
                        if(runPolicy.emotionEnabled())degraded.add("emotion");
                        recognition=new IntentRecognition(Intent.UNKNOWN,null,List.of(),contextInput.intentCandidates());
                        result=required.get().required()?Understanding.clarify(required.get().question()):Understanding.clarify("请补充必要条件。");
                    }
                } else {
                    try { recognition = await(run, intent, intentEnd); }
                    catch (PreparationUnavailable e) { degraded.add("intent"); recognition = new IntentRecognition(Intent.UNKNOWN,null,List.of(),contextInput.intentCandidates()); }

                    try { result = await(run, understanding, end); }
                    catch (PreparationUnavailable e) {
                        degraded.add("understanding");
                        result = Understanding.clarify("前置识别暂不可用，请稍后重试。");
                    }
                }
                if (adaptive) {
                    var merged=new PreparationResolver(meaning).resolve(contextInput,specification,query,resourceLookup,
                            contextResolution.videoDurationMs(),required,recognition,result,degraded);
                    var resolution=merged.resolution();
                    if(unified && !runPolicy.emotionEnabled())skipped.add("emotion");
                    var feeling=unified?jointEmotion:readyEmotion(run,emotion,emotionEnd,degraded,skipped);
                    run.checkpoint();
                    if(merged.question()!=null)skipped.add("rewrite");
                    else bindFocus(run,merged.effective());
                    var prepared=new PreparedRequest(run.message,merged.rewritten(),feeling,degraded,skipped,
                            merged.recognized(),merged.effective(),merged.recognition(),resolution,decision);
                    if(features!=null)trace(Map.of("routing.effect",merged.question()!=null?"CLARIFIED":
                            "unclassified".equals(specification.type()) && "unclassified".equals(resolution.effectiveTask())
                                    ?"CONVERSATION_CLASSIFIED":resolution.reason()));
                    return new Result(merged.question()==null?Route.HARNESS:Route.CLARIFY,prepared,null,merged.question());
                }
                var requiredConditions=initialRequired;
                Intent recognized=recognition.intent();
                var effective=specification;
                String mergeReason="RULE_MATCHED",clarificationReason="NONE";

                if("resource.lookup".equals(effective.type()) && !selectionRequired && !historicalReport
                        && Set.of("audience-report","video-content","comment-analysis","danmaku-analysis","video-metrics","smart-comment","smart-danmaku")
                        .contains(recognition.primary()==null?"":recognition.primary())) {
                    var upgraded=new HashMap<String,Object>(effective.conditions());
                    upgraded.put("selection_required",true);
                    effective=new com.tianmu.agent.core.TaskTypes.Specification("resource.lookup",upgraded,effective.provenance(),effective.analysis());
                    mergeReason="RESOURCE_LOOKUP";
                }
                if(requiredConditions.isEmpty() && effective.type().equals("unclassified")) {
                    try {
                        var candidate=meaning.reportCandidate(contextInput,recognition,contextResolver.searchPort(),
                                ()->run.callControl(deadline(run,runPolicy.understandingTimeout()),run.cancellation()),
                                contextResolution.priorVideoTitle());
                        if(candidate.isPresent()){
                            effective=candidate.get();
                            mergeReason="resource.lookup".equals(effective.type())?"RESOURCE_LOOKUP":"CAPABILITY_DEFAULTS";
                        }
                    } catch(AgentException e) {
                        if(!e.code().equals("AMBIGUOUS_ANALYSIS_SOURCES"))throw e;
                        requiredConditions=Optional.of(new Clarification(true,e.getMessage()));
                    }
                }
                if(requiredConditions.isEmpty() && !runPolicy.deterministicRouting()
                        && !"resource.lookup".equals(effective.type()) && !"CAPABILITY_DEFAULTS".equals(mergeReason)) {
                    final var mergedSpec = effective;
                    final var mergedIntent = recognition;
                    requiredConditions = validators.stream()
                            .filter(v -> validatorAppliesAfterIntent(v, mergedSpec, mergedIntent))
                            .map(v -> v.validate(validationInput)).flatMap(Optional::stream)
                            .filter(Clarification::required).findFirst();
                }
                boolean isLookup = resourceLookup || "resource.lookup".equals(effective.type());
                authorizeTask(effective,run.owner);
                var defaults=defaultFields(effective,contextInput);
                if(requiredConditions.isEmpty() && (degraded.contains("understanding") || degraded.contains("intent") && effective.type().equals("unclassified")))
                    throw new AgentException("MODEL_UNAVAILABLE","前置识别暂不可用，请稍后重试。");
                if (requiredConditions.isPresent()) {
                    result=Understanding.clarify(requiredConditions.get().question());clarificationReason="REQUIRED_CONDITIONS";
                } else if (recognized == Intent.UNKNOWN && effective.type().equals("unclassified")) {
                    result=Understanding.clarify("你希望完成什么任务？请简要说明目标。");clarificationReason="UNKNOWN_GOAL";
                } else if(effective.type().equals("unclassified") && !validIntent(effective.type(),recognized)) {
                    if(!result.needsClarification()){
                        result=Understanding.clarify(recognized==Intent.DANMAKU_REPORT?"请说明要生成哪类报告，以及要处理的视频。":"要查询哪个视频的什么数据？请补充必要条件。");
                    }
                    clarificationReason="UNRESOLVED_TASK";
                } else {
                    // A parser miss is not a contradiction. An authoritative original/page-derived
                    // task also does not become ambiguous because a model misclassified or omitted it.
                    if((!validIntent(effective.type(),recognized) && !effective.type().equals("unclassified"))
                            || effective.type().equals("video.content") && VideoContentTask.videoDespiteAbsentFeedback(contextInput.query())){
                        recognized=intentFor(effective.type());mergeReason="RULE_PRESERVED";
                        recognition=hostSelection(recognition,effective.type(),recognized);
                    }
                    if(result.needsClarification() && isLookup
                            && (Boolean.TRUE.equals(effective.conditions().get("report_reference_required"))
                                || Boolean.TRUE.equals(effective.conditions().get("selection_required")))
                            && Set.of(ClarificationIssue.MISSING_FIELDS,ClarificationIssue.AMBIGUOUS_TARGET,ClarificationIssue.UNSPECIFIED).contains(result.issue())){
                        result=Understanding.proceed(effective.conditions(),null);mergeReason="REPORT_REFERENCE_LOOKUP";
                    } else if(result.needsClarification() && result.issue()==ClarificationIssue.MISSING_FIELDS
                            && !effective.type().equals("unclassified") && missingSatisfied(result,effective)){
                        result=Understanding.proceed(effective.conditions(),null);mergeReason="DEFAULTS_SATISFIED";
                    } else if(!result.needsClarification() && !isLookup && !validConditions(effective.conditions(),result.conditions())){
                        // Discard unsupported model values; never substitute them into the frozen task.
                        if(!effective.type().equals("unclassified")){
                            result=Understanding.proceed(effective.conditions(),null);mergeReason="MODEL_CONDITIONS_REJECTED";
                        }else{
                            result=Understanding.clarify("请补充这项任务需要的具体条件。");clarificationReason="UNRESOLVED_CONDITIONS";
                        }
                    }
                    if(result.needsClarification() && clarificationReason.equals("NONE"))clarificationReason=result.issue().name();
                }
                var resolution=new Resolution(specification.type(),effective.type(),mergeReason,defaults,clarificationReason);
                if (result.needsClarification()) {
                    resolution=resolution.withRewrite("SKIPPED","CLARIFICATION_REQUIRED");
                    skipped.add("rewrite");
                    Emotion feeling = readyEmotion(run, emotion, emotionEnd, degraded, skipped);
                    return new Result(Route.CLARIFY, new PreparedRequest(run.message, query, feeling, degraded, skipped, recognized,null,recognition,resolution), null, result.clarificationQuestion());
                }
                String candidate=result.rewrittenQuery(),rewritten=query;
                if(candidate!=null && !candidate.equals(query)) {
                    boolean accepted=false;
                    if(safeRewrite(query,candidate) && !isLookup && !effective.type().equals("unclassified"))try{
                        var rewrittenInput=new Input(candidate,businessDate,run.owner,run.memory(),requestedAt,contextInput.intentCandidates());
                        var proposed=meaning.resolve(candidate,businessDate,requestedAt,run.memory(),contextResolution.videoDurationMs());
                        if(proposed.type().equals("unclassified"))proposed=meaning.reportCandidate(rewrittenInput,recognition,contextResolver.searchPort(),()->run.callControl(deadline(run,runPolicy.understandingTimeout()),run.cancellation()),contextResolution.priorVideoTitle()).orElse(proposed);
                        accepted=sameTask(effective,proposed);
                    }catch(AgentException|IllegalArgumentException rejected){ /* Untrusted rewrite never aborts the original request. */ }
                    if(accepted){rewritten=candidate;resolution=resolution.withRewrite("ACCEPTED","TASK_EQUIVALENT");}
                    else{degraded.add("rewrite");resolution=resolution.withRewrite("REJECTED","SEMANTIC_CHANGE_OR_UNVERIFIABLE");}
                }
                Emotion feeling = readyEmotion(run, emotion, emotionEnd, degraded, skipped);
                run.checkpoint();
                bindFocus(run,effective);
                return new Result(Route.HARNESS, new PreparedRequest(run.message, rewritten, feeling, degraded, skipped, recognized, effective,recognition,resolution,decision), null, null);
            } finally { dispose(joint); dispose(understanding); dispose(intent); dispose(emotion); }
        });
    }
    private static void trace(Map<String,?> attributes) {
        com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),attributes);
    }
    private QueryReadinessPolicy.Readiness assess(Input input,Clarification rule,boolean lookup) {
        if(rule!=null || lookup)return new QueryReadinessPolicy.Readiness(QueryReadinessPolicy.State.REVIEW,
                "RESOLUTION_REQUIRED",Optional.ofNullable(rule));
        var selected=new QueryReadinessPolicy.Readiness(QueryReadinessPolicy.State.UNKNOWN,"NO_CHECK",Optional.empty());
        for(var validator:validators) {
            var next=validator.assess(input);
            if(next.question().isPresent())return next;
            if(next.state()==QueryReadinessPolicy.State.APPLIES_READY)selected=next;
        }
        return selected;
    }
    /**
     * Host-side semantic pass over the owner's own catalog. The model may only pick ids from the
     * host list; authorization, uniqueness and the final task grammar remain server decisions.
     */
    private Result prepareWithPlanner(RunState run, String query, Input initial, PreparationPolicy runPolicy,
                                      Set<String> degraded, Set<String> skipped) {
        var ids = AiFirstTaskPlanner.explicitVideoIds(query);
        var originalIds = AiFirstTaskPlanner.explicitVideoIds(run.message);
        if (!ids.containsAll(originalIds)) throw new AgentException("TASK_CONSTRAINT_VIOLATION",
                "Input transformation changed the explicit video target");
        for (long id : ids) if (!run.owner.readableVideoIds().contains(id))
            throw new AgentException("FORBIDDEN", "Video is outside the authenticated scope");
        String boundary = AudienceReportTask.unsupportedCombination(query, ids.size());
        if (boundary != null)
            return new Result(Route.CLARIFY, new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped),
                    null, boundary);
        int supplementIdx = query.indexOf("\n用户补充：");
        var supplementIds = supplementIdx >= 0
                ? AiFirstTaskPlanner.explicitVideoIds(query.substring(supplementIdx + "\n用户补充：".length()))
                : List.<Long>of();
        query = AudienceReportTask.stripConfirmedUnsupportedClauses(query, ids.size());
        ids = AiFirstTaskPlanner.explicitVideoIds(query);
        boolean narrowedComparison = originalIds.size() > 1 && !ids.isEmpty()
                && originalIds.containsAll(ids) && ids.equals(supplementIds);
        if (!narrowedComparison && !ids.containsAll(originalIds)) throw new AgentException("TASK_CONSTRAINT_VIOLATION",
                "Input transformation changed the explicit video target");
        if (ids.size() > 1)
            return new Result(Route.CLARIFY, new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped),
                    null, "这次要分析哪一个视频？请先选定一条。");
        Long explicitId = ids.isEmpty() ? null : ids.get(0);
        Instant end = deadline(run, runPolicy.understandingTimeout());
        var request = new com.tianmu.agent.application.PreparationContextResolver.Request(run.id, run.message, query,
                initial.businessDate(), run.owner, run.memory(), run.pageContext());
        var resolverStages = new com.tianmu.agent.application.PreparationContextResolver.Stages() {
            public <T> T call(String name, java.util.function.Supplier<T> action) {
                return harness.stage(run, name, null, null, Map.of(), action);
            }
        };
        var context = contextResolver.plannerContext(request, explicitId,
                () -> run.callControl(end, run.cancellation()), resolverStages);
        var input = new Input(query, initial.businessDate(), run.owner, context.memory(), initial.requestedAt(),
                intentCandidates == null ? List.of() : intentCandidates.candidates(run.owner));
        run.emit("PROGRESS", Map.of("stage", "preparing"));
        skipped.addAll(Set.of("intent", "understanding", "rewrite"));
        var planner = submit(run, "planner", end, input, c -> model.plan(input, context.candidates().items(), context.pageMetadata(), c));
        Instant emotionEnd = deadline(run, runPolicy.emotionTimeout());
        var emotionBranch = runPolicy.emotionEnabled()
                ? submit(run, "emotion", emotionEnd, input, c -> model.emotion(input, c)) : null;
        if (emotionBranch == null) skipEmotion(run, "CONFIG_DISABLED");
        final String finalQuery = query;
        try {
            var plan = await(run, planner, end);
            var emotion = readyEmotion(run, emotionBranch, emotionEnd, degraded, skipped);
            return harness.stage(run, "agent.prepare.merge", null, null, Map.of("node.type", "ROUTING"), () -> {
                var prepared = new AiFirstTaskPlanner(meaning).resolve(input, plan, context, explicitId, id ->
                        contextResolver.plannerPage(id, run.owner,
                                run.callControl(deadline(run, runPolicy.understandingTimeout()), run.cancellation())));
                var spec = prepared.specification();
                var recognition = prepared.recognition();
                var reason = new Resolution("unclassified", spec == null ? "unclassified" : spec.type(),
                        "AI_PLANNED", List.of(), prepared.clarification() == null ? "NONE" : prepared.reason());
                var result = new PreparedRequest(run.message, finalQuery, emotion, degraded, skipped, recognition.intent(),
                        spec, recognition, reason);
                if (prepared.clarification() != null) return new Result(Route.CLARIFY, result, null, prepared.clarification());
                authorizeTask(spec, run.owner);
                String selected = positiveVideoId(spec.conditions().get("video_id"));
                var page = context.memory().environment();
                if (selected == null && "unclassified".equals(spec.type())) {
                    if (explicitId != null) selected = explicitId.toString();
                    else if (plan.continuePriorFocus()) selected = focusVideoId(context.memory().focus());
                    else if (context.matchingPage() && page != null) selected = page.videoId();
                }
                if (page != null && selected != null && !page.videoId().equals(selected)) page = null;
                var memory = com.tianmu.agent.application.ConversationFocus.isolateVideoSwitch(context.memory(), page, selected);
                boolean keepPrior = plan.continuePriorFocus() && memory.focus() != null && "unclassified".equals(spec.type());
                if (!keepPrior) {
                    var focus = com.tianmu.agent.application.ConversationFocus.confirmed(run.id, finalQuery, selected);
                    memory = memory.withContext(page, focus);
                }
                run.memory(memory);
                if (!keepPrior) bindFocus(run, spec);
                return new Result(Route.HARNESS, result, null, null);
            });
        } catch (PreparationUnavailable | IllegalArgumentException e) {
            degraded.add("planner");
            skipped.add("emotion");
            return new Result(Route.CLARIFY,
                    new PreparedRequest(run.message, finalQuery, Emotion.UNKNOWN, degraded, skipped), null,
                    "这次暂时没能确认要处理的内容，请稍后重试。");
        } finally {
            dispose(planner);
            dispose(emotionBranch);
        }
    }

    private Optional<Result> semanticOwnedVideo(RunState run, String query, Input contextInput, String analysisQuery,
            LocalDate businessDate, Instant requestedAt, com.tianmu.agent.application.PreparationContextResolver.Resolved contextResolution,
            PreparationPolicy runPolicy, Set<String> degraded, Set<String> skipped) {
        var searchPort = contextResolver.searchPort();
        if (searchPort == null) return Optional.empty();
        var control = run.callControl(deadline(run, runPolicy.understandingTimeout()), run.cancellation());
        com.tianmu.agent.query.VideoSearchPort.Page owned;
        try {
            owned = harness.stage(run, "agent.prepare.video_catalog", null, null,
                    Map.of("preparation.method", "LOOKUP", "preparation.state", "EXECUTED"),
                    () -> searchPort.search(new com.tianmu.agent.query.VideoSearchPort.Search("", null, null, 0, 20), run.owner, control));
        } catch (RuntimeException unavailable) {
            return Optional.empty();
        }
        if (owned == null || owned.items().isEmpty()) return Optional.empty();
        var catalog = new ArrayList<com.tianmu.agent.query.VideoSearchPort.Candidate>();
        for (var candidate : owned.items()) {
            try {
                if (run.owner.readableVideoIds().contains(Long.parseLong(candidate.videoId()))) catalog.add(candidate);
            } catch (NumberFormatException invalid) {
                // A malformed candidate is never an authorization source.
            }
        }
        if (catalog.isEmpty()) return Optional.empty();
        List<Long> proposed;
        try {
            proposed = harness.stage(run, "agent.prepare.video_match", null, null,
                    Map.of("preparation.method", "MODEL", "preparation.state", "EXECUTED"),
                    () -> model.matchOwnedVideos(contextInput, catalog, control));
        } catch (RuntimeException unavailable) {
            return Optional.empty();
        }
        var byId = new LinkedHashMap<Long, com.tianmu.agent.query.VideoSearchPort.Candidate>();
        for (var candidate : catalog) byId.putIfAbsent(Long.parseLong(candidate.videoId()), candidate);
        var selected = new LinkedHashSet<Long>();
        if (proposed != null) for (Long id : proposed) if (id != null && byId.containsKey(id)) selected.add(id);
        if (selected.size() == 1) {
            long id = selected.iterator().next();
            String withVideo = analysisQuery + "\n视频" + id;
            com.tianmu.agent.core.TaskTypes.Specification spec;
            try {
                spec = meaning.resolve(withVideo, businessDate, requestedAt, run.memory(), contextResolution.videoDurationMs());
            } catch (RuntimeException invalid) {
                return Optional.empty();
            }
            if (spec == null || spec.type().equals("unclassified") || !hasVideoId(spec, id)) return Optional.empty();
            var provenance = new LinkedHashMap<>(spec.provenance());
            provenance.put("video_id", "video_discovery");
            spec = new com.tianmu.agent.core.TaskTypes.Specification(spec.type(), spec.conditions(), provenance, spec.analysis());
            authorizeTask(spec, run.owner);
            skipped.addAll(Set.of("intent", "understanding", "emotion", "rewrite"));
            skip(run, "intent", "VIDEO_DISCOVERY");
            skip(run, "validate", "VIDEO_DISCOVERY");
            skipEmotion(run, "VIDEO_DISCOVERY");
            Intent known = intentFor(spec.type());
            var recognition = hostSelection(new IntentRecognition(known, null, List.of(), contextInput.intentCandidates()), spec.type(), known);
            var resolution = new Resolution("resource.lookup", spec.type(), "VIDEO_DISCOVERY", defaultFields(spec, contextInput), "NONE")
                    .withRewrite("SKIPPED", "VIDEO_DISCOVERY");
            bindFocus(run, spec);
            return Optional.of(new Result(Route.HARNESS, new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped,
                    known, spec, recognition, resolution), null, null));
        }
        if (selected.size() >= 2) {
            var candidates = catalog.stream().filter(candidate -> selected.contains(Long.parseLong(candidate.videoId()))).toList();
            String question = com.tianmu.agent.application.ResourceSelection.candidateQuestion(candidates, owned.hasMore());
            skipped.addAll(Set.of("intent", "understanding", "emotion", "rewrite"));
            harness.stage(run, runPolicy.deterministicRouting() ? "agent.prepare.validate" : "agent.prepare.readiness",
                    null, null, rule(), () -> Optional.of(new Clarification(true, question)));
            skip(run, "intent", "VIDEO_DISCOVERY_CLARIFY");
            skipEmotion(run, "VIDEO_DISCOVERY_CLARIFY");
            return Optional.of(new Result(Route.CLARIFY,
                    new PreparedRequest(run.message, query, Emotion.UNKNOWN, degraded, skipped), null, question));
        }
        return Optional.empty();
    }
    private static boolean hasVideoId(com.tianmu.agent.core.TaskTypes.Specification spec, long id) {
        Object raw = spec.conditions().get("video_id");
        return raw instanceof Number number && number.longValue() == id;
    }
    private static boolean isBuiltinValidator(QueryReadinessPolicy v) {
        return v instanceof MetricQueryReadiness
                || v instanceof AudienceReportSpecificationResolver
                || v instanceof DanmakuReportSpecificationResolver
                || v instanceof CommentAnalysisReadiness
                || v instanceof VideoContentReadiness
                || v instanceof CreatorInteractionTask;
    }
    private static boolean validatorAppliesForSpec(QueryReadinessPolicy v, String type) {
        if (v instanceof MetricQueryReadiness) return Set.of("video.metric", "danmaku.overview").contains(type);
        if (v instanceof AudienceReportSpecificationResolver) return "audience.report".equals(type);
        if (v instanceof DanmakuReportSpecificationResolver) return "danmaku.report".equals(type);
        if (v instanceof CommentAnalysisReadiness) return "comments.analysis".equals(type);
        if (v instanceof VideoContentReadiness) return "video.content".equals(type);
        if (v instanceof CreatorInteractionTask) return "creator.draft".equals(type);
        return true;
    }
    private static boolean validatorAppliesAfterIntent(QueryReadinessPolicy v, com.tianmu.agent.core.TaskTypes.Specification effective, IntentRecognition recognition) {
        String type = effective.type();
        if (!type.equals("unclassified")) return validatorAppliesForSpec(v, type);
        String primary = recognition.primary();
        Intent intent = recognition.intent();
        if (!isBuiltinValidator(v)) {
            return !"conversation".equals(primary) && !"knowledge".equals(primary);
        }
        if (v instanceof MetricQueryReadiness) {
            return "video-metrics".equals(primary) || "danmaku-analysis".equals(primary)
                    || primary == null && (intent == Intent.VIDEO_METRIC || intent == Intent.OTHER);
        }
        if (v instanceof AudienceReportSpecificationResolver) return "audience-report".equals(primary);
        if (v instanceof DanmakuReportSpecificationResolver) return "danmaku-analysis".equals(primary);
        if (v instanceof CommentAnalysisReadiness) return "comment-analysis".equals(primary);
        if (v instanceof VideoContentReadiness) return "video-content".equals(primary);
        if (v instanceof CreatorInteractionTask) return "smart-comment".equals(primary) || "smart-danmaku".equals(primary);
        return false;
    }
    private Map<String, Object> rule() {
        return Map.of("preparation.method", "RULE", "preparation.state", "EXECUTED", "node.type", "ROUTING");
    }
    private void skipEmotion(RunState run, String reason) {
        skip(run, "emotion", RunPolicies.preparation(run,policy).emotionEnabled() ? reason : "CONFIG_DISABLED");
    }
    private void skip(RunState run, String name, String reason) {
        String state = reason.equals("CONFIG_DISABLED") ? "DISABLED" : "SKIPPED";
        harness.stage(run, "agent.prepare." + name, null, null,
                Map.of("preparation.method", "NONE", "preparation.state", state, "preparation.reason", reason,
                        "node.type", "ROUTING", "node.status", state), () -> null);
    }
    private boolean validIntent(String type, Intent intent) {
        if(intent==Intent.UNKNOWN)return false;
        return switch (type) {
            case "danmaku.report", "audience.report", "comments.analysis", "danmaku.overview" -> intent == Intent.DANMAKU_REPORT;
            case "resource.lookup" -> intent != Intent.UNKNOWN;
            case "video.metric" -> intent == Intent.VIDEO_METRIC;
            default -> intent != Intent.VIDEO_METRIC && intent != Intent.DANMAKU_REPORT;
        };
    }
    private void authorizeTask(com.tianmu.agent.core.TaskTypes.Specification spec,com.tianmu.agent.core.AgentTypes.AccessScope owner){
        if(!(spec.conditions().get("video_id") instanceof Number video))return;
        if(!owner.readableVideoIds().contains(video.longValue()))throw new AgentException("FORBIDDEN","Video is outside the authenticated scope");
        if(spec.reading()!=null && !spec.reading().textSources().isEmpty() && !owner.videoIds().contains(video.longValue()))throw new AgentException("FORBIDDEN","Feedback access requires author permission for the selected video");
    }
    private boolean missingSatisfied(Understanding proposal,com.tianmu.agent.core.TaskTypes.Specification spec){
        return proposal.missingFields().stream().allMatch(field->switch(field){
            case "report_type"->spec.reading()!=null && spec.reading().reportRequired();
            case "sources"->spec.reading()!=null;
            case "time_range"->spec.conditions().containsKey("start") && spec.conditions().containsKey("end");
            case "output_style"->spec.reading()!=null && spec.reading().reportRequired();
            case "playback_range"->spec.conditions().containsKey("start_ms") && spec.conditions().containsKey("end_ms");
            default->spec.conditions().containsKey(field);
        });
    }
    private boolean sameTask(com.tianmu.agent.core.TaskTypes.Specification a,com.tianmu.agent.core.TaskTypes.Specification b){
        return a.type().equals(b.type()) && a.conditions().equals(b.conditions()) && Objects.equals(a.reading(),b.reading());
    }
    private Intent intentFor(String type){return switch(type){
        case "video.metric"->Intent.VIDEO_METRIC;
        case "audience.report","danmaku.report","comments.analysis","danmaku.overview"->Intent.DANMAKU_REPORT;
        default->Intent.OTHER;
    };}
    private IntentRecognition hostSelection(IntentRecognition original,String type,Intent intent){
        String primary=switch(type){case "video.metric"->"video-metrics";case "audience.report"->"audience-report";case "danmaku.report","danmaku.overview"->"danmaku-analysis";case "comments.analysis"->"comment-analysis";case "video.content"->"video-content";default->null;};
        if(primary==null || original.candidates().stream().noneMatch(c->c.id().equals(primary)))return new IntentRecognition(intent,null,List.of(),original.candidates());
        return new IntentRecognition(intent,primary,List.of(),original.candidates());
    }
    private List<String> defaultFields(com.tianmu.agent.core.TaskTypes.Specification spec,Input input){
        var fields=new ArrayList<String>();
        if(spec.conditions().containsKey("video_id") && !com.tianmu.agent.core.DanmakuTarget.matcher(input.query()).find() && input.memory().environment()!=null)fields.add("video_id");
        if(spec.reading()!=null && spec.reading().reportRequired())fields.add("report_template");
        if(spec.reading()!=null && !AnalysisSourceSelection.mentions(input.query()))fields.add("sources");
        if(spec.typed() instanceof com.tianmu.agent.core.TaskConditions.Report report && report.query().allTime())fields.add("time_range");
        return List.copyOf(fields);
    }
    private void bindFocus(RunState run,com.tianmu.agent.core.TaskTypes.Specification specification) {
        contexts.bindFocus(run,specification);
    }
    private static String focusVideoId(com.tianmu.agent.core.MemoryTypes.Focus focus) {
        if (focus == null) return null;
        String direct = positiveVideoId(focus.referenceVideoId());
        if (direct != null) return direct;
        return focus.task() == null ? null : positiveVideoId(focus.task().conditions().get("video_id"));
    }
    private static String positiveVideoId(Object raw) {
        if (raw instanceof Number number && number.longValue() > 0) return String.valueOf(number.longValue());
        if (raw instanceof String text) {
            String trimmed = text.strip();
            if (trimmed.matches("[1-9]\\d*")) return trimmed;
        }
        return null;
    }
    /** Model candidates never grant scope or supply missing server-side task conditions. */
    private boolean validConditions(Map<String, Object> expected, Map<String, Object> proposed) {
        if (!expected.keySet().containsAll(proposed.keySet())) return false;
        return proposed.entrySet().stream().allMatch(proposal -> {
            var e=Map.entry(proposal.getKey(),expected.get(proposal.getKey()));
            Object actual = proposed.get(e.getKey());
            if (Set.of("start", "end").contains(e.getKey()) && e.getValue() instanceof String expectedTime && actual instanceof String candidateTime) {
                try { return LocalDateTime.parse(expectedTime).equals(LocalDateTime.parse(candidateTime)); }
                catch (DateTimeException ignored) { return false; }
            }
            if (e.getValue() instanceof Number number && actual instanceof Number candidate)
                return new java.math.BigDecimal(number.toString()).compareTo(new java.math.BigDecimal(candidate.toString())) == 0;
            return Objects.equals(e.getValue(), actual);
        });
    }
    private Emotion readyEmotion(RunState run, Branch<Emotion> branch, Instant end, Set<String> degraded, Set<String> skipped) {
        if (branch == null) { skipped.add("emotion"); return Emotion.UNKNOWN; }
        try { return await(run, branch, end); }
        catch (PreparationUnavailable e) { degraded.add("emotion"); return Emotion.UNKNOWN; }
    }
    private Instant deadline(RunState run, Duration timeout) {
        Instant local = Instant.now().plus(timeout);
        return local.isBefore(run.deadline()) ? local : run.deadline();
    }
    private <T> Branch<T> submit(RunState run, String name, Instant deadline, Input input, Function<CallControl, T> operation) {
        CancellationToken token = new CancellationToken();
        CallControl control = run.callControl(deadline, token);
        long submittedAt = System.nanoTime();
        long timeoutMs = Math.max(0, Duration.between(Instant.now(), deadline).toMillis());
        FutureTask<Completed<T>> task = new FutureTask<>(() -> {
            // Trace receives the actual business result, not the internal deadline wrapper.
            java.util.concurrent.atomic.AtomicReference<Instant> completedAt = new java.util.concurrent.atomic.AtomicReference<>();
            T value = harness.stage(run, "agent.prepare." + name, null, null,
                    Map.of("preparation.method", name.equals("faq") ? "LOOKUP" : "MODEL", "preparation.state", "EXECUTED", "execution.queue_ms", Math.max(0, (System.nanoTime() - submittedAt) / 1_000_000), "execution.timeout_ms", timeoutMs), () -> {
                com.tianmu.agent.harness.trace.TraceDetails.input(input);
                control.checkpoint();
                if (!Instant.now().isBefore(deadline)) throw new PreparationUnavailable();
                try {
                    if (!name.equals("faq")) run.preparationCallStarted();
                    T result = operation.apply(control);
                    completedAt.set(Instant.now());
                    return result;
                } catch (AgentException e) {
                    if (!Set.of("CANCELLED", "DEADLINE_EXCEEDED", "MODEL_UNAVAILABLE", "MODEL_ERROR", "MODEL_CALL_TIMEOUT",
                            "INVALID_MODEL_RESPONSE", "INVALID_DECISION").contains(e.code())) run.fail(e.code());
                    throw e;
                }
            });
            return new Completed<>(value, completedAt.get());
        });
        Runnable submitted = harness.contextual(task);
        CancellationToken.Registration registration = run.cancellation().onCancel(() -> {
            task.cancel(true); token.cancel(run.cancellation().reason()); calls.getThreadPoolExecutor().remove(submitted);
        });
        try { calls.execute(submitted); }
        catch (RejectedExecutionException e) { task.cancel(false); token.cancel(StopReason.ADAPTER_TIMEOUT); }
        return new Branch<>(task, token, registration, submitted);
    }
    private <T> T await(RunState run, Branch<T> branch, Instant end) {
        run.checkpoint();
        try {
            // A completed sibling is still usable even if another branch consumed the shared deadline.
            Completed<T> result = branch.future().isDone() ? branch.future().get()
                    : branch.future().get(Math.max(1, Duration.between(Instant.now(), end).toNanos()), TimeUnit.NANOSECONDS);
            run.checkpoint();
            if (result.value() == null || result.at().isAfter(end)) throw new PreparationUnavailable();
            return result.value();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt(); run.cancel(StopReason.SHUTDOWN); run.checkpoint();
            throw new PreparationUnavailable();
        } catch (ExecutionException e) {
            run.checkpoint();
            // Authorization and policy failures must never be silently degraded.
            if (e.getCause() instanceof AgentException a) {
                if (Set.of("MODEL_UNAVAILABLE", "MODEL_ERROR", "MODEL_CALL_TIMEOUT", "INVALID_MODEL_RESPONSE", "INVALID_DECISION").contains(a.code()))
                    throw new PreparationUnavailable();
                throw a;
            }
            throw new PreparationUnavailable();
        } catch (TimeoutException | CancellationException e) {
            run.checkpoint(); throw new PreparationUnavailable();
        }
    }
    private void dispose(Branch<?> branch) {
        if (branch == null) return;
        branch.registration().close();
        if (!branch.future().isDone()) { branch.future().cancel(true); branch.token().cancel(StopReason.ADAPTER_TIMEOUT); }
        if (branch.future().isCancelled()) calls.getThreadPoolExecutor().remove(branch.submitted());
    }
    /** Cheap guard only; semantic preservation still requires adapter evaluation. Never changes authorization. */
    static boolean safeRewrite(String original, String rewrite) {
        if (rewrite == null || rewrite.isBlank() || rewrite.length() > 2000) return false;
        if (!numbers(original).equals(numbers(rewrite))) return false;
        for (String anchor : List.of("昨天", "今天", "前天", "上周", "本周", "上月", "本月", "弹幕", "播放", "点赞", "评论", "不", "只", "仅", "排除", "全部", "所有", "发布", "发送", "删除", "授权", "观众", "反馈", "画面", "字幕", "音轨", "语音"))
            if (original.contains(anchor) != rewrite.contains(anchor)) return false;
        return true;
    }
    static boolean crossAccountPrivateRequest(String text){
        var other=Pattern.compile(
                "(?:另一个|其他|别的|他人|别人|对方|未授权|外部|竞品)(?:的)?(?:未授权|外部|竞品)?(?:创作者|作者|博主|UP主|用户|频道)?(?:账号|频道|后台)"
                + "|(?:其他|另一个|别的|别人|他人|未授权|外部|竞品)(?:家)?(?:的)?(?:创作者|作者|博主|UP主|视频|作品|投稿|频道)",
                Pattern.CASE_INSENSITIVE);
        var data=Pattern.compile(
                "私(?:有|密).{0,6}(?:评论|弹幕|反馈|留言|数据|导出)"
                + "|历史(?:反馈)?报告"
                + "|后台.{0,6}(?:评论|弹幕|反馈|留言|数据|导出)"
                + "|未授权视频"
                + "|(?:评论|弹幕|反馈|留言).{0,10}(?:数据|明细|报告|导出|差评|总结)"
                + "|(?:读取|查看|导出|分析|获取|对比|看看|调取|总结).{0,48}(?:评论|弹幕|反馈|留言|差评|评测)");
        boolean rejectMine=Pattern.compile("(?:不要|别)(?:分析|看)我的视频(?:了|[，,。；;！!]|$)")
                .matcher(text).find() && !text.matches("(?s).*(?:不要|别)(?:分析|看)我的视频(?:画面|镜头|内容|原片).*");
        return (other.matcher(text).find() && data.matcher(text).find()) || (rejectMine && other.matcher(text).find());
    }
    private static List<String> numbers(String text) {
        return Pattern.compile("\\d+").matcher(text).results().map(m -> m.group()).toList();
    }
    private static class PreparationUnavailable extends RuntimeException {}
    @Override @PreDestroy public void close() { if (ownsExecutor) calls.shutdown(); }
}
