package com.tianmu.agent.model;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.*;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.harness.trace.TraceAttributes;
import io.opentelemetry.api.trace.Span;
import java.util.*;

/** Builds a disposable model view. Never mutates stored history, observations or evidence. */
public final class ModelContextBuilder {
    private final ObjectMapper json;
    private final ContextPolicy policy;

    public ModelContextBuilder(ObjectMapper json, ContextPolicy policy) {
        this.json = json; this.policy = policy;
    }

    public List<Map<String, String>> build(String instruction, Map<String, ?> input) {
        return build(instruction,input,null);
    }
    public List<Map<String,String>> build(String instruction,Map<String,?> input,ContextPressure pressure) {
        ObjectNode view = json.valueToTree(input);
        int before = bytes(messages(instruction, view));
        int removed = 0, schemas = deduplicateSchemas(view);
        JsonNode memory = view.path("memory");
        boolean enforce=pressure!=null && pressure.enforce();
        boolean verbatim=ContextPressure.requiresVerbatim(Objects.toString(input.get("query"),""))
                || pressure!=null && pressure.protectSource(Objects.toString(input.get("query"),""));
        while (bytes(memory) > policy.maxHistoryBytes() && (!enforce || !verbatim && removable(memory))
                && trimHistory(memory)) removed++;
        if(enforce && bytes(memory)>policy.maxHistoryBytes() && memory.isObject() && !memory.isEmpty())
            throw new AgentException("MODEL_CONTEXT_TOO_LARGE","Required preparation memory exceeds the history budget");
        List<Map<String, String>> result = messages(instruction, view);
        while (!enforce && bytes(result) > policy.maxInputBytes() && trimHistory(memory)) {
            removed++;
            result = messages(instruction, view);
        }
        if(pressure!=null) {
            var initial=pressure.size(result);
            var measured=initial;
            var copy=view.deepCopy();
            var working=copy.path("memory");
            int steps=0;
            if(pressure.soft(initial) && !verbatim && working instanceof ObjectNode o) {
                // Retain the most recent pair and its focus. Never split a source turn.
                if(pressure.hard(initial) && o.has("olderSummary")) {
                    o.remove("olderSummary");o.put("truncated",true);steps++;
                }
                while(o.path("olderSummary").asText("").isEmpty() && removable(o) && trimHistory(o))steps++;
                if(steps>0) {
                    var alternate=messages(instruction,copy);
                    var size=pressure.size(alternate);
                    if(size.body()<initial.body()) {
                        measured=size;
                        if(pressure.enforce()){result=alternate;removed+=steps;}
                    } else steps=0;
                }
            }
            pressure.finish(initial,measured,steps,"PREPARATION");
        }
        TraceAttributes.apply(Span.current(), Map.of("context.input_bytes", before,
                "context.output_bytes", bytes(result), "context.changed", removed > 0 || schemas > 0,
                "context.history_removed", removed, "context.schemas_removed", schemas,
                "context.byte_limit", policy.maxInputBytes()));
        check(result);
        return result;
    }
    /** Final guard also applies to callers that supply their own messages. */
    public void check(List<? extends Map<String, ?>> messages) {
        if (bytes(messages) > policy.maxInputBytes())
            throw new AgentException("MODEL_CONTEXT_TOO_LARGE", "Required instructions, task and evidence exceed model context budget");
    }

    private boolean removable(JsonNode memory) {
        if(!memory.path("olderSummary").asText("").isEmpty())return true;
        var recent=memory.path("recent");
        if(!recent.isArray() || recent.isEmpty() || !hasLaterUser(recent))return false;
        var first=recent.get(0);
        var focus=memory.path("focus");
        if(focus.hasNonNull("sourceRunId") && first.path("runId").equals(focus.get("sourceRunId")))return false;
        return !focus.hasNonNull("request") || !first.path("text").equals(focus.get("request"));
    }
    private boolean hasLaterUser(JsonNode recent) {
        for(int i=1;i<recent.size();i++)if("user".equals(recent.get(i).path("role").asText()))return true;
        return false;
    }
    private boolean trimHistory(JsonNode memory) {
        if (!(memory instanceof ObjectNode object)) return false;
        if (!object.path("olderSummary").asText("").isEmpty()) {
            object.put("olderSummary", ""); object.put("truncated", true); return true;
        }
        if (!(object.path("recent") instanceof ArrayNode recent) || recent.isEmpty()) return false;
        // Remove a whole oldest turn so a retained answer cannot lose its paired user message.
        JsonNode runId = recent.get(0).get("runId");
        do { recent.remove(0); }
        while (!recent.isEmpty() && (runId == null || runId.isNull()
                ? !"user".equals(recent.get(0).path("role").asText())
                : runId.equals(recent.get(0).get("runId"))));
        object.put("truncated", true);
        return true;
    }

    int deduplicateSchemas(ObjectNode view) {
        if (!(view.path("tools") instanceof ArrayNode tools) || !(view.path("results") instanceof ArrayNode results)) return 0;
        Set<JsonNode> exposed = new HashSet<>(); tools.forEach(exposed::add);
        int removed = 0;
        for (JsonNode result : results) {
            if (!"read_skill".equals(result.path("tool").asText())) continue;
            JsonNode schemas = result.path("data").path("tool_schemas");
            if (!(schemas instanceof ArrayNode array)) continue;
            for (int i = array.size() - 1; i >= 0; i--) {
                if (!exposed.add(array.get(i))) { array.remove(i); removed++; }
            }
        }
        return removed;
    }

    private List<Map<String, String>> messages(String instruction, ObjectNode input) {
        try {
            return List.of(Map.of("role", "system", "content", instruction),
                    Map.of("role", "user", "content", json.writeValueAsString(input)));
        } catch (JsonProcessingException e) { throw new IllegalArgumentException("Cannot serialize model context", e); }
    }

    private int bytes(Object value) {
        try { return json.writeValueAsBytes(value).length; }
        catch (JsonProcessingException e) { throw new IllegalArgumentException("Cannot measure model context", e); }
    }
}
