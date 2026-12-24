package com.tianmu.agent.model;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.*;
import java.util.*;

/** Only the disposable model view changes. Durable evidence and native call/result IDs stay intact. */
final class ToolResultProjector {
    private final ObjectMapper json;
    ToolResultProjector(ObjectMapper json){this.json=json;}
    int compact(ArrayNode results,boolean canReadBack){return compact(results,canReadBack,false,false);}
    int compact(ArrayNode results,boolean canReadBack,boolean scoped,boolean pressure){
        if(!canReadBack)return 0;int count=0;
        for(int i=0;i<results.size()-(scoped && pressure?1:4);i++){
            if(!(results.get(i) instanceof ObjectNode result) || !result.path("evidenceId").isTextual() || result.path("evidenceId").asText().isBlank()
                    || !result.path("pending").isNull() && !result.path("pending").isMissingNode()
                    || !result.path("terminalAnswer").isNull() && !result.path("terminalAnswer").isMissingNode()
                    || !result.path("terminalClarification").isNull() && !result.path("terminalClarification").isMissingNode()
                    || result.path("tool").asText().equals("read_result") || result.path("data").has("error_code") || result.path("data").has("input_validation"))continue;
            try{if(json.writeValueAsBytes(result.path("data")).length<=4096)continue;}catch(java.io.IOException e){continue;}
            var compact=json.createObjectNode();compact.put("projection",scoped?"EVIDENCE_REFERENCE_V2":"EVIDENCE_REFERENCE_V1");compact.put("complete",false);
            compact.put("details","Full result remains in owned evidence; read_result returns authorized pages.");
            compact.set("readback",json.valueToTree(Map.of("tool","read_result","arguments",Map.of("result_id",result.path("evidenceId").asText(),"offset",0,"limit",2048))));
            if(scoped) {
                var facts=semantic(result);
                if(facts==null)continue;
                compact.set("facts",facts);
                try { if(json.writeValueAsBytes(compact).length>=json.writeValueAsBytes(result.path("data")).length)continue; }
                catch(java.io.IOException ignored){continue;}
                result.set("data",compact);
                count++;
                continue;
            }
            // Preserve direct bounded scalar facts, never manufacture a preview from cut JSON.
            var facts=compact.putObject("facts");var fields=result.path("data").fields();int kept=0;
            while(fields.hasNext() && kept<12){var field=fields.next();if(field.getKey().length()<=64 && (field.getValue().isNumber() || field.getValue().isBoolean() || field.getValue().isTextual() && field.getValue().asText().length()<=120)){facts.set(field.getKey(),field.getValue());kept++;}}
            result.set("data",compact);count++;
        }
        return count;
    }
    private ObjectNode semantic(ObjectNode result) {
        var data=result.path("data");
        if(data.has("batch_validation") || data.has("projection") || data.has("materials")
                || result.path("additionalEvidenceIds").size()>0 || data.has("complete") && !data.path("complete").asBoolean())return null;
        var facts=json.createObjectNode();
        switch(result.path("tool").asText()) {
            case "query_video_metrics" -> {
                if(!data.hasNonNull("video_id") || !data.hasNonNull("date") || !data.hasNonNull("metric") || !data.hasNonNull("value"))return null;
                copy(facts,data,"video_id","date","metric","value","source","metric_version","data_as_of","demo","unit");
            }
            case "query_danmaku" -> {
                var analysis=data.path("analysis");
                if(!analysis.hasNonNull("query") || !analysis.hasNonNull("totalMessages"))return null;
                copy(facts,analysis,"query","totalMessages","uniqueSenders","dataAsOf","source","demo","redacted");
            }
            case "analyze_video_content" -> {
                if(!data.hasNonNull("playback_range") || !data.hasNonNull("limitations") || !data.path("analysis").isObject())return null;
                copy(facts,data,"playback_range","limitations","available_prior_range");
                copy(facts,data.path("analysis"),"videoId","startMs","endMs","source","sources","coverage","precision");
                if(!facts.has("videoId"))return null;
            }
            default -> {return null;}
        }
        return facts;
    }
    private static void copy(ObjectNode target,com.fasterxml.jackson.databind.JsonNode data,String... fields) {
        for(String field:fields)if(data.hasNonNull(field))target.set(field,data.get(field));
    }
}
