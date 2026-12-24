package com.tianmu.agent.model;

import com.tianmu.agent.core.AdaptivePolicy.*;
import com.tianmu.agent.core.CallPolicy;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/** Byte limits are deterministic; they are not a provider-specific token count. */
@ConfigurationProperties("agent.context")
public record ContextPolicy(@DefaultValue("98304") int maxInputBytes,
                            @DefaultValue("16384") int maxHistoryBytes,
                            @DefaultValue("4") int recentMaxMessages,
                            @DefaultValue("8192") int recentMaxBytes,
                            @DefaultValue("true") boolean tailProjectionEnabled,
                            @DefaultValue("LEGACY") Scope scopeMode,
                            @DefaultValue("COMPAT") Projection projectionMode,
                            @DefaultValue("OFF") Window windowMode,
                            @DefaultValue("0") int windowTokens,
                            @DefaultValue("512") int safetyTokens,
                            @DefaultValue("OFF") Dynamic dynamicMode,
                            @DefaultValue("70") int softPercent,
                            @DefaultValue("85") int hardPercent,
                            @DefaultValue("false") boolean compactTools,
                            @DefaultValue("OFF") Dynamic answerMode,
                            @DefaultValue("OFF") Dynamic selectionMode,
                            @DefaultValue("INHERIT") Reasoning simpleReasoning,
                            @DefaultValue("OFF") Dynamic prefixMode,
                            @DefaultValue("FULL") Descriptions toolDescriptions,
                            @DefaultValue("100") int responsePercent,
                            @DefaultValue("OFF") Dynamic sufficiencyMode,
                            @DefaultValue("CURRENT") Directive briefDirective,
                            @DefaultValue("INHERIT") Reasoning followupReasoning,
                            @DefaultValue("CURRENT") Diagnostics prefixDiagnostics,
                            @DefaultValue("OFF") Dynamic reasoningMode,
                            @DefaultValue("OFF") Dynamic outputMode,
                            @DefaultValue("OFF") Dynamic timingMode,
                            @DefaultValue("OFF") Dynamic skillMode,
                            @DefaultValue("INHERIT") Reasoning longReasoning,
                            @DefaultValue("4096") int longOutputTokens,
                            @DefaultValue("0") int longExtensionMillis,
                            @DefaultValue("OFF") Dynamic boundMetricMode) {
    public ContextPolicy(int input,int history,int messages,int recent,boolean tail,Scope scope,Projection projection,
                         Window window,int tokens,int safety,Dynamic dynamic,int soft,int hard,boolean compact,
                         Dynamic answer,Dynamic selection,Reasoning simple,Dynamic prefix,Descriptions descriptions,int percent,
                         Dynamic sufficiency,Directive brief,Reasoning followup,Diagnostics diagnostics) {
        this(input,history,messages,recent,tail,scope,projection,window,tokens,safety,dynamic,soft,hard,compact,
                answer,selection,simple,prefix,descriptions,percent,sufficiency,brief,followup,diagnostics,
                Dynamic.OFF,Dynamic.OFF,Dynamic.OFF,Dynamic.OFF,Reasoning.INHERIT,4096,0,Dynamic.OFF);
    }
    public ContextPolicy(int input,int history,int messages,int recent,boolean tail,Scope scope,Projection projection,
                         Window window,int tokens,int safety,Dynamic dynamic,int soft,int hard,boolean compact,
                         Dynamic answer,Dynamic selection,Reasoning simple,Dynamic prefix,Descriptions descriptions,int percent) {
        this(input,history,messages,recent,tail,scope,projection,window,tokens,safety,dynamic,soft,hard,compact,
                answer,selection,simple,prefix,descriptions,percent,Dynamic.OFF,Directive.CURRENT,Reasoning.INHERIT,Diagnostics.CURRENT);
    }
    public ContextPolicy(int input,int history,int messages,int recent,boolean tail,Scope scope,Projection projection,
                         Window window,int tokens,int safety,Dynamic dynamic,int soft,int hard,boolean compact) {
        this(input,history,messages,recent,tail,scope,projection,window,tokens,safety,dynamic,soft,hard,compact,
                Dynamic.OFF,Dynamic.OFF,Reasoning.INHERIT,Dynamic.OFF,Descriptions.FULL,100);
    }
    public Response response(){
        return response(answerMode,selectionMode,simpleReasoning,prefixMode,toolDescriptions,
                sufficiencyMode,briefDirective,followupReasoning,prefixDiagnostics,
                new CallPolicy(reasoningMode,outputMode,timingMode,skillMode,longReasoning,longOutputTokens,longExtensionMillis,boundMetricMode));
    }
    private static Response response(Dynamic answer,Dynamic selection,Reasoning simple,Dynamic prefix,Descriptions descriptions,
                                     Dynamic sufficiency,Directive brief,Reasoning followup,Diagnostics diagnostics,CallPolicy calls){
        var p=new Performance(sufficiency,brief,followup,diagnostics,calls.enabled()?calls:null);
        return new Response(answer,selection,simple,prefix,descriptions,p.enabled()?p:null);
    }
    public ContextPolicy(int input,int history,int messages,int recent,boolean tail,Scope scope,Projection projection,
                         Window window,int tokens,int safety) {
        this(input,history,messages,recent,tail,scope,projection,window,tokens,safety,Dynamic.OFF,70,85,false);
    }
    public ContextPolicy(int input,int history,int messages,int recent,boolean tail) {
        this(input,history,messages,recent,tail,Scope.LEGACY,Projection.COMPAT,Window.OFF,0,512);
    }
    public ContextPolicy(int maxInputBytes, int maxHistoryBytes, int recentMaxMessages, int recentMaxBytes) {
        this(maxInputBytes,maxHistoryBytes,recentMaxMessages,recentMaxBytes,true);
    }
    public ContextPolicy(int maxInputBytes, int maxHistoryBytes) {
        this(maxInputBytes, maxHistoryBytes, 4, 8192);
    }
    @org.springframework.boot.context.properties.bind.ConstructorBinding
    public ContextPolicy {
        var options=response(answerMode,selectionMode,simpleReasoning,prefixMode,toolDescriptions,
                sufficiencyMode,briefDirective,followupReasoning,prefixDiagnostics,
                new CallPolicy(reasoningMode,outputMode,timingMode,skillMode,longReasoning,longOutputTokens,longExtensionMillis,boundMetricMode));
        if (responsePercent<0 || responsePercent>100 || options.enabled() && (compactTools || projectionMode!=Projection.SCOPED)
                || dynamicMode==null || softPercent<1 || hardPercent<=softPercent || hardPercent>=100
                || (dynamicMode!=Dynamic.OFF || compactTools) && projectionMode!=Projection.SCOPED
                || projectionMode==Projection.SCOPED && !tailProjectionEnabled || maxInputBytes < 1024 || maxInputBytes > 4_194_304
                || maxHistoryBytes < 0 || maxHistoryBytes > maxInputBytes
                || recentMaxMessages < 0 || recentMaxMessages > 1000
                || recentMaxBytes < 0 || recentMaxBytes > 4_194_304)
            throw new IllegalArgumentException("Invalid model context limits");
    }
    public static ContextPolicy defaults() { return new ContextPolicy(98304, 16384); }
}
