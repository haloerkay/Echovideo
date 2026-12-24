package com.tianmu.agent.core;

import java.util.Objects;

/** Host instructions for one model request, independent of provider syntax. */
public record ModelInstructions(ToolChoice toolChoice, String toolName, String requiredAction, boolean parallelToolCalls,
        @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
        AdaptivePolicy.Reasoning reasoning) {
    public ModelInstructions(ToolChoice choice,String name,String action,boolean batch){this(choice,name,action,batch,null);}
    public ModelInstructions withReasoning(AdaptivePolicy.Reasoning option){
        return new ModelInstructions(toolChoice,toolName,requiredAction,parallelToolCalls,option);
    }
    public enum ToolChoice { AUTO, REQUIRE_ANY, REQUIRE_NAMED }

    private static final ModelInstructions AUTO = new ModelInstructions(ToolChoice.AUTO, null, "", false);
    private static final ModelInstructions REQUIRE_ANY = new ModelInstructions(ToolChoice.REQUIRE_ANY, null, "", false);

    public ModelInstructions {
        Objects.requireNonNull(toolChoice);
        Objects.requireNonNull(requiredAction);
        if (toolChoice == ToolChoice.REQUIRE_NAMED ? toolName == null || toolName.isBlank() : toolName != null)
            throw new IllegalArgumentException("Only a named tool choice can specify a tool name");
        if (parallelToolCalls && toolChoice != ToolChoice.AUTO)
            throw new IllegalArgumentException("Parallel tool proposals require automatic tool choice");
    }

    public static ModelInstructions automatic() { return AUTO; }
    public static ModelInstructions requireAny() { return REQUIRE_ANY; }
    public static ModelInstructions requireNamed(String toolName, String action) {
        return new ModelInstructions(ToolChoice.REQUIRE_NAMED, toolName, action, false);
    }

    public ModelInstructions withParallelToolCalls(boolean enabled) {
        return enabled == parallelToolCalls ? this : new ModelInstructions(toolChoice, toolName, requiredAction, enabled,reasoning);
    }
}
