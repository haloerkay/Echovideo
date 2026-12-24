package com.tianmu.agent.model;

import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.*;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.harness.trace.TraceAttributes;
import io.opentelemetry.api.trace.Span;
import java.util.*;

/** Native conversation roles; only the current decision's environment, capabilities and evidence are loaded. */
public final class HarnessContextBuilder {
    private final ObjectMapper json;
    private final ContextPolicy policy;
    private final ModelContextBuilder bounds;
    public HarnessContextBuilder(ObjectMapper json,ContextPolicy policy) {
        this.json=json.copy().findAndRegisterModules();this.policy=policy;this.bounds=new ModelContextBuilder(this.json,policy);
    }
    private String encode(Object value) {
        try { return json.writeValueAsString(value); } catch(Exception e) { throw new IllegalArgumentException("Invalid context",e); }
    }
    private int bytes(Object value) { return encode(value).getBytes(java.nio.charset.StandardCharsets.UTF_8).length; }
    private String section(String name,Object value) {
        // Data cannot close a host-defined section or impersonate another message role.
        String body=encode(value).replace("&","\\u0026").replace("<","\\u003c").replace(">","\\u003e");
        return "<"+name+">"+body+"</"+name+">";
    }
    private Map<String,Object> message(String role,String content) { return Map.of("role",role,"content",content); }
    public List<Map<String,Object>> build(String instruction,ModelContext context) {
        return build(instruction,context,"",policy.tailProjectionEnabled()
                ? ExecutionPolicySnapshot.Context.CURRENT_PROJECTION : ExecutionPolicySnapshot.Context.LEGACY_PROJECTION);
    }
    public List<Map<String,Object>> build(String instruction,ModelContext context,String requiredAction,String projection) {
        return build(instruction,context,requiredAction,projection,null,false);
    }
    public List<Map<String,Object>> build(String instruction,ModelContext context,String requiredAction,String projection,
            ContextPressure pressure,boolean compactTools) {
        return build(instruction,context,requiredAction,projection,pressure,compactTools,null);
    }
    public List<Map<String,Object>> build(String instruction,ModelContext context,String requiredAction,String projection,
            ContextPressure pressure,boolean compactTools,AdaptivePolicy.Response options) {
        boolean enforce=pressure!=null && pressure.enforce();
        List<ToolCall> calls = calls(context);
        var memory=context.memory();
        List<MemoryTypes.Message> history=new ArrayList<>(memory.recent());
        if(ConversationTopics.switchesTopic(context.message()))history.clear();
        var plan=ResponsePlan.of(context.preparation());
        boolean select=options!=null && options.selection()==AdaptivePolicy.Dynamic.ENFORCE && plan!=null;
        var selection=options!=null && options.selection()!=AdaptivePolicy.Dynamic.OFF && plan!=null
                ?ContextSelector.select(context.preparation(),memory,options.performance()!=null
                    && options.performance().sufficiency()==AdaptivePolicy.Dynamic.ENFORCE):null;
        boolean pinned=select && selection.pinned();
        if(select && "MISSING_SOURCE".equals(selection.reason()))
            throw new AgentException("MEMORY_CONTEXT_INVALIDATED","Referenced history is no longer visible");
        if(select && !ConversationTopics.switchesTopic(context.message())){
            history.clear();history.addAll(selection.history());
        }
        // A small recent window is the default; older messages remain available through read_history.
        while(!history.isEmpty() && (history.size()>policy.recentMaxMessages() || bytes(history)>Math.min(policy.recentMaxBytes(),policy.maxHistoryBytes()))) {
            if(pinned)throw new AgentException("MODEL_CONTEXT_TOO_LARGE","Required source turn exceeds the history budget");
            removeOldestTurn(history);
        }
        ObjectNode working=json.createObjectNode();working.set("tools",json.valueToTree(context.availableTools()));
        working.set("results",json.valueToTree(context.observations()));
        if(!context.finalizing()) {
            if(compactTools || options!=null && options.shortDirectory())working.put("compactTools",true);
            if(compactTools || options!=null && options.shortTail())working.put("compactTail",true);
        }
        if(options!=null && options.answer()==AdaptivePolicy.Dynamic.ENFORCE && plan!=null) {
            String directive=plan.directive(options.performance(),context.preparation().originalQuery());
            if(!directive.isEmpty())working.put("answerDirective",directive);
            TraceAttributes.apply(Span.current(),Map.of("answer.directive_bytes",directive.getBytes(java.nio.charset.StandardCharsets.UTF_8).length));
        }
        if(options!=null && options.prefix()==AdaptivePolicy.Dynamic.ENFORCE)working.put("canonical",true);
        if(select && !ConversationTopics.switchesTopic(context.message()))applySelection(working,selection);
        int schemas=bounds.deduplicateSchemas(working);
        if(ExecutionPolicySnapshot.Context.usesDateTail(projection))
            schemas+=projectSkillResults((ArrayNode)working.get("results"));
        var results=(ArrayNode)working.get("results");
        int originalBytes=bytes(results);
        boolean scoped=ExecutionPolicySnapshot.Context.scoped(projection);
        boolean canRead=!context.finalizing() && context.availableTools().stream().anyMatch(t->t.name().equals("read_result"));
        var projector=new ToolResultProjector(json);
        int compacted=projector.compact(results,canRead,scoped,false);
        NativeContextProjector.Request projected=assemble(instruction,context,history,working,calls,requiredAction,projection);
        if(selection!=null && !ConversationTopics.switchesTopic(context.message())) {
            var compare=working.deepCopy();
            if(select) {compare.remove("selectedTopic");compare.remove("previousExample");compare.remove("previousAnswer");compare.remove("selectedOnly");}
            else applySelection(compare,selection);
            var other=assemble(instruction,context,select?memory.recent():selection.history(),compare,calls,requiredAction,projection);
            int delta=(pressure==null?other.payloadBytes()-projected.payloadBytes():
                    pressure.size(other.messages()).body()-pressure.size(projected.messages()).body())*(select?1:-1);
            boolean revert=select && selection.focused() && delta<=0 && memory.recent().size()<=policy.recentMaxMessages()
                    && bytes(memory.recent())<=Math.min(policy.recentMaxBytes(),policy.maxHistoryBytes());
            if(revert){
                working=compare;history=new ArrayList<>(memory.recent());projected=other;pinned=true;
            }
            TraceAttributes.apply(Span.current(),Map.of("context.selection_reason",revert?"KEEP_SMALLER":selection.reason(),
                "context.selection_delta_bytes",delta,"context.selection_mode",options.selection().name(),
                "context.selected_messages",revert?history.size():selection.history().size(),"context.protected_history",revert || selection.pinned()));
        }
        if(!enforce && scoped && projected.payloadBytes()>policy.maxInputBytes()) {
            compacted+=projector.compact(results,canRead,true,true);
            projected=assemble(instruction,context,history,working,calls,requiredAction,projection);
        }
        int beforeTurns=(int)memory.recent().stream().map(MemoryTypes.Message::runId).distinct().count();
        while(!enforce && !pinned && projected.payloadBytes()>policy.maxInputBytes() && !history.isEmpty()) {
            removeOldestTurn(history);projected=assemble(instruction,context,history,working,calls,requiredAction,projection);
        }
        if(pressure!=null) {
            var initial=pressure.size(projected.messages());
            var size=initial;
            var candidate=projected;
            var alternative=working.deepCopy();
            var retained=new ArrayList<>(history);
            int steps=0;
            if(!pinned && pressure.soft(size) && !ContextPressure.requiresVerbatim(context.message())) {
                UUID anchor=memory.focus()==null?null:memory.focus().sourceRunId();
                while(!retained.isEmpty() && !Objects.equals(retained.get(0).runId(),anchor)
                        && !Objects.equals(retained.get(0).runId(),retained.get(retained.size()-1).runId()))removeOldestTurn(retained);
                if(!retained.isEmpty())alternative.put("historyStart",retained.get(0).sequence());
                var attempt=assemble(instruction,context,retained,alternative,calls,requiredAction,projection);
                var cost=pressure.size(attempt.messages());
                if(cost.body()<size.body()) {
                    candidate=attempt;size=cost;steps++;
                    if(enforce){history.clear();history.addAll(retained);}
                } else {retained=new ArrayList<>(history);alternative=working.deepCopy();}
            }
            if(pressure.hard(size) && canRead && scoped) {
                var reduced=(ArrayNode)alternative.get("results");
                int count=projector.compact(reduced,true,true,true);
                if(count>0) {
                    var attempt=assemble(instruction,context,retained,alternative,calls,requiredAction,projection);
                    var cost=pressure.size(attempt.messages());
                    if(cost.body()<size.body()){
                        candidate=attempt;size=cost;steps++;
                        if(enforce){results=reduced;compacted+=count;}
                    }
                }
            }
            pressure.finish(initial,size,steps,context.finalizing()?"FINAL":"LOOP");
            if(enforce)projected=candidate;
        }
        TraceAttributes.apply(Span.current(),Map.of("context.results_compacted",compacted,"context.compaction_segments",memory.compaction().size(),
                "context.profile",context.finalizing()?"FINAL":context.preparation()!=null && context.preparation().light()?"KNOWLEDGE":"STANDARD",
                "context.compaction_saved_bytes",Math.max(0,originalBytes-bytes(results)),
                "context.history_removed_turns",beforeTurns-history.stream().map(MemoryTypes.Message::runId).distinct().count()));
        if(projected.payloadBytes()>policy.maxInputBytes())throw new AgentException("MODEL_CONTEXT_TOO_LARGE","Required context and tool schemas exceed the input budget");
        List<Map<String,Object>> messages=projected.messages();
        if(options!=null && options.performance()!=null && options.performance().sufficiency()==AdaptivePolicy.Dynamic.ENFORCE
                && context.instructions().reasoning()!=null && context.preparation()!=null && !context.preparation().light()) {
            var assessment=ContextAssessment.evaluate(context);
            boolean preserved=assessment.action()==ContextAssessment.Action.ANSWER_READY
                    && (working.has("previousAnswer") || !plan.sourceMessages().isEmpty()
                    && history.stream().map(MemoryTypes.Message::id).toList().containsAll(plan.sourceMessages()));
            if(!preserved)throw new AgentException("MEMORY_CONTEXT_INVALIDATED","Required reference lost during projection");
        }
        bounds.check(messages);
        TraceAttributes.apply(Span.current(),Map.of("context.format","context_envelope_v1","context.output_bytes",bytes(messages),"context.history_bytes",bytes(history),
                "context.history_messages",history.size(),"context.schemas_removed",schemas,
                "context.byte_limit",policy.maxInputBytes()));
        TraceAttributes.apply(Span.current(),Map.of("context.schema_version","1.0","context.projection_version",projection,
                "context.present_slots",new ArrayList<>(projected.slotBytes().keySet()),"context.slot_bytes",projected.slotBytes().entrySet().stream().map(e->e.getKey()+":"+e.getValue()).toList()));
        return List.copyOf(messages);
    }
    private void applySelection(ObjectNode working,ContextSelector.Selection selection) {
        if(selection.focused()){
            working.put("selectedTopic",selection.topic());
            if(selection.shortAnswer()!=null)working.put("previousAnswer",selection.shortAnswer());
            if(selection.example()!=null)working.put("previousExample",selection.example());
        }
        if(selection.focused() || "REBOUND_DATE".equals(selection.reason()) || "INDEPENDENT".equals(selection.reason()))
            working.put("selectedOnly",true);
    }
    private int projectSkillResults(ArrayNode results) {
        int removedSchemas=0;
        for(var result:results) {
            if(!"read_skill".equals(result.path("tool").asText())
                    || !(result.path("data") instanceof ObjectNode data)
                    || !(data.path("skill") instanceof ObjectNode skill)) continue;
            skill.retain("name","instructions");
            var schemas=data.remove("tool_schemas");
            if(schemas!=null && schemas.isArray())removedSchemas+=schemas.size();
            if(data.path("resources") instanceof ArrayNode resources) {
                var names=json.createArrayNode();
                for(var resource:resources)
                    if(resource.path("name").isTextual())names.add(resource.path("name").textValue());
                data.set("resources",names);
            }
        }
        return removedSchemas;
    }
    private void removeOldestTurn(List<MemoryTypes.Message> history) {
        if(history.isEmpty())return;
        UUID first=history.get(0).runId();
        do { history.remove(0); } while(!history.isEmpty() && Objects.equals(first,history.get(0).runId()));
    }
    private NativeContextProjector.Request assemble(String instruction,ModelContext context,List<MemoryTypes.Message> history,
            ObjectNode working,List<ToolCall> recordedCalls,String requiredAction,String projection) {
        boolean legacy=ExecutionPolicySnapshot.Context.LEGACY_PROJECTION.equals(projection);
        boolean dateAtTail=ExecutionPolicySnapshot.Context.usesDateTail(projection);
        boolean compactReport = ExecutionPolicySnapshot.Context.CURRENT_PROJECTION.equals(projection)
                && context.reportState() != null && context.task() != null && context.task().specification().reading() != null
                && context.task().specification().reading().reportRequired();
        List<Map<String,Object>> out=new ArrayList<>();
        for(var prior:history) if(Set.of("user","assistant").contains(prior.role())) out.add(message(prior.role(),prior.text()));
        var parts=new ArrayList<ContextEnvelope.Part>();
        parts.add(part(ContextEnvelope.Slot.SYSTEM_PROMPT,Map.of("text",legacy?instruction:stablePrompt(instruction,context,working.path("compactTools").asBoolean()))));
        if(!context.availableTools().isEmpty()) {
            var tools=new LinkedHashMap<String,Object>();
            tools.put("tools",data(context.availableTools()));
            if(!legacy && !context.finalizing() && !working.path("compactTail").asBoolean()) {
                var publicNames=context.capabilities().publicTools().stream().map(CapabilitySummary::name).collect(java.util.stream.Collectors.toSet());
                var disclosed=context.availableTools().stream().filter(tool->!publicNames.contains(tool.name()))
                        .map(tool->new CapabilitySummary(tool.name(),tool.description())).toList();
                if(!disclosed.isEmpty())tools.put("disclosed",data(directoryEntries(disclosed)));
            }
            parts.add(part(ContextEnvelope.Slot.TOOL_CATALOG,tools));
        }
        if(legacy) {
            var index=new TreeMap<String,Map<String,Object>>();
            if(context.preparation()!=null && context.preparation().recognition()!=null)
                for(var candidate:context.preparation().recognition().candidates())if(candidate.skill()!=null)
                    index.put(candidate.skill(),Map.of("name",candidate.skill(),"description",candidate.description(),"active",context.activeSkills().contains(candidate.skill())));
            for(String name:context.activeSkills())index.putIfAbsent(name,Map.of("name",name,"active",true));
            if(!index.isEmpty())parts.add(part(ContextEnvelope.Slot.SKILL_CATALOG,Map.of("skills",new ArrayList<>(index.values()))));
        }
        if(!dateAtTail)
            parts.add(part(ContextEnvelope.Slot.EXECUTION_CONTEXT,Map.of("business_date",context.businessDate().toString(),"timezone","Asia/Shanghai")));
        Map<String,Object> focus=new LinkedHashMap<>();
        var previous=context.memory().focus();
        String current=context.task()!=null ? context.task().originalQuery()
                : context.preparation()!=null ? context.preparation().originalQuery() : context.message();
        if(working.has("selectedTopic")) {
            focus.put("topic",working.path("selectedTopic").asText());
            if(working.has("previousAnswer"))focus.put("previous_assistant_answer",working.path("previousAnswer").asText());
            if(working.has("previousExample"))focus.put("previous_example",working.path("previousExample").asText());
        } else if(!working.path("selectedOnly").asBoolean() && previous!=null && !previous.request().equals(current))focus.put("current_focus",data(previous));
        if(context.preparation()!=null) {
            var prep=context.preparation();
            if (compactReport) {
                // The confirmed conditions and native tool catalog already identify this task and its capability.
                focus.put("request_preparation",Map.of("emotion",prep.emotion().name(),"degraded_stages",working.path("canonical").asBoolean()?prep.degradedStages().stream().sorted().toList():new ArrayList<>(prep.degradedStages())));
            } else {
                focus.put("request_preparation",Map.of("intent",prep.intent().name(),"emotion",prep.emotion().name(),"degraded_stages",working.path("canonical").asBoolean()?prep.degradedStages().stream().sorted().toList():new ArrayList<>(prep.degradedStages())));
            }
            if(!prep.query().equals(current))focus.put("execution_query",prep.query());
            if(!compactReport && prep.recognition()!=null && prep.recognition().primary()!=null)focus.put("recognized_capabilities",Map.of("primary",prep.recognition().primary(),"related",prep.recognition().related()));
        }
        if(context.task()!=null && !Set.of("conversation","unclassified").contains(context.task().specification().type()))focus.put("confirmed_conditions",data(context.task().specification()));
        if(!focus.isEmpty())parts.add(part(ContextEnvelope.Slot.FOCUS,focus));
        if(!context.memory().persistent().isEmpty())parts.add(part(ContextEnvelope.Slot.MEMORY_CONTEXT,Map.of("items",data(context.memory().persistent()))));
        if(context.memory().environment()!=null) {
            var page=context.memory().environment();Map<String,Object> environment=new LinkedHashMap<>();environment.put("videoId",page.videoId());
            if(!page.videoTitle().isBlank())environment.put("videoTitle",page.videoTitle());
            if(page.playbackMs()!=null)environment.put("playbackMs",page.playbackMs());
            parts.add(part(ContextEnvelope.Slot.ENVIRONMENT_CONTEXT,environment));
        }
        Map<String,Object> runtime=new LinkedHashMap<>();
        if(legacy)runtime.put("businessDate",context.businessDate().toString());
        runtime.put("remainingSteps",context.remainingSteps());
        if(!context.activeSkills().isEmpty())runtime.put("activeSkills",legacy?new ArrayList<>(context.activeSkills()):context.activeSkills().stream().sorted().toList());
        // An anchored reference represents the latest turn. It is not a paging cursor.
        int represented=working.has("selectedTopic")?2:history.size();
        if(context.memory().truncated() || represented<context.memory().recent().size())runtime.put("olderHistoryAvailable",true);
        if(!history.isEmpty())runtime.put("historyBefore",history.get(0).sequence());
        if (context.reportState() != null) {
            if (compactReport) {
                runtime.put("task_state", Map.of("feedback", context.reportState().feedback().stream()
                        .map(receipt -> Map.of("evidenceId", receipt.evidenceId(), "totalMessages", receipt.totalMessages(),
                                "reportStage", receipt.reportStage())).toList()));
            } else runtime.put("task_state",data(context.reportState()));
        }
        if(!legacy && !requiredAction.isBlank())runtime.put("required_action",requiredAction);
        if(dateAtTail) {
            runtime.put("business_date",context.businessDate().toString());
            runtime.put("timezone","Asia/Shanghai");
        }
        parts.add(part(ContextEnvelope.Slot.RUNTIME_STATE,runtime));
        if(context.finalizing() || working.has("answerDirective")) {
            var contract=new LinkedHashMap<String,Object>();
            if(context.finalizing()){contract.put("mode","finalization");contract.put("instruction",context.systemDirective());}
            if(working.has("answerDirective"))contract.put("answer",working.get("answerDirective").asText());
            parts.add(part(ContextEnvelope.Slot.OUTPUT_CONTRACT,contract));
        }
        int currentUserIndex=out.size();
        out.add(message("user",current));
        ArrayNode results=(ArrayNode)working.get("results");
        for(int i=0;i<results.size();) {
            ToolCall first=recordedCalls.get(i);int end=i+1;
            if(first.providerGroupId()!=null)while(end<results.size() && first.providerGroupId().equals(recordedCalls.get(end).providerGroupId()))end++;
            List<Map<String,Object>> calls=new ArrayList<>();List<Map<String,Object>> replies=new ArrayList<>();
            for(int j=i;j<end;j++) {
                ToolCall call=recordedCalls.get(j);String id=call.providerCallId();
                calls.add(Map.of("id",id,"type","function","function",Map.of("name",call.name(),"arguments",encode(call.arguments()))));
                ObjectNode result=((ObjectNode)results.get(j)).deepCopy();result.remove("terminalAnswer");
                replies.add(Map.of("role","tool","tool_call_id",id,"content",encode(result)));
            }
            for(int j=i+1;j<end;j++)if(!first.assistantText().equals(recordedCalls.get(j).assistantText()) || !Objects.equals(first.reasoningContent(),recordedCalls.get(j).reasoningContent()))throw invalidHistory();
            var assistant=new LinkedHashMap<String,Object>();assistant.put("role","assistant");assistant.put("content",first.assistantText());assistant.put("tool_calls",calls);
            if(first.reasoningContent()!=null)assistant.put("reasoning_content",first.reasoningContent());
            out.add(assistant);out.addAll(replies);i=end;
        }
        var conversation=new LinkedHashMap<String,Object>();conversation.put("messages",out);
        var segments=context.memory().compaction();
        if(working.has("historyStart")) {
            long start=working.path("historyStart").asLong();
            segments=segments.stream().filter(segment->segment.fromSequence()<start).toList();
        }
        if(!working.path("selectedOnly").asBoolean() && !segments.isEmpty() && !ConversationTopics.switchesTopic(context.message()))conversation.put("compaction",Map.of("segments",data(segments),"completeness","PARTIAL_READBACK_AVAILABLE"));
        parts.add(part(ContextEnvelope.Slot.CURRENT_CONTEXT,conversation));
        var envelope=new ContextEnvelope("1.0",context.finalizing()?ContextEnvelope.Phase.FINALIZATION:ContextEnvelope.Phase.LOOP,"context-v1",parts);
        return new NativeContextProjector(working.path("canonical").asBoolean()?json.copy().enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS):json,policy).project(envelope,false,legacy?-1:currentUserIndex);
    }
    private String stablePrompt(String instruction,ModelContext context,boolean compact) {
        var prompt=new StringBuilder(instruction);
        var available=context.availableTools().stream().map(ToolDefinition::name).collect(java.util.stream.Collectors.toSet());
        var publicTools=context.capabilities().publicTools().stream()
                .filter(tool->context.finalizing() || available.contains(tool.name())).toList();
        if(!publicTools.isEmpty())prompt.append("\n\n").append(section("public_tools",compact?directoryEntries(publicTools).stream().map(CapabilitySummary::name).toList():directoryEntries(publicTools)));
        if(!context.capabilities().skills().isEmpty())prompt.append("\n\n").append(section("available_skills",directoryEntries(context.capabilities().skills())));
        return prompt.toString();
    }
    private List<CapabilitySummary> directoryEntries(List<CapabilitySummary> entries) {
        return entries.stream().sorted(Comparator.comparing(CapabilitySummary::name)).toList();
    }
    private Object data(Object value){return json.convertValue(value,Object.class);}
    private ContextEnvelope.Part part(ContextEnvelope.Slot slot,Map<String,Object> payload){return new ContextEnvelope.Part(slot,"runtime-v1",payload);}
    /** Execution order is the association key; equal result bodies are not identifiers. */
    private List<ToolCall> calls(ModelContext context) {
        boolean legacy=context.exchanges().isEmpty();
        if(!legacy && context.exchanges().size()!=context.observations().size())throw invalidHistory();
        List<ToolCall> calls=new ArrayList<>();Set<String> ids=new HashSet<>();
        for(int i=0;i<context.observations().size();i++) {
            ToolResult observed=context.observations().get(i);
            ToolCall call;
            if(legacy)call=new ToolCall(observed.tool(),Map.of());
            else {
                ToolExchange exchange=context.exchanges().get(i);call=exchange.call();
                if(call==null || !observed.equals(exchange.result()) || !Objects.equals(call.name(),observed.tool()))throw invalidHistory();
            }
            if(call.name()==null || call.name().isBlank())throw invalidHistory();
            String id=call.providerCallId();
            if(id!=null && (id.length()>160 || !id.matches("[A-Za-z0-9_.:-]+") || !ids.add(id)))throw invalidHistory();
            calls.add(call);
        }
        Set<String> closedGroups=new HashSet<>();String group=null;int groupSize=0;
        for(int i=0;i<calls.size();i++) {
            ToolCall call=calls.get(i);String nextGroup=call.providerGroupId();
            if(!Objects.equals(group,nextGroup)) {
                if(group!=null)closedGroups.add(group);
                if(nextGroup!=null && (nextGroup.isBlank() || closedGroups.contains(nextGroup)))throw invalidHistory();
                group=nextGroup;groupSize=0;
            }
            if(group!=null && ++groupSize>4)throw invalidHistory();
            if(call.providerCallId()==null) {
                String base="call_host_"+i,id=base;int suffix=0;
                while(!ids.add(id))id=base+"_"+(++suffix);
                calls.set(i,new ToolCall(call.name(),call.arguments(),id,group,call.assistantText(),call.reasoningContent()));
            }
        }
        return List.copyOf(calls);
    }
    private AgentException invalidHistory() { return new AgentException("INVALID_MODEL_CONTEXT","Tool calls and results have inconsistent execution records"); }
}
