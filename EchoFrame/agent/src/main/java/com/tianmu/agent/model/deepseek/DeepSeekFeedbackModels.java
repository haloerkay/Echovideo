package com.tianmu.agent.model.deepseek;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.*;
import com.tianmu.agent.feedback.*;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.runtime.control.CallControl;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component @Profile("deepseek")
public final class DeepSeekFeedbackModels implements FeedbackModels {
    private static final String CONFIRM_PROMPT="feedback.confirm-reranked", WRITE_PROMPT="feedback.write-report";
    private final DeepSeekClient client;private final DeepSeekProperties config;private final ObjectMapper json;
    private static final String REGROUP = "feedback.regroup";
    private final String instruction,hash,pipelineInstruction,pipelineHash;
    private final PromptCatalog prompts;
    public DeepSeekFeedbackModels(DeepSeekClient client,DeepSeekProperties config,ObjectMapper json,PromptCatalog prompts){
        this.client=client;this.config=config;this.json=json;this.prompts=prompts;instruction=prompts.text("feedback.analysis");hash=FeedbackObjects.sha((instruction+"\n"+prompts.text(REGROUP)+"\n"+config.analysisProtocolRevision()).getBytes(StandardCharsets.UTF_8));
        pipelineInstruction=prompts.text("feedback.pipeline");pipelineHash=FeedbackObjects.sha((pipelineInstruction+"\n"+FeedbackSynthesis.VERSION+"\n"+config.analysisProtocolRevision()).getBytes(StandardCharsets.UTF_8));
    }
    public String modelName(){return config.analysisModel();}
    public String policyHash(){return hash;}
    public List<Proposal> analyze(Input input,CallControl control){
        if(input.kind()!=FeedbackAnalysis.WorkKind.CLASSIFY)throw new IllegalArgumentException("Topic aggregation is code-only");
        var payload=new LinkedHashMap<String,Object>();payload.put("kind",input.kind());
        payload.put("text_limits",Map.of("title",100,"observation",2400,"recommendation",1200));
        payload.put("target_lengths",Map.of("observation",800,"recommendation",400));
        payload.put("max_topics",FeedbackSynthesis.MAX_TOPICS);
        putVideoContext(payload, input.video());
        if(input.kind()==FeedbackAnalysis.WorkKind.CLASSIFY && !input.knownTopics().isEmpty())payload.put("known_topics",input.knownTopics().stream().map(t->Map.of(
                "key",t.key(),"title",t.title(),"messages",t.messages())).toList());
        // A corrective response sees consecutive local labels. Never persist these as evidence IDs.
        var aliases = new LinkedHashMap<String,String>();
        boolean grouped = regroup(input);
        var groups = new ArrayList<Map<String,Object>>();
        for (var g : input.groups()) {
            String id = grouped ? "G" + (groups.size() + 1) : g.id();
            if (grouped) aliases.put(id, g.id());
            var m=new LinkedHashMap<String,Object>();m.put("id",id);m.put("source",g.source());m.put("text",g.text());m.put("reply_context",g.replyContext());
            m.put("author",g.author());m.put("playback_ms",g.playbackMs());m.put("count",g.messages());
            groups.add(m);
        }
        payload.put("groups", groups);
        var body=complete(input,payload,control);
        if (grouped) body = flattenGroups(body, aliases);
        return parse(body,FeedbackSynthesis.MAX_TOPICS);
    }
    private static boolean regroup(Input input) {
        return input.correction() != null && (FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC.equals(input.correction().issue())
                || "TOPIC_LIMIT_EXCEEDED".equals(input.correction().issue()));
    }

    private static boolean hasFormatMarker(JsonNode body, int requiredFields) {
        return body.size() == requiredFields + 1 && "json_object".equals(body.path("type").textValue());
    }

    // A corrective answer binds each ID directly to its definition. Never infer a missing assignment.
    private JsonNode flattenGroups(JsonNode body, Map<String,String> aliases) {
        var topics = body.path("topics");
        var remaining = new HashSet<>(aliases.keySet());
        boolean marker = hasFormatMarker(body, 1);
        if (!body.isObject() || (body.size() != 1 && !marker) || !body.has("topics"))
            throw invalidGrouping("REGROUP_ROOT_FIELDS", aliases.size(), remaining.size());
        if (!topics.isArray() || topics.isEmpty())
            throw invalidGrouping("REGROUP_TOPICS", aliases.size(), remaining.size());
        if (topics.size() > FeedbackSynthesis.MAX_TOPICS)
            throw invalidGrouping("REGROUP_LIMIT", aliases.size(), remaining.size());
        var normalized = json.createObjectNode();
        var definitions = normalized.putArray("topics");
        var assignments = normalized.putObject("assignments");
        for (var topic : topics) {
            var members = topic.path("members");
            if (!topic.isObject() || topic.size() != 5 || !topic.path("key").isTextual()
                    || !topic.path("title").isTextual() || !topic.path("observation").isTextual()
                    || !topic.path("recommendation").isTextual())
                throw invalidGrouping("REGROUP_TOPIC_FIELDS", aliases.size(), remaining.size());
            if (!members.isArray()) throw invalidGrouping("REGROUP_MEMBERS", aliases.size(), remaining.size());
            if (members.isEmpty()) throw invalidGrouping("REGROUP_EMPTY", aliases.size(), remaining.size());
            for (var id : members) {
                if (!id.isTextual() || !aliases.containsKey(id.textValue()))
                    throw invalidGrouping("REGROUP_UNKNOWN", aliases.size(), remaining.size());
                if (!remaining.remove(id.textValue()))
                    throw invalidGrouping("REGROUP_DUPLICATE", aliases.size(), remaining.size());
                assignments.put(aliases.get(id.textValue()), topic.get("key").textValue());
            }
            var definition = (com.fasterxml.jackson.databind.node.ObjectNode) topic.deepCopy();
            definition.remove("members");
            definitions.add(definition);
        }
        if (!remaining.isEmpty()) throw invalidGrouping("REGROUP_MISSING", aliases.size(), remaining.size());
        if (marker) normalized.put("type","json_object");
        return normalized;
    }

    private static AgentException invalidGrouping(String reason, int expected, int remaining) {
        com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                Map.of("model.validation_error", reason, "analysis.regroup_expected", expected,
                        "analysis.regroup_matched", expected - remaining));
        return new AgentException("INVALID_ANALYSIS", "Provider analysis validation failed: " + reason);
    }

    private static void putVideoContext(Map<String, Object> payload, VideoContent.Facts video) {
        if (video == null) return;
        var context = new LinkedHashMap<String, Object>();
        context.put("summary", video.summary());
        context.put("moments", video.moments());
        context.put("sampledAtMs", video.sampledAtMs());
        context.put("coverage", video.coverage());
        context.put("transcript", video.transcript());
        payload.put("video", context);
    }
    private List<Proposal> parse(com.fasterxml.jackson.databind.JsonNode body,int maxTopics){
        return parse(body,maxTopics,false,true);
    }
    private List<Proposal> parse(com.fasterxml.jackson.databind.JsonNode body,int maxTopics,boolean hostCounters,boolean allowCatalogEcho){
        try {
            // Flash may echo the JSON-mode format marker. It is fixed protocol metadata, not evidence.
            boolean formatMarker=hasFormatMarker(body, 2);
            if(!body.isObject() || !(body.size()==2 || formatMarker) || !body.path("topics").isArray() || !body.path("assignments").isObject())throw new IllegalArgumentException("INVALID_SCHEMA");
            if(body.path("topics").size()>100)throw new IllegalArgumentException("INVALID_SCHEMA");
            if(!allowCatalogEcho && body.path("topics").size()>maxTopics)throw new IllegalArgumentException("TOPIC_LIMIT_EXCEEDED");
            if(formatMarker)com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("model.response_repaired",true));
            var rows=new LinkedHashMap<String,com.fasterxml.jackson.databind.JsonNode>();var members=new LinkedHashMap<String,List<String>>();
            for(var row:body.get("topics")){
                if(!row.isObject())throw new IllegalArgumentException("ROW_NOT_OBJECT");
                if(row.has("selection")){
                    var selection=row.get("selection");if(!selection.isObject() || selection.size()!=5 || !selection.path("representativeIds").isArray() || !selection.path("frameMs").isArray() || !selection.path("coherence").isTextual() || !selection.path("distinct").isBoolean() || !selection.path("reason").isTextual())throw new IllegalArgumentException("SELECTION_SHAPE");
                    for(var id:selection.get("representativeIds"))if(!id.isTextual())throw new IllegalArgumentException("SELECTION_ELEMENT_TYPE");
                    for(var at:selection.get("frameMs"))if(!at.isIntegralNumber() || !at.canConvertToLong())throw new IllegalArgumentException("SELECTION_ELEMENT_TYPE");
                }
                if(row.size()!=(row.has("selection")?5:4)){
                    if(!hostCounters)throw new IllegalArgumentException("ROW_FIELD_COUNT");
                    var fields=row.fields();
                    while(fields.hasNext()){
                        var field=fields.next();
                        if(Set.of("key","title","observation","recommendation","selection").contains(field.getKey()))continue;
                        if(!Set.of("messages","author_messages").contains(field.getKey()) || !field.getValue().isIntegralNumber())throw new IllegalArgumentException("ROW_COUNTER_TYPE");
                    }
                    // Model-derived counters never enter Proposal or the report; coverage is host-derived.
                    com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("model.response_repaired",true));
                }
                for(String field:List.of("key","title","observation","recommendation"))if(!row.path(field).isTextual())throw new IllegalArgumentException("ROW_FIELD_TYPE");
                String key=row.get("key").asText();if(rows.putIfAbsent(key,row)!=null)throw new IllegalArgumentException("DUPLICATE_TOPIC_KEY");members.put(key,new ArrayList<>());
            }
            var undeclared=new LinkedHashSet<String>();
            var assignments=body.get("assignments").fields();
            while(assignments.hasNext()){
                var entry=assignments.next();var value=entry.getValue();
                if(!value.isTextual())throw new IllegalArgumentException("ASSIGNMENT_NOT_TEXT");
                if(!members.containsKey(value.asText()))undeclared.add(value.asText());
                else members.get(value.asText()).add(entry.getKey());
            }
            if(!undeclared.isEmpty()){
                if(hostCounters)throw new IllegalArgumentException(FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC);
                com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                        Map.of("model.validation_error",FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC));
                throw FeedbackPlanner.assignmentUnknownTopic(undeclared);
            }
            var out=new ArrayList<Proposal>();
            // The model may echo known catalog entries with no current assignments. Such declarations
            // carry no evidence and must not become batch notes or force another paid classification.
            // Every supplied assignment still passes the planner's exact coverage/identity checks.
            for(var entry:rows.entrySet()){String key=entry.getKey();var row=entry.getValue();if(!members.get(key).isEmpty())out.add(new Proposal(key,row.get("title").asText(),row.get("observation").asText(),row.get("recommendation").asText(),members.get(key),row.has("selection")?json.treeToValue(row.get("selection"),FeedbackAnalysis.Selection.class):null));}
            if(out.size()>maxTopics){
                com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("model.validation_error","TOPIC_LIMIT_EXCEEDED"));
                throw FeedbackPlanner.topicLimitExceeded(out,maxTopics);
            }
            return List.copyOf(out);
        } catch(AgentException alreadyTyped) {
            throw alreadyTyped;
        } catch(Exception invalid){
            String reason=Set.of("INVALID_SCHEMA","TOPIC_LIMIT_EXCEEDED","ROW_NOT_OBJECT","SELECTION_SHAPE",
                    "SELECTION_ELEMENT_TYPE","ROW_FIELD_COUNT","ROW_COUNTER_TYPE","ROW_FIELD_TYPE",
                    "DUPLICATE_TOPIC_KEY","ASSIGNMENT_NOT_TEXT",FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC)
                    .contains(Objects.toString(invalid.getMessage(),""))?invalid.getMessage():"INVALID_TOPIC_OR_ASSIGNMENT";
            com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of("model.validation_error",reason));
            throw new AgentException("INVALID_ANALYSIS","Provider analysis validation failed: "+reason+" (max_topics="+maxTopics+")");
        }
    }
    public String pipelinePolicyHash(){return pipelineHash;}
    public boolean representativeReviewEnabled(){return true;}
    @Override public List<Proposal> writeReport(Input input,CallControl control){
        return writeReportDraft(input,control).topics();
    }
    @Override public ReportDraft writeReportDraft(Input input,CallControl control){
        var payload=new LinkedHashMap<String,Object>();
        var topics=new ArrayList<Map<String,Object>>();
        for(int i=0;i<input.children().size();i++){
            var topic=input.children().get(i);
            var row = new LinkedHashMap<String,Object>();
            row.put("topicId", "T"+(i+1));
            row.put("title", topic.title());
            row.put("confirmedObservation", topic.observation());
            if (topic.kind() != null) row.put("kind", topic.kind().name());
            row.put("evidence", input.groups().stream().filter(group->topic.members().contains(group.id()))
                    .map(FeedbackRerankConfirmation::modelEvidence).toList());
            if (input.video()!=null && topic.selection()!=null && !topic.selection().frameMs().isEmpty()) {
                var matched = input.video().moments().stream()
                        .filter(moment->topic.selection().frameMs().contains(moment.atMs()))
                        .map(DeepSeekFeedbackModels::editorialMoment).toList();
                if (!matched.isEmpty()) row.put("matchedVideoMoments", matched);
            }
            topics.add(row);
        }
        payload.put("topics",topics);
        payload.put("small_sample",FeedbackRerankConfirmation.smallSample(input.groups()));
        payload.put("text_limits",Map.of("observation",FeedbackReportWriting.OBSERVATION_LIMIT,
                "recommendation",FeedbackReportWriting.RECOMMENDATION_LIMIT,"replyDraft",FeedbackReportWriting.REPLY_LIMIT,
                "overallSummary",FeedbackReportWriting.SUMMARY_LIMIT,"videoComparison",FeedbackReportWriting.VIDEO_FACT_LIMIT));
        if(input.correction()!=null){
            String issue=input.correction().issue();
            String instruction=switch(issue){
                case "TEMPORARY_MODEL_FAILURE" -> "上次没有取得可用结果。请根据这次完整材料，按要求输出所有确认主题。";
                case FeedbackReportWriting.MISSING_TOPICS -> "上一稿漏写了主题。必须返回 topics 数组，按输入的 topicId 逐个撰写，每个确认主题恰好出现一次。总览不能代替主题正文。";
                case "NARRATIVE_EXAGGERATION" -> "上一稿在 overallSummary 或主题正文中触碰了防夸大词校验。请删除或改写「大多数/大部分/多数/一半/过半/几乎所有/清一色/一边倒/一致认为/普遍认为/所有人都」等跨全集概括词，改为紧扣当前已确认原话的平实客观表述，并完整输出所有确认主题。";
                default -> "上一稿未通过表达校验，请勿输出任何内部编号（如 T1/C1/D1/E1/G1/K1）、自行统计的条数/占比或夸大全称，并完整输出所有确认主题。";
            };
            payload.put("correction",Map.of("issue",issue,"instruction",instruction));
        }
        if(!input.reportFocus().isBlank())payload.put("report_focus",input.reportFocus());
        if(!input.videoTitle().isBlank())payload.put("video_title",input.videoTitle());
        putEditorialVideoContext(payload,input.video());
        String instruction=prompts.text(WRITE_PROMPT);
        var body=prompts.trace(WRITE_PROMPT,"WRITE_REPORT",instruction,List.of(),()->
                client.completeStructuredOnce(config.analysisModel(),client.messages(instruction,payload),2048,DeepSeekClient.FEEDBACK_WRITING_MAX_INPUT_BYTES,control));
        var rows=body.path("topics");
        if(!input.children().isEmpty() && (rows.isMissingNode() || rows.isArray() && rows.size()<input.children().size()))
            throw FeedbackReportWriting.missingTopics();
        if(!rows.isArray() || rows.size()!=input.children().size())throw new AgentException("INVALID_ANALYSIS","Incomplete report writing");
        var summary=new ArrayList<String>();
        var points=body.path("overallSummary");
        if(!points.isMissingNode() && !points.isArray())throw invalidProse();
        for(var point:points){
            if(!point.isTextual())throw invalidProse();
            summary.add(point.textValue().strip());
        }
        var proposals=new ArrayList<Proposal>();var seen=new HashSet<Integer>();
        for(var row:rows){
            String alias=row.path("topicId").asText();
            if(!alias.matches("T[1-5]"))throw new AgentException("INVALID_ANALYSIS","Unknown report topic");
            int index=Integer.parseInt(alias.substring(1))-1;
            if(index>=input.children().size() || !seen.add(index) || !row.path("observation").isTextual()
                    || !row.path("recommendation").isTextual())throw invalidProse();
            var child=input.children().get(index);
            String recommendation=row.path("recommendation").asText();
            var evidence=row.path("recommendationEvidence");
            boolean grounded=evidence.isArray() && !evidence.isEmpty();
            for(var id:evidence)if(!id.isTextual() || !child.members().contains(id.asText()))grounded=false;
            if(!grounded)recommendation="";
            var replyEvidence=row.path("replyDraftEvidence");
            var replyBinding=replyEvidence.path("expressionId").isTextual() && replyEvidence.path("quote").isTextual()
                    ?new ReplyEvidence(replyEvidence.path("expressionId").textValue(),replyEvidence.path("quote").textValue()):null;
            proposals.add(new Proposal(alias,child.title(),row.path("observation").textValue().strip(),
                    recommendation.strip(),List.of(child.id()),null,optionalProse(row,"tone"),
                    optionalProse(row,"replyDraft"),replyBinding,optionalProse(row,"videoComparison")));
        }
        return new ReportDraft(summary,proposals);
    }
    private static String optionalProse(JsonNode row,String field){
        var value=row.path(field);
        if(value.isMissingNode())return ""; // Historical fixtures did not provide these fields.
        if(!value.isTextual())throw invalidProse();
        return value.textValue().strip();
    }
    private static AgentException invalidProse(){
        return new AgentException("INVALID_ANALYSIS","Invalid report prose");
    }
    @Override public String rerankConfirmationHash(){
        return FeedbackObjects.sha((prompts.text(CONFIRM_PROMPT)+"\n"+prompts.text(WRITE_PROMPT)
                +"|two-stage-v7|"+config.analysisProtocolRevision()).getBytes(StandardCharsets.UTF_8));
    }
    private record EditorialMoment(long atMs, String time, String observation) {}
    private static void putEditorialVideoContext(Map<String,Object> payload,VideoContent.Facts video){
        if(video==null)return;
        var moments=video.moments().stream().map(DeepSeekFeedbackModels::editorialMoment).toList();
        var context=new LinkedHashMap<String,Object>();
        context.put("summary",clip(video.summary(),100));
        context.put("coverage",Objects.toString(video.coverage(),""));
        context.put("hasTranscript",video.transcript()!=null && !video.transcript().isBlank());
        context.put("sampledAtMs",video.sampledAtMs());
        context.put("moments",moments);
        payload.put("video_context",context);
    }
    private static EditorialMoment editorialMoment(VideoContent.Moment moment) {
        return new EditorialMoment(moment.atMs(), formatPlaybackTime(moment.atMs()), clip(moment.observation(), 160));
    }
    private static String formatPlaybackTime(long atMs) {
        long seconds = Math.max(0L, atMs) / 1000L;
        return String.format(Locale.ROOT, "%02d:%02d", seconds / 60L, seconds % 60L);
    }
    private static String clip(String value,int limit){
        return value.substring(0,value.offsetByCodePoints(0,Math.min(limit,value.codePointCount(0,value.length()))));
    }
    private static List<Long> frameSelection(JsonNode row,VideoContent.Facts video){
        var times=row.path("frameMs");
        if(!times.isArray() || times.size()!=1)return List.of();
        var at=times.get(0);
        if(!at.isIntegralNumber() || !at.canConvertToLong())return List.of();
        return FeedbackRerankConfirmation.matchedFrame(video,List.of(at.longValue()));
    }
    @Override public List<Proposal> confirmReranked(Input input,CallControl control){
        var evidence=new LinkedHashMap<String,Group>();
        var byId=new HashMap<String,Group>();
        for(var group:input.groups()){
            evidence.put("E"+(evidence.size()+1),group);
            if(byId.putIfAbsent(group.id(),group)!=null)
                throw new AgentException("INVALID_ANALYSIS","Candidate expression IDs are not unique");
        }
        var payload=new LinkedHashMap<String,Object>();
        var evidenceRows=FeedbackRerankConfirmation.confirmationEvidence(input.groups());
        int maxTopics=FeedbackRerankConfirmation.maxTopics(input.groups());
        payload.put("evidence",evidenceRows);
        payload.put("max_topics",maxTopics);
        if(input.correction()!=null){
            String issue=input.correction().issue();
            String instruction=switch(issue){
                case "TEMPORARY_MODEL_FAILURE" -> "上次没有取得可用结果。请根据这次完整材料，按要求重新确认有原话依据的主题。";
                case FeedbackRerankConfirmation.CONFIRMATION_TOPIC_LIMIT -> "上一轮确认的主题数超过了 max_topics 上限（"+maxTopics+"）。请合并相近主题，确保输出不超过 "+maxTopics+" 个主题。";
                case FeedbackRerankConfirmation.CONFIRMATION_SCHEMA_INVALID -> "上一轮未返回合法的 topics JSON 数组。请严格输出 {\"topics\":[...]}，禁止返回非数组或报错文本。";
                case FeedbackRerankConfirmation.CONFIRMATION_KIND_INVALID -> "上一轮输出的 kind 字段值不合法。若无需区分噪声请直接省略 kind 字段，绝不要输出 null 或非标枚举；正常主题用 \"SUBSTANTIVE\" 或省略，纯抽奖刷屏才用 \"INTERACTION_NOISE\"。";
                case FeedbackRerankConfirmation.CONFIRMATION_TEXT_TOO_LONG -> "上一轮主题标题或观察超过字数上限（title 最多 24 字，observation 最多 120 字）。请精炼保留有原话支撑的核心主题。";
                case FeedbackRerankConfirmation.CONFIRMATION_VALIDATION_EMPTY -> "上一轮确认结果中没有任何主题通过证据、字数与结构校验（例如若 report_focus 要求排查广告/带节奏，请按实质专题输出或围绕真正讨论焦点输出有效主题，禁止因误排除导致全盘落选）。请重新确认有原话支撑的有效主题。";
                case "NARRATIVE_EXAGGERATION" -> "上一轮标题或观察包含了跨全集夸大词，请删除「大多数/大部分/一边倒/普遍认为/所有人都」等表述并重新确认主题。";
                default -> "上一轮确认结果未通过校验（"+issue+"）。请根据这次完整材料，严格按规则重新输出有效的 topics 数组。";
            };
            payload.put("correction",Map.of("issue",issue,"instruction",instruction));
        }
        if(!input.reportFocus().isBlank())payload.put("report_focus",input.reportFocus());
        if(!input.videoTitle().isBlank())payload.put("video_title",input.videoTitle());
        putEditorialVideoContext(payload,input.video());
        boolean direct = input.groups().stream().allMatch(g -> g.candidateCluster()!=null && g.candidateCluster().startsWith("D"));
        String instruction=prompts.text(CONFIRM_PROMPT);
        var originalMessages=client.messages(instruction,payload);
        var messages=originalMessages;
        String requestInstruction=instruction;
        try {
            if(!direct && json.writeValueAsBytes(originalMessages).length>DeepSeekClient.FEEDBACK_CONFIRMATION_INPUT_BYTES){
                compactConfirmationEvidence(payload,evidenceRows);
                requestInstruction+="\n若有 evidenceFields 或 replyFields，各数组按对应字段顺序解读，其他规则相同。";
                messages=client.messages(requestInstruction,payload);
            }
            com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),Map.of(
                    "analysis.route",direct?"DIRECT_LLM":"VECTOR_RERANK",
                    "analysis.model_input_records",FeedbackRerankConfirmation.modelRecordCount(input.groups()),
                    "analysis.model_input_evidence_bytes",json.writeValueAsBytes(payload.get("evidence")).length,
                    "analysis.model_input_bytes",messages.get(messages.size()-1).get("content")
                            .getBytes(java.nio.charset.StandardCharsets.UTF_8).length));
        } catch (com.fasterxml.jackson.core.JsonProcessingException error) {
            throw new AgentException("INVALID_ANALYSIS","Cannot encode confirmation material");
        }
        var requestMessages=messages;
        var body=prompts.trace(CONFIRM_PROMPT,"CONFIRM_RERANKED",requestInstruction,List.of(),()->{
            if(direct)return client.completeFeedbackDirect(config.analysisModel(),requestMessages,control);
            if(input.video()==null)return client.completeFeedbackOnce(config.analysisModel(),requestMessages,control);
            return client.completeStructuredOnce(config.analysisModel(),requestMessages,1024,DeepSeekClient.FEEDBACK_CONFIRMATION_MAX_INPUT_BYTES,control);
        });
        var rows=body.path("topics");
        if(!rows.isArray()){
            com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                    Map.of("model.validation_error", FeedbackRerankConfirmation.CONFIRMATION_SCHEMA_INVALID));
            throw FeedbackRerankConfirmation.correction(FeedbackRerankConfirmation.CONFIRMATION_SCHEMA_INVALID);
        }
        if(rows.size()>maxTopics){
            com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                    Map.of("model.validation_error", FeedbackRerankConfirmation.CONFIRMATION_TOPIC_LIMIT));
            throw FeedbackRerankConfirmation.correction(FeedbackRerankConfirmation.CONFIRMATION_TOPIC_LIMIT);
        }
        var topics=new ArrayList<Proposal>();
        boolean invalidKind=false, textTooLong=false;
        for(var row:rows){
            if(!row.path("evidence").isArray() || row.path("evidence").isEmpty())continue;
            if(!validConfirmationText(row.path("title"),24) || !validConfirmationText(row.path("observation"),120)){
                if(row.path("title").isTextual() && !row.path("title").textValue().isBlank()
                        && row.path("observation").isTextual() && !row.path("observation").textValue().isBlank())textTooLong=true;
                continue;
            }
            var members=new ArrayList<String>();
            boolean valid=true;
            for(var edge:row.path("evidence")){
                String id=edge.path("expressionId").textValue();
                var group=id==null?null:evidence.getOrDefault(id,byId.get(id));
                // An expression identifies the candidate; its canonical group is already sealed in that record.
                if(group==null || members.contains(group.id())){valid=false;break;}
                members.add(group.id());
            }
            if(!valid)continue;
            var quotes=new LinkedHashSet<String>();
            for(var quote:row.path("quotes")){
                if(!quote.isTextual() || quotes.size()==3)continue;
                String id=quote.asText();
                var group=evidence.getOrDefault(id,byId.get(id));
                if(group!=null && members.contains(group.id()))quotes.add(group.id());
            }
            if(quotes.isEmpty())members.stream().distinct().limit(3).forEach(quotes::add);
            var kindValue = row.path("kind");
            FeedbackAnalysis.TopicKind kind = null;
            if (!kindValue.isMissingNode() && !kindValue.isNull() && !kindValue.asText("").isBlank()) {
                if ("INTERACTION_NOISE".equals(kindValue.textValue())) kind = FeedbackAnalysis.TopicKind.INTERACTION_NOISE;
                else if (!"SUBSTANTIVE".equals(kindValue.textValue())) {
                    invalidKind = true;
                    continue;
                }
            }
            topics.add(new Proposal("T"+(topics.size()+1),row.path("title").textValue(),row.path("observation").textValue(),
                    "",members,new FeedbackAnalysis.Selection(List.copyOf(quotes),frameSelection(row,input.video()),"COHERENT",true,"证据确认"),
                    "","",null,"",kind));
        }
        if(!rows.isEmpty() && topics.isEmpty()){
            String issue = invalidKind ? FeedbackRerankConfirmation.CONFIRMATION_KIND_INVALID
                    : textTooLong ? FeedbackRerankConfirmation.CONFIRMATION_TEXT_TOO_LONG
                    : FeedbackRerankConfirmation.CONFIRMATION_VALIDATION_EMPTY;
            com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                    Map.of("model.validation_error", issue));
            throw FeedbackRerankConfirmation.correction(issue);
        }
        return List.copyOf(topics);
    }

    private static void compactConfirmationEvidence(Map<String,Object> payload,List<Map<String,Object>> evidence){
        var evidenceFields=List.of("expressionId","groupId","source","text","context","playbackMs",
                "exactMessages","likes","likesAvailable","replies","rootCommentIds");
        var replyFields=List.of("id","parentId","text","likes","excerpt");
        var packed=new ArrayList<List<Object>>();
        for(var row:evidence){
            var cells=new ArrayList<Object>();
            for(String field:evidenceFields){
                Object value=row.get(field);
                if("replies".equals(field)){
                    var replies=new ArrayList<List<Object>>();
                    for(var reply:(List<?>)value){
                        var r=(FeedbackModels.Reply)reply;
                        replies.add(Arrays.asList(r.id(),r.parentId(),r.text(),r.likes(),r.excerpt()));
                    }
                    value=replies;
                }
                cells.add(value);
            }
            packed.add(cells);
        }
        payload.put("evidenceFields",evidenceFields);
        payload.put("replyFields",replyFields);
        payload.put("evidence",packed);
    }
    private static boolean validConfirmationText(com.fasterxml.jackson.databind.JsonNode node,int limit){
        String value=node.textValue();
        return value!=null && !value.isBlank() && value.codePointCount(0,value.length())<=limit;
    }
    public List<Proposal> analyzePipeline(Input input,CallControl control){
        var payload=new LinkedHashMap<String,Object>();payload.put("kind",input.kind());
        var childIds=new LinkedHashMap<String,String>();
        int max=input.kind()==FeedbackAnalysis.WorkKind.MERGE?Math.min(FeedbackSynthesis.MAX_TOPICS,input.children().size()):10;payload.put("max_topics",max);
        putVideoContext(payload, input.video());
        if(input.kind()==FeedbackAnalysis.WorkKind.CLASSIFY)payload.put("groups",input.groups().stream().map(g->FeedbackModelProjection.group(g,json)).toList());
        else {
            var material=FeedbackSynthesis.material(input.children());
            payload.putAll(material.payload());childIds.putAll(material.references());
            if(!input.groups().isEmpty()){
                payload.put("representative_review",true);
                payload.put("groups",input.groups().stream().map(g->FeedbackModelProjection.group(g,json)).toList());
                var bindings=new LinkedHashMap<String,List<String>>();childIds.forEach((alias,id)->bindings.put(alias,input.children().stream().filter(t->t.id().equals(id)).findFirst().orElseThrow().members()));payload.put("child_groups",bindings);
            }
        }
        if(input.kind()==FeedbackAnalysis.WorkKind.CLASSIFY && !input.knownTopics().isEmpty())
            payload.put("topic_directory",input.knownTopics().stream().map(t->Map.of("key",t.key(),"title",t.title())).toList());
        if(input.correction()!=null){
            var aliases=new HashMap<String,String>();childIds.forEach((alias,id)->aliases.put(id,alias));
            payload.put("correction",Map.of("missing",input.correction().missing().stream().map(id->aliases.getOrDefault(id,id)).toList(),
                    "duplicates",input.correction().duplicates().stream().map(id->aliases.getOrDefault(id,id)).toList(),"unknown_count",input.correction().unknown().size(),"issue",input.correction().issue()));
            if(!input.groups().isEmpty() && input.kind()==FeedbackAnalysis.WorkKind.MERGE)payload.put("previous_quality",input.correction().previousTopics().stream().filter(p->p.selection()!=null).map(p->Map.of("members",p.members().stream().map(id->aliases.getOrDefault(id,id)).toList(),"coherence",p.selection().coherence(),"distinct",p.selection().distinct())).toList());
        }
        boolean plainMerge = input.kind() == FeedbackAnalysis.WorkKind.MERGE && input.groups().isEmpty();
        String effectiveInstruction = plainMerge
                ? pipelineInstruction + "\n\u672c\u6b21 MERGE \u7684\u786c\u6027\u4e0a\u9650\uff1atopics \u6700\u591a " + max
                    + " \u4e2a\u5143\u7d20\u3002\u5199\u4f5c\u524d\u9650\u5b9a\u8bdd\u9898\u69fd\u4f4d\uff0c\u5199\u5b8c\u540e\u6570\u4e00\u904d\uff0c\u591a\u4e8e\u4e0a\u9650\u5219\u5148\u5f52\u5e76\u518d\u8f93\u51fa\u3002"
                : pipelineInstruction;
        var result=parse(prompts.trace("feedback.pipeline",input.correction()!=null?"CORRECTION":input.kind()==FeedbackAnalysis.WorkKind.MERGE && !input.groups().isEmpty()?"REPRESENTATIVE_REVIEW":input.kind().name(),effectiveInstruction,List.of(),()->client.complete(config.analysisModel(),client.messages(effectiveInstruction,payload),config.analysisMaxTokens(),control,true)),max,true,input.kind()==FeedbackAnalysis.WorkKind.CLASSIFY);
        if(childIds.isEmpty())return result;
        return result.stream().map(p->new Proposal(p.key(),p.title(),p.observation(),p.recommendation(),
                p.members().stream().map(id->childIds.getOrDefault(id,id)).toList(),p.selection())).toList();
    }
    private com.fasterxml.jackson.databind.JsonNode complete(Input input,Map<String,Object> payload,CallControl control){
        if(input.correction()==null)return prompts.trace("feedback.analysis","CLASSIFY",instruction,List.of(),()->client.complete(config.analysisModel(),client.messages(instruction,payload),config.analysisMaxTokens(),control,true));
        var c=input.correction();var expected=new HashSet<String>();
        input.groups().forEach(g->expected.add(g.id()));input.children().forEach(t->expected.add(t.id()));
        var previous=new LinkedHashMap<String,String>();
        for(var topic:c.previousTopics())if(topic.key()!=null && topic.key().matches("T(?:[1-9]|[1-9][0-9]|100)"))
            for(String id:topic.members())if(expected.contains(id))previous.putIfAbsent(id,topic.key());
        // Previous prose is already durable in the rejected input. It is optional retry guidance, never new evidence.
        var correction=new LinkedHashMap<String,Object>();
        correction.put("previous_assignments",previous);
        correction.put("missing",c.missing().stream().filter(expected::contains).toList());
        correction.put("duplicates",c.duplicates().stream().filter(expected::contains).toList());
        correction.put("unknown_count",c.unknown().size());
        correction.put("issue",c.issue());
        if("TOPIC_LIMIT_EXCEEDED".equals(c.issue())){
            // Do not anchor the retry to the partition that exceeded the limit.
            correction.remove("previous_assignments");
            correction.put("target_topics",Math.min(input.groups().size(), FeedbackSynthesis.MAX_TOPICS / 2));
            correction.put("instruction","请从原始表达重新归类。先按 target_topics 规划主类，在观察中保留子类、少数意见与分歧。"
                    + "不要为每个细节单设主题。确需区分时可以增加主类，但新旧主题合计不超过 "+FeedbackSynthesis.MAX_TOPICS+" 个。"
                    + "只声明本批用到的主题，所有输入 ID 各分配一次，分配前核对每个主题编号已声明。");
        }
        boolean unknownTopic = FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC.equals(c.issue());
        if(unknownTopic){
            correction.clear();
            correction.put("issue",c.issue());
            var omitted=FeedbackPlanner.undeclaredTopicKeys(c.unknown());
            if(!omitted.isEmpty())correction.put("undeclared_topic_keys",omitted);
            correction.put("instruction","请重做本批完整结果。每个主题在本轮 topics 中定义一次，并把输入 ID 直接写在该主题的 members 中，即使该键来自 known_topics。每个本批输入 ID 必须且只能分配一次。");
        }
        payload.put("correction",Collections.unmodifiableMap(correction));
        String promptId = regroup(input) ? REGROUP : "feedback.analysis";
        String retryInstruction = prompts.text(promptId);
        for(int detail=0;;detail++){
            try { return prompts.trace(promptId,"CORRECTION",retryInstruction,List.of(),()->client.complete(config.analysisModel(),client.messages(retryInstruction,payload),config.analysisMaxTokens(),control,true)); }
            catch(AgentException tooLarge){
                if(unknownTopic || !"MODEL_CONTEXT_TOO_LARGE".equals(tooLarge.code()) || detail==2)throw tooLarge;
                // Both messages and the full provider envelope are guarded before any network call or model charge.
                // Keep all source/video facts; reduce optional diagnostics, then regenerate from the original input.
                if(detail==0)payload.put("correction",Map.of("issue",c.issue()));else payload.remove("correction");
            }
        }
    }
}
