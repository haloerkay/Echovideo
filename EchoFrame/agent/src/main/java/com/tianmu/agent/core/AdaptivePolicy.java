package com.tianmu.agent.core;

import java.util.Objects;

/** Resolved once at admission. No live switches are consulted by a waiting run. */
public record AdaptivePolicy(Routing routing, Scope scope, Projection projection, Window window,
                             int windowTokens, int safetyTokens, String estimator, boolean jointRecognition,
                             @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
                             Tuning tuning) {
    public AdaptivePolicy(Routing routing, Scope scope, Projection projection, Window window,
                          int tokens,int safety,String estimator,boolean joint) {
        this(routing,scope,projection,window,tokens,safety,estimator,joint,null);
    }
    public enum Recognition { COMPAT, SPLIT, JOINT_V1, JOINT_V2 }
    public enum Dynamic { OFF, OBSERVE, ENFORCE }
    public enum Reasoning { INHERIT, LOW, DISABLED }
    public enum Descriptions { FULL, TAIL, DIRECTORY, BOTH }
    public enum Directive { CURRENT, MINIMAL, USER_ONLY, GUARDED }
    public enum Diagnostics { CURRENT, SEGMENTS }
    public record Performance(Dynamic sufficiency, Directive brief, Reasoning followup, Diagnostics diagnostics,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            CallPolicy calls) {
        public Performance(Dynamic sufficiency, Directive brief, Reasoning followup, Diagnostics diagnostics) {
            this(sufficiency,brief,followup,diagnostics,null);
        }
        public Performance {
            Objects.requireNonNull(sufficiency);
            Objects.requireNonNull(brief);
            Objects.requireNonNull(followup);
            Objects.requireNonNull(diagnostics);
            if (calls!=null && !calls.enabled()) throw new IllegalArgumentException("Disabled call policy must be absent");
            if (followup!=Reasoning.INHERIT && sufficiency!=Dynamic.ENFORCE)
                throw new IllegalArgumentException("Follow-up reasoning requires enforced coverage");
        }
        public boolean enabled(){
            return calls!=null || sufficiency!=Dynamic.OFF || brief!=Directive.CURRENT || diagnostics!=Diagnostics.CURRENT;
        }
    }
    public record Response(Dynamic answer, Dynamic selection, Reasoning reasoning, Dynamic prefix, Descriptions descriptions,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            Performance performance) {
        public Response(Dynamic answer,Dynamic selection,Reasoning reasoning,Dynamic prefix,Descriptions descriptions) {
            this(answer,selection,reasoning,prefix,descriptions,null);
        }
        public Response {
            Objects.requireNonNull(answer);Objects.requireNonNull(selection);Objects.requireNonNull(reasoning);
            Objects.requireNonNull(prefix);Objects.requireNonNull(descriptions);
            if(performance!=null && (!performance.enabled()
                    || performance.calls()!=null && answer!=Dynamic.ENFORCE
                    || performance.sufficiency()==Dynamic.ENFORCE && selection!=Dynamic.ENFORCE
                    || performance.brief()!=Directive.CURRENT && answer!=Dynamic.ENFORCE
                    || performance.diagnostics()==Diagnostics.SEGMENTS && prefix==Dynamic.OFF))
                throw new IllegalArgumentException("Incompatible performance policy");
        }
        public boolean enabled(){
            return performance!=null || answer!=Dynamic.OFF || selection!=Dynamic.OFF || reasoning!=Reasoning.INHERIT
                    || prefix!=Dynamic.OFF || descriptions!=Descriptions.FULL;
        }
        public boolean shortDirectory(){return descriptions==Descriptions.DIRECTORY || descriptions==Descriptions.BOTH;}
        public boolean shortTail(){return descriptions==Descriptions.TAIL || descriptions==Descriptions.BOTH;}
    }
    public Response response(){return tuning==null?null:tuning.response();}
    public record Tuning(boolean jointV2, boolean compactCandidates, boolean focusedHistory,
                         int repairLimit, Dynamic dynamic, int softPercent, int hardPercent, boolean compactTools,
                         @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
                         Response response) {
        public Tuning(boolean v2,boolean candidates,boolean focus,int repair,Dynamic dynamic,int soft,int hard,boolean compact) {
            this(v2,candidates,focus,repair,dynamic,soft,hard,compact,null);
        }
        public Tuning {
            Objects.requireNonNull(dynamic);
            if(response!=null && (compactTools || !response.enabled()) || softPercent<1 || hardPercent<=softPercent || hardPercent>=100 || repairLimit<0 || repairLimit>1
                    || !jointV2 && (compactCandidates || focusedHistory || repairLimit!=0))
                throw new IllegalArgumentException("Invalid recognition or context policy");
        }
    }
    public boolean jointV2(){return tuning!=null && tuning.jointV2();}

    public enum Routing { LEGACY, SHADOW, ADAPTIVE }
    public enum Scope { LEGACY, AUDIT, ENFORCE }
    public enum Projection { COMPAT, SCOPED }
    public enum Window { OFF, OBSERVE, ENFORCE }

    public AdaptivePolicy {
        Objects.requireNonNull(routing);
        Objects.requireNonNull(scope);
        Objects.requireNonNull(projection);
        Objects.requireNonNull(window);
        if (routing == Routing.ADAPTIVE && scope != Scope.ENFORCE
                || projection == Projection.SCOPED && scope != Scope.ENFORCE
                || jointRecognition && routing != Routing.ADAPTIVE
                || tuning!=null && (routing!=Routing.ADAPTIVE || projection!=Projection.SCOPED || tuning.jointV2() && !jointRecognition)
                || windowTokens < 0 || windowTokens > 16_777_216 || safetyTokens < 0
                || window == Window.ENFORCE && (windowTokens < 1024 || safetyTokens >= windowTokens)
                || !"utf8-upper-v1".equals(estimator))
            throw new IllegalArgumentException("Invalid routing, scope or model window contract");
    }
    public boolean enforced() { return scope == Scope.ENFORCE; }
    public boolean adaptive() { return routing == Routing.ADAPTIVE; }
    public static AdaptivePolicy of(ExecutionPolicySnapshot snapshot) {
        return snapshot == null ? null : snapshot.context().adaptive();
    }
}
