package com.tianmu.agent.model.deepseek;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.harness.trace.*;
import io.opentelemetry.api.trace.Span;
import io.opentelemetry.context.Context;
import java.util.*;
import java.nio.charset.StandardCharsets;

/** Only controls protocol maps. Text (including JSON arguments), array and call order are opaque. */
final class StableRequest {
    private StableRequest(){}
    static Map<String,Object> order(Map<String,Object> body) {
        var result=new LinkedHashMap<>(body);
        for(String key:List.of("messages","tools","tool_choice","thinking","stream_options","response_format"))
            if(body.containsKey(key))result.put(key,ordered(body.get(key)));
        return result;
    }
    private static Object ordered(Object value) {
        if(value instanceof Map<?,?> fields){
            var sorted=new TreeMap<String,Object>();
            fields.forEach((k,v)->sorted.put((String)k,ordered(v)));
            return sorted;
        }
        if(value instanceof List<?> list)return list.stream().map(StableRequest::ordered).toList();
        return value;
    }
    static void observe(ObjectMapper mapper,Map<String,Object> body,boolean harness,boolean segments) {
        var usage=Context.current().get(TraceUsage.KEY);
        if(usage==null)return;
        try {
            var messages=(List<?>)body.get("messages");
            if(messages.isEmpty())return;
            String tools=TracePrompt.hash(mapper.writeValueAsString(body.get("tools")));
            // Static template/catalog and provider options only. Never include the query in the cohort.
            var first=(Map<?,?>)messages.get(0);
            String template="system".equals(first.get("role"))?Objects.toString(first.get("content"),""):"";
            String cohort=TracePrompt.hash(mapper.writeValueAsString(Arrays.asList(body.get("model"),template,
                    tools,body.get("thinking"),body.get("reasoning_effort"),body.get("tool_choice"),
                    body.get("parallel_tool_calls"),body.get("max_tokens")))).substring(0,24);
            var digests=new ArrayList<String>();
            var sizes=new ArrayList<Integer>();
            var parts=new ArrayList<String>();
            for(Object item:messages){
                var message=(Map<?,?>)item;
                String content=Objects.toString(message.get("content"),"");
                digests.add(TracePrompt.hash(mapper.writeValueAsString(message)));
                sizes.add(content.getBytes(StandardCharsets.UTF_8).length);
                String role=Objects.toString(message.get("role"),"");
                parts.add(parts.isEmpty()?"SYSTEM":
                        segments && role.equals("system") && content.startsWith("<output_contract>")?"OUTPUT_CONTRACT":
                        segments && role.equals("system") && content.startsWith("<disclosed_tools>")?"TOOL_DISCLOSURE":
                        segments && role.equals("system") && content.startsWith("<runtime_state>")?"RUNTIME_STATE":
                        role.equals("system")?"CONTROL_TAIL":
                        role.equals("tool")?"TOOL_RESULT":message.containsKey("tool_calls")?"TOOL_CALL":
                        role.equals("assistant")?"HISTORY":content.startsWith("<focus>")?"FOCUS":"USER_OR_REFERENCE");
            }
            String lane=harness?"LOOP":segments?"PREPARATION":"PREP_"+cohort;
            if(segments){
                var profile=new TreeMap<String,String>();
                profile.put("template",TracePrompt.hash(template));
                profile.put("tools",tools);
                for(String key:List.of("model","thinking","reasoning_effort","tool_choice","parallel_tool_calls",
                        "max_tokens","response_format","stream"))
                    profile.put(key,TracePrompt.hash(mapper.writeValueAsString(body.get(key))));
                TraceAttributes.apply(Span.current(),usage.prefix().segments(lane,profile));
            }
            TraceAttributes.apply(Span.current(),usage.prefix().compare(lane,cohort,tools,digests,sizes,parts));
        } catch(com.fasterxml.jackson.core.JsonProcessingException ignored) {
            TraceAttributes.apply(Span.current(),Map.of("prefix.change_reason","UNAVAILABLE"));
        }
    }
}
