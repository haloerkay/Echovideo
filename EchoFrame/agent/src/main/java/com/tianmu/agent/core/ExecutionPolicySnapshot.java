package com.tianmu.agent.core;

import java.time.Instant;
import java.util.*;

/** Durable scalar policy, separate from usage counters and live authorization. Contains no secrets. */
public record ExecutionPolicySnapshot(String schemaVersion,String semanticsVersion,String contentHash,
        Instant acceptedAt,Instant initialDeadline,Instant effectiveDeadline,String windowReason,
        Foreground foreground,Timeouts timeouts,Context context,Business business,Model model) {
    public record Foreground(int maxCalls,long tokenLimit,long tokenReservation,int configuredTurns,int effectiveTurns,
            int consecutiveFailures,boolean finalizeEnabled,String turnRuleVersion) {}
    public record Timeouts(long modelMillis,long toolMillis,long finalizeMillis,long videoToolMillis,long faqMillis,
            long understandingMillis,long emotionMillis,long intentMillis,boolean deterministicRouting,boolean emotionEnabled,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            Boolean reportRuleRouting,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            String preparationMode,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            Boolean reportExecutionAcceleration) {
        public Timeouts(long modelMillis,long toolMillis,long finalizeMillis,long videoToolMillis,long faqMillis,
                long understandingMillis,long emotionMillis,long intentMillis,boolean deterministicRouting,
                boolean emotionEnabled,Boolean reportRuleRouting) {
            this(modelMillis,toolMillis,finalizeMillis,videoToolMillis,faqMillis,understandingMillis,
                    emotionMillis,intentMillis,deterministicRouting,emotionEnabled,reportRuleRouting,null,null);
        }
        public boolean reportAccelerationEnabled() {
            return Boolean.TRUE.equals(reportExecutionAcceleration == null ? reportRuleRouting : reportExecutionAcceleration);
        }
    }
    public record Context(int maxInputBytes,int maxHistoryBytes,int recentMessages,int recentBytes,
            String envelopeVersion,String projectionVersion,String slotPolicyVersion,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            VideoContent.Sampling videoSampling,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) AdaptivePolicy adaptive) {
        public Context(int maxInputBytes,int maxHistoryBytes,int recentMessages,int recentBytes,
                       String envelopeVersion,String projectionVersion,String slotPolicyVersion) {
            this(maxInputBytes,maxHistoryBytes,recentMessages,recentBytes,envelopeVersion,projectionVersion,slotPolicyVersion,null,null);
        }
        public Context(int maxInputBytes,int maxHistoryBytes,int recentMessages,int recentBytes,
                       String envelopeVersion,String projectionVersion,String slotPolicyVersion,VideoContent.Sampling videoSampling) {
            this(maxInputBytes,maxHistoryBytes,recentMessages,recentBytes,envelopeVersion,projectionVersion,slotPolicyVersion,videoSampling,null);
        }
        public static final String OPTIMIZED_PROJECTION = "chat_native_v11";
        public static final String PLANNED_PROJECTION = "chat_native_v10";
        public static boolean scoped(String projection){
            return SCOPED_PROJECTION.equals(projection) || PLANNED_PROJECTION.equals(projection) || OPTIMIZED_PROJECTION.equals(projection);
        }
        public static final String SCOPED_PROJECTION = "chat_native_v9";
        public static final String LEGACY_PROJECTION = "chat_native_v1";
        public static final String PREVIOUS_PROJECTION = "chat_native_v2";
        public static final String DATE_TAIL_PROJECTION = "chat_native_v3";
        public static final String STABLE_TOOL_ORDER_PROJECTION = "chat_native_v4";
        public static final String PREVIOUS_COMPACT_PROJECTION = "chat_native_v7";
        public static final String CURRENT_PROJECTION = "chat_native_v8";
        public static boolean usesDateTail(String projection) {
            return DATE_TAIL_PROJECTION.equals(projection) || usesStableToolOrder(projection);
        }
        public static boolean usesStableToolOrder(String projection) {
            return STABLE_TOOL_ORDER_PROJECTION.equals(projection) || usesCompactPreparation(projection);
        }
        public static boolean usesCompactPreparation(String projection) {
            return PREVIOUS_COMPACT_PROJECTION.equals(projection) || CURRENT_PROJECTION.equals(projection) || scoped(projection);
        }
    }
    public record Business(long reportWindowMillis,String conditionsVersion,String completionVersion,Map<String,String> resources) {
        public Business { resources=Map.copyOf(resources); }
    }
    public record Model(String id,String name,String revision,String adapterVersion,String preparationRevision) {}
    public ExecutionPolicySnapshot {
        Objects.requireNonNull(acceptedAt);Objects.requireNonNull(initialDeadline);Objects.requireNonNull(effectiveDeadline);
        Objects.requireNonNull(foreground);Objects.requireNonNull(timeouts);Objects.requireNonNull(context);Objects.requireNonNull(business);Objects.requireNonNull(model);
    }
    private String calculatedHash() {
        try {
            var data=new TreeMap<String,Object>();data.put("schema",schemaVersion);data.put("semantics",semanticsVersion);
            data.put("accepted",acceptedAt.toString());data.put("initial",initialDeadline.toString());data.put("effective",effectiveDeadline.toString());
            data.put("window",windowReason);data.put("foreground",foreground);data.put("timeouts",timeouts);data.put("context",context);data.put("business",business);data.put("model",model);
            var json=new com.fasterxml.jackson.databind.ObjectMapper().enable(com.fasterxml.jackson.databind.SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);
            return HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(json.writeValueAsBytes(data)));
        } catch(Exception e){throw new IllegalStateException("Cannot hash execution policy",e);}
    }
    public ExecutionPolicySnapshot signed() {
        return new ExecutionPolicySnapshot(schemaVersion,semanticsVersion,calculatedHash(),acceptedAt,initialDeadline,effectiveDeadline,windowReason,foreground,timeouts,context,business,model);
    }
    public void verify() {
        var features=context.adaptive();
        boolean scoped=features!=null && features.projection()==AdaptivePolicy.Projection.SCOPED;
        boolean tuned=features!=null && features.tuning()!=null;
        boolean planned=tuned && features.response()!=null;
        boolean optimized=planned && features.response().performance()!=null;
        boolean calls=optimized && features.response().performance().calls()!=null;
        if(!(features==null ? "1".equals(schemaVersion) && "agent-execution-v1".equals(semanticsVersion)
                : (calls ? "6".equals(schemaVersion) && "agent-execution-v6".equals(semanticsVersion)
                         : optimized ? "5".equals(schemaVersion) && "agent-execution-v5".equals(semanticsVersion)
                : planned ? "4".equals(schemaVersion) && "agent-execution-v4".equals(semanticsVersion)
                         : tuned ? "3".equals(schemaVersion) && "agent-execution-v3".equals(semanticsVersion)
                         : "2".equals(schemaVersion) && "agent-execution-v2".equals(semanticsVersion))
                && (!timeouts.deterministicRouting() || features.routing()==AdaptivePolicy.Routing.LEGACY))
                || scoped!=Context.scoped(context.projectionVersion())
                || optimized!=Context.OPTIMIZED_PROJECTION.equals(context.projectionVersion())
                || (planned && !optimized)!=Context.PLANNED_PROJECTION.equals(context.projectionVersion())
                || !"analysis-turns-v1".equals(foreground.turnRuleVersion()) || !"1.0".equals(context.envelopeVersion())
                || !(Context.LEGACY_PROJECTION.equals(context.projectionVersion())
                     || Context.PREVIOUS_PROJECTION.equals(context.projectionVersion())
                     || Context.usesDateTail(context.projectionVersion()))
                || !(calls?"slots-v6":optimized?"slots-v5":planned?"slots-v4":tuned?"slots-v3":scoped?"slots-v2":"slots-v1").equals(context.slotPolicyVersion())
                || !"conditions-v1".equals(business.conditionsVersion()) || !"completion-v1".equals(business.completionVersion())
                || !"chat-native-v1".equals(model.adapterVersion()))throw new AgentException("POLICY_VERSION_UNAVAILABLE","Execution policy version is unavailable");
        if(!Objects.equals(contentHash,calculatedHash()) || !initialDeadline.isAfter(acceptedAt) || !effectiveDeadline.isAfter(acceptedAt)
                || initialDeadline.isBefore(acceptedAt.plusMillis(1)) || initialDeadline.isAfter(acceptedAt.plusMillis(600000))
                || foreground.maxCalls()<1 || foreground.maxCalls()>500 || foreground.tokenLimit()<0 || foreground.tokenReservation()<1 || foreground.tokenReservation()>1000000000L
                || foreground.configuredTurns()<1 || foreground.configuredTurns()>100 || foreground.effectiveTurns()<1 || foreground.effectiveTurns()>100
                || foreground.consecutiveFailures()<1 || foreground.consecutiveFailures()>10
                || invalidMillis(timeouts.modelMillis(),600000) || invalidMillis(timeouts.toolMillis(),600000) || invalidMillis(timeouts.finalizeMillis(),600000) || invalidMillis(timeouts.videoToolMillis(),600000)
                || invalidMillis(timeouts.faqMillis(),30000) || invalidMillis(timeouts.understandingMillis(),30000) || invalidMillis(timeouts.emotionMillis(),30000) || invalidMillis(timeouts.intentMillis(),30000)
                || context.maxInputBytes()<1024 || context.maxInputBytes()>4194304 || context.maxHistoryBytes()<0 || context.maxHistoryBytes()>context.maxInputBytes()
                || context.recentMessages()<0 || context.recentMessages()>1000 || context.recentBytes()<0 || context.recentBytes()>4194304
                || business.reportWindowMillis()<60000 || business.reportWindowMillis()>21600000
                || model.id()==null || model.name()==null || model.revision()==null || model.preparationRevision()==null
                || !Set.of("PREPARATION","STANDARD","FEEDBACK").contains(Objects.toString(windowReason,""))
                || ("STANDARD".equals(windowReason) || "PREPARATION".equals(windowReason)) && !effectiveDeadline.equals(initialDeadline)
                || "FEEDBACK".equals(windowReason) && !effectiveDeadline.equals(acceptedAt.plusMillis(business.reportWindowMillis())))
            throw new AgentException("POLICY_SNAPSHOT_INVALID","Execution policy integrity is invalid");
    }
    private static boolean invalidMillis(long value,long maximum){return value<1 || value>maximum;}
    public ExecutionPolicySnapshot finalized(Instant deadline,String reason,int turns,Map<String,String> resources) {
        var f=foreground;
        return new ExecutionPolicySnapshot(schemaVersion,semanticsVersion,null,acceptedAt,initialDeadline,deadline,reason,
                new Foreground(f.maxCalls(),f.tokenLimit(),f.tokenReservation(),f.configuredTurns(),turns,f.consecutiveFailures(),f.finalizeEnabled(),f.turnRuleVersion()),
                timeouts,context,new Business(business.reportWindowMillis(),business.conditionsVersion(),business.completionVersion(),resources),model).signed();
    }
}
