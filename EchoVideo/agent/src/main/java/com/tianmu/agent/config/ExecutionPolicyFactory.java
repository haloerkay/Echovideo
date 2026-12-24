package com.tianmu.agent.config;

import com.tianmu.agent.core.ExecutionPolicySnapshot;
import com.tianmu.agent.core.AdaptivePolicy;
import com.tianmu.agent.core.AdaptivePolicy.*;
import com.tianmu.agent.model.ContextPolicy;
import com.tianmu.agent.model.RuntimeModelCatalog;
import com.tianmu.agent.preparation.PreparationPolicy;
import com.tianmu.agent.runtime.control.LoopPolicy;
import java.time.Instant;
import java.util.Map;

@org.springframework.stereotype.Component
@org.springframework.boot.context.properties.EnableConfigurationProperties({PolicySnapshotProperties.class,ContextPolicy.class})
public final class ExecutionPolicyFactory {
    private final PolicySnapshotProperties writer;
    private final LoopPolicy loop;
    private final ContextPolicy context;
    private final PreparationPolicy preparation;
    private final com.tianmu.agent.feedback.FeedbackPolicy feedback;
    private final com.tianmu.agent.application.TaskAssembler tasks;
    private final com.tianmu.agent.preparation.PreparationModelPort models;
    @org.springframework.beans.factory.annotation.Autowired
    private com.tianmu.agent.video.VideoSamplingPolicy sampling = com.tianmu.agent.video.VideoSamplingPolicy.defaults();
    public ExecutionPolicyFactory(PolicySnapshotProperties writer,LoopPolicy loop,ContextPolicy context,PreparationPolicy preparation,com.tianmu.agent.feedback.FeedbackPolicy feedback) {
        this(writer,loop,context,preparation,feedback,new com.tianmu.agent.application.TaskAssembler(new com.tianmu.agent.skill.SkillCatalog(),new com.tianmu.agent.prompt.PromptCatalog(),new com.tianmu.agent.tool.ToolCatalog()),null);
    }
    @org.springframework.beans.factory.annotation.Autowired
    public ExecutionPolicyFactory(PolicySnapshotProperties writer,LoopPolicy loop,ContextPolicy context,PreparationPolicy preparation,com.tianmu.agent.feedback.FeedbackPolicy feedback,
            com.tianmu.agent.application.TaskAssembler tasks,com.tianmu.agent.preparation.PreparationModelPort models) {
        this.writer=writer;this.loop=loop;this.context=context;this.preparation=preparation;this.feedback=feedback;
        this.tasks=tasks;this.models=models;
        if((context.response().enabled() || context.dynamicMode()!=Dynamic.OFF || context.compactTools() || preparation.recognition()==Recognition.JOINT_V2)
                && (preparation.routingMode()!=Routing.ADAPTIVE || context.projectionMode()!=Projection.SCOPED))
            throw new IllegalArgumentException("Tuned context requires adaptive scoped routing");
        if (settings(preparation.routingMode(),true,true)!=null && !writer.enabled())
            throw new IllegalArgumentException("Adaptive policies require policy snapshots");
    }
    private AdaptivePolicy settings(Routing mode,boolean selected,boolean responseSelected) {
        if(mode==Routing.LEGACY && context.scopeMode()==Scope.LEGACY
                && context.projectionMode()==Projection.COMPAT && context.windowMode()==Window.OFF) return null;
        boolean enabled=mode==Routing.ADAPTIVE && selected;
        boolean v2=enabled && preparation.recognition()==Recognition.JOINT_V2;
        var response=responseSelected && context.response().enabled()?context.response():null;
        var tuning=mode==Routing.ADAPTIVE && (v2 || response!=null || context.dynamicMode()!=Dynamic.OFF || context.compactTools())
                ?new Tuning(v2,v2 && preparation.compactCandidates(),v2 && preparation.focusedHistory(),
                    v2?preparation.jointRepairLimit():0,context.dynamicMode(),context.softPercent(),context.hardPercent(),context.compactTools(),response)
                :null;
        return new AdaptivePolicy(mode,context.scopeMode(),context.projectionMode(),context.windowMode(),
                context.windowTokens(),context.safetyTokens(),"utf8-upper-v1",enabled && preparation.recognition()!=Recognition.SPLIT,tuning);
    }
    public ExecutionPolicySnapshot capture(Instant acceptedAt,RuntimeModelCatalog.Choice model) {
        return capture(acceptedAt,model,new java.util.UUID(0,0));
    }
    public ExecutionPolicySnapshot capture(Instant acceptedAt,RuntimeModelCatalog.Choice model,java.util.UUID session) {
        if(!writer.enabled())return null;
        var deadline=acceptedAt.plus(loop.requestTimeout());
        Routing mode=preparation.routingMode();
        if(mode==Routing.ADAPTIVE && Math.floorMod(session.hashCode(),100)>=preparation.adaptivePercent())mode=Routing.SHADOW;
        var features=settings(mode,Math.floorMod(("recognition/"+session).hashCode(),100)<preparation.recognitionPercent(),
                Math.floorMod(("response/"+session).hashCode(),100)<context.responsePercent());
        boolean tuned=features!=null && features.tuning()!=null;
        boolean planned=tuned && features.response()!=null;
        boolean optimized=planned && features.response().performance()!=null;
        boolean calls=optimized && features.response().performance().calls()!=null;
        boolean scoped=context.projectionMode()==Projection.SCOPED;
        String projection = optimized ? ExecutionPolicySnapshot.Context.OPTIMIZED_PROJECTION : planned ? ExecutionPolicySnapshot.Context.PLANNED_PROJECTION : scoped ? ExecutionPolicySnapshot.Context.SCOPED_PROJECTION : context.tailProjectionEnabled() ? ExecutionPolicySnapshot.Context.CURRENT_PROJECTION
                : ExecutionPolicySnapshot.Context.LEGACY_PROJECTION;
        String preparationRevision = models == null ? "preparation-v1" : models.effectiveRevision(projection,features,preparation);
        return new ExecutionPolicySnapshot(features==null?"1":calls?"6":optimized?"5":planned?"4":tuned?"3":"2",features==null?"agent-execution-v1":calls?"agent-execution-v6":optimized?"agent-execution-v5":planned?"agent-execution-v4":tuned?"agent-execution-v3":"agent-execution-v2",null,acceptedAt,deadline,deadline,"PREPARATION",
            new ExecutionPolicySnapshot.Foreground(loop.maxModelCalls(),loop.maxTokens(),loop.tokenReservation(),loop.maxTurns(),loop.maxTurns(),loop.consecutiveToolFailures(),loop.finalizeEnabled(),"analysis-turns-v1"),
            new ExecutionPolicySnapshot.Timeouts(loop.modelTimeout().toMillis(),loop.toolTimeout().toMillis(),loop.finalizeTimeout().toMillis(),120000,
                preparation.faqTimeout().toMillis(),preparation.understandingTimeout().toMillis(),preparation.emotionTimeout().toMillis(),preparation.intentTimeout().toMillis(),preparation.deterministicRouting(),preparation.emotionEnabled(),preparation.reportRuleRouting()?Boolean.TRUE:null,
                preparation.mode().name(), preparation.reportExecutionAcceleration()),
            new ExecutionPolicySnapshot.Context(context.maxInputBytes(),context.maxHistoryBytes(),context.recentMaxMessages(),context.recentMaxBytes(),"1.0",
                    projection,calls?"slots-v6":optimized?"slots-v5":planned?"slots-v4":tuned?"slots-v3":scoped?"slots-v2":"slots-v1",new com.tianmu.agent.core.VideoContent.Sampling(
                            com.tianmu.agent.core.VideoContent.Sampling.DURATION_BANDS, sampling.shortFrames(), sampling.mediumFrames()),features),
            new ExecutionPolicySnapshot.Business(feedback.timeout().toMillis(),"conditions-v1","completion-v1",tasks==null?Map.of():tasks.resourceVersions()),
            model==null?new ExecutionPolicySnapshot.Model("host-default","host-default","host-v1","chat-native-v1",preparationRevision):
                new ExecutionPolicySnapshot.Model(model.id(),model.model(),model.revision(),"chat-native-v1",preparationRevision)).signed();
    }
}
