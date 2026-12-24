package com.tianmu.agent.model.deepseek;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.ExecutionPolicySnapshot.Context;
import com.tianmu.agent.core.ModelInstructions.ToolChoice;
import com.tianmu.agent.model.ModelPort;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.runtime.control.*;
import com.fasterxml.jackson.databind.*;
import java.time.*;
import java.util.*;
import java.util.stream.Stream;
import static com.tianmu.agent.model.deepseek.StructuredModelOutput.*;

public final class DeepSeekHarnessModel implements ModelPort {
    private final DeepSeekClient client;
    private final DeepSeekProperties config;
    private final ObjectMapper mapper;
    private final String systemPrompt;
    private final PromptCatalog prompts;
    public DeepSeekHarnessModel(DeepSeekClient client, DeepSeekProperties config, ObjectMapper mapper, PromptCatalog prompts) {
        this.client = client; this.config = config; this.mapper = mapper;this.prompts=prompts;
        systemPrompt = prompts.text("harness.system");
    }
    public boolean streamsText(){return true;}
    public String modelName() { return config.harnessModel(); }
    public Decision decide(ModelContext context) {
        return decide(context, new CallControl(Instant.now().plusSeconds(30), new CancellationToken()));
    }
    static com.tianmu.agent.core.ModelInstructions instructionsFor(ModelContext context,CallControl control) {
        var base=context.instructions();
        var frozen=control.frozenContext();
        var plan=com.tianmu.agent.core.ResponsePlan.of(context.preparation());
        if(frozen==null || frozen.adaptive()==null || frozen.adaptive().response()==null
                || plan==null || !plan.simpleDefinition() || !context.preparation().light() || context.finalizing()
                || !context.observations().isEmpty() || base.toolChoice()!=ToolChoice.AUTO
                || context.availableTools().stream().anyMatch(t->!t.name().equals("ask_clarification")))return base;
        return base.withReasoning(frozen.adaptive().response().reasoning());
    }
    public Decision decide(ModelContext context, CallControl control) {
        var plan = ResolvedCallPlan.choose(control,config,instructionsFor(context,control));
        var instructions = plan.instructions();
        String action = instructions.requiredAction();
        String projection = client.harnessProjection(control);
        boolean legacy=Context.LEGACY_PROJECTION.equals(projection);
        String instruction=legacy && !action.isEmpty()?systemPrompt+"\n"+action:systemPrompt;
        var tools = toolDefinitions(context, projection);
        JsonNode result=prompts.trace("harness.system",context.finalizing()?"FINALIZE":instructions.toolChoice()==ToolChoice.AUTO?"NATIVE_TOOLS":"RESOURCE_REQUIRED",instruction,List.of(),
                ()->client.plannedRequest(instruction,context,control,action,tools,plan));
        try {
            if(result.path("tool_calls").isArray()) {
                var calls=result.path("tool_calls");
                if(calls.isEmpty() || calls.size()>4)throw new IllegalArgumentException("Native call batch too large");
                var parsed=new ArrayList<ToolCall>();Set<String> ids=new HashSet<>();String group=calls.size()>1?text(calls.get(0),"id"):null;
                for(var nativeCall:calls) {
                    var call=nativeCall.path("function");String name=text(call,"name"),id=text(nativeCall,"id");
                    if(!"function".equals(text(nativeCall,"type")) || id.length()>160 || !id.matches("[A-Za-z0-9_.:-]+") || !ids.add(id)
                            || context.availableTools().stream().noneMatch(t->t.name().equals(name)))throw new IllegalArgumentException("Unknown native tool");
                    var args=client.toolArguments(text(call,"arguments"));
                    parsed.add(new ToolCall(name,mapper.convertValue(args,new com.fasterxml.jackson.core.type.TypeReference<Map<String,Object>>(){}),id,group,result.path("content").asText(""),result.hasNonNull("reasoning_content")?result.path("reasoning_content").asText():null));
                }
                return new Decision(Kind.TOOL,parsed.get(0),null,null,parsed.subList(1,parsed.size()));
            }
            String content=text(result,"content").strip();
            if(content.contains("<｜｜DSML｜｜"))throw new IllegalArgumentException("Tool syntax in text response");
            if(!content.startsWith("{") && !content.startsWith("[")) {
                // The host attaches only evidence actually admitted in this run; the model need not copy opaque IDs.
                var ids=context.observations().stream().flatMap(r->r.allEvidenceIds().stream()).distinct().toList();
                return Decision.answer(content,ids);
            }
            result=client.toolArguments(content);
            return switch (text(result, "kind")) {
                case "CLARIFY" -> { fields(result, "kind", "clarification"); yield Decision.clarify(text(result, "clarification")); }
                case "ANSWER" -> {
                    fields(result, "kind", "answer"); JsonNode answer = result.path("answer"); fields(answer, "text", "evidenceIds");
                    if (!answer.path("evidenceIds").isArray()) throw new IllegalArgumentException("Invalid evidence IDs");
                    List<String> ids = new ArrayList<>();
                    for (JsonNode id : answer.path("evidenceIds")) { if (!id.isTextual()) throw new IllegalArgumentException("Invalid evidence ID"); ids.add(id.textValue()); }
                    yield Decision.answer(text(answer, "text"), ids);
                }
                default -> throw new IllegalArgumentException("Unknown decision");
            };
        } catch (RuntimeException e) { throw new AgentException("INVALID_DECISION", "Invalid structured model decision"); }
    }

    private List<ToolDefinition> toolDefinitions(ModelContext context, String projection) {
        var available = context.availableTools();
        if (Context.LEGACY_PROJECTION.equals(projection)) return available;
        var order = context.capabilities().toolOrder();
        if (Context.usesStableToolOrder(projection) && order != null) {
            var byName = new LinkedHashMap<String, ToolDefinition>();
            available.forEach(tool -> byName.put(tool.name(), tool));
            var ordered = new ArrayList<ToolDefinition>();
            Stream.concat(order.publicTools().stream(), order.skillTools().stream())
                    .map(byName::remove).filter(Objects::nonNull).forEach(ordered::add);
            ordered.addAll(byName.values());
            return ordered;
        }
        var publicNames = new HashSet<String>();
        context.capabilities().publicTools().forEach(tool -> publicNames.add(tool.name()));
        return available.stream().sorted(Comparator.comparing((ToolDefinition tool) -> !publicNames.contains(tool.name()))
                .thenComparing(ToolDefinition::name)).toList();
    }
}
