package com.tianmu.agent.preparation;

import java.time.Duration;
import com.tianmu.agent.core.AdaptivePolicy.Recognition;
import com.tianmu.agent.core.AdaptivePolicy.Routing;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

@ConfigurationProperties("agent.preparation")
public record PreparationPolicy(@DefaultValue("300ms") Duration faqTimeout,
                                @DefaultValue("8s") Duration understandingTimeout,
                                @DefaultValue("8s") Duration emotionTimeout,
                                @DefaultValue("8s") Duration intentTimeout,
                                @DefaultValue("false") boolean deterministicRouting,
                                @DefaultValue("true") boolean emotionEnabled,
                                @DefaultValue("true") boolean reportRuleRouting,
                                @DefaultValue("LEGACY_RULES") Mode mode,
                                @DefaultValue("true") boolean reportExecutionAcceleration,
                                @DefaultValue("LEGACY") Routing routingMode,
                                @DefaultValue("0") int adaptivePercent,
                                @DefaultValue("false") boolean jointRecognition,
                                @DefaultValue("COMPAT") Recognition recognitionMode,
                                @DefaultValue("0") int jointRepairLimit,
                                @DefaultValue("false") boolean compactCandidates,
                                @DefaultValue("false") boolean focusedHistory,
                                @DefaultValue("100") int recognitionPercent) {

    public PreparationPolicy(Duration faq,Duration understanding,Duration emotion,Duration intent,boolean rule,boolean feeling,
                             boolean reportRuleRouting,Mode mode,boolean acceleration) {
        this(faq,understanding,emotion,intent,rule,feeling,reportRuleRouting,mode,acceleration,Routing.LEGACY,0,false,Recognition.COMPAT,0,false,false,100);
    }
    public PreparationPolicy(Duration faq,Duration understanding,Duration emotion,Duration intent,boolean rule,boolean feeling,
                             Routing routing,int percent,boolean joint,Recognition recognition,int repair,boolean compact,boolean focused,int rollout) {
        this(faq,understanding,emotion,intent,rule,feeling,false,Mode.LEGACY_RULES,false,routing,percent,joint,recognition,repair,compact,focused,rollout);
    }
    public PreparationPolicy(Duration faq,Duration understanding,Duration emotion,Duration intent,boolean rule,boolean feeling,
                             Routing routing,int percent,boolean joint) {
        this(faq,understanding,emotion,intent,rule,feeling,routing,percent,joint,Recognition.COMPAT,0,false,false,100);
    }
    public Recognition recognition() {
        return recognitionMode==Recognition.COMPAT ? (jointRecognition?Recognition.JOINT_V1:Recognition.SPLIT) : recognitionMode;
    }
    public enum Mode { AI_FIRST, LEGACY_RULES, RULE_ONLY }

    public boolean aiFirst() { return mode == Mode.AI_FIRST && !deterministicRouting; }

    public PreparationPolicy(Duration faq, Duration understanding, Duration emotion, Duration intent,
                             boolean deterministicRouting, boolean emotionEnabled, boolean reportRuleRouting) {
        this(faq, understanding, emotion, intent, deterministicRouting, emotionEnabled, reportRuleRouting,
                Mode.LEGACY_RULES, reportRuleRouting);
    }
    public PreparationPolicy(Duration faq, Duration understanding, Duration emotion, Duration intent,
                             boolean deterministicRouting, boolean emotionEnabled) {
        this(faq, understanding, emotion, intent, deterministicRouting, emotionEnabled, false);
    }
    /** Retains the model-first behavior of explicitly constructed legacy pipelines. */
    public PreparationPolicy(Duration faq, Duration understanding, Duration emotion, Duration intent) { this(faq, understanding, emotion, intent, false, true); }
    public PreparationPolicy(Duration faq, Duration understanding, Duration emotion) { this(faq, understanding, emotion, understanding); }
    public PreparationPolicy(Duration faq, Duration understanding) { this(faq, understanding, understanding); }
    @org.springframework.boot.context.properties.bind.ConstructorBinding
    public PreparationPolicy {
        java.util.Objects.requireNonNull(mode);
        deterministicRouting = deterministicRouting || mode == Mode.RULE_ONLY;
        if(recognitionMode==null || recognitionPercent<0 || recognitionPercent>100 || jointRepairLimit<0 || jointRepairLimit>1
                || jointRecognition && recognitionMode!=Recognition.COMPAT && recognitionMode!=Recognition.JOINT_V1
                || recognitionMode!=Recognition.JOINT_V2 && (jointRepairLimit>0 || compactCandidates || focusedHistory)
                || (recognitionMode==Recognition.JOINT_V2 || recognitionMode==Recognition.JOINT_V1) && routingMode!=Routing.ADAPTIVE
                || routingMode==null || adaptivePercent<0 || adaptivePercent>100
                || deterministicRouting && routingMode!=Routing.LEGACY || jointRecognition && routingMode!=Routing.ADAPTIVE)
            throw new IllegalArgumentException("Invalid preparation experiment");
        for (Duration value : new Duration[]{faqTimeout, understandingTimeout, emotionTimeout, intentTimeout})
            if (value == null || value.toMillis() < 1 || value.compareTo(Duration.ofSeconds(30)) > 0)
                throw new IllegalArgumentException("Preparation timeout must be 1ms..30s");
    }
}
