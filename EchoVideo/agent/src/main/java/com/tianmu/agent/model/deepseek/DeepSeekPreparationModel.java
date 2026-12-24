package com.tianmu.agent.model.deepseek;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AdaptivePolicy;
import com.tianmu.agent.core.TurnScope;
import com.tianmu.agent.harness.trace.TraceAttributes;
import io.opentelemetry.api.trace.Span;
import com.tianmu.agent.core.ExecutionPolicySnapshot.Context;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.model.ModelPageContext;
import com.tianmu.agent.preparation.PreparationModelPort;
import com.tianmu.agent.preparation.TaskMeaning;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.runtime.control.CallControl;
import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import static com.tianmu.agent.model.deepseek.StructuredModelOutput.*;

final class DeepSeekPreparationModel implements PreparationModelPort {
    private record CandidateView(String id,String label,String description,String boundary,String skill,
                                 List<String> requiredConditions,Intent category) {
        CandidateView(IntentCandidate candidate) {
            this(candidate.id(),candidate.label(),candidate.description(),candidate.boundary(),candidate.skill(),
                    candidate.requiredConditions(),candidate.category());
        }
    }
    private final DeepSeekClient client;
    private final DeepSeekProperties config;
    private final ObjectMapper mapper;
    private final String emotionPrompt, understandingPrompt, intentPrompt, legacyIntentPrompt, videoMatchPrompt, plannerPrompt;
    private final PromptCatalog prompts;
    private String jointPrompt() {
        return "联合识别。以下两个子任务各自的输出格式只适用于其对应子对象。\n"+
                "子任务 recognition\n"+intentPrompt+"\n子任务 understanding\n"+understandingPrompt+
                "\n只返回一个 JSON 对象，仅含 recognition 和 understanding 两个子对象。";
    }
    DeepSeekPreparationModel(DeepSeekClient client, DeepSeekProperties config, ObjectMapper mapper, PromptCatalog prompts) {
        this.client = client; this.config = config; this.mapper = mapper;this.prompts=prompts;
        String common = "\n\n" + prompts.text("common.json-output");
        emotionPrompt = prompts.text("preparation.emotion") + common;
        understandingPrompt = prompts.text("preparation.understanding") + common;
        intentPrompt = prompts.text("preparation.intent") + common;
        legacyIntentPrompt = prompts.text("preparation.intent-legacy") + common;
        videoMatchPrompt = prompts.text("preparation.video-match") + common;
        plannerPrompt = prompts.text("preparation.planner") + common;
    }
    private Map<String, Object> context(Input input, CallControl control, boolean includeTaskContext) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("memory", Context.usesCompactPreparation(client.harnessProjection(control))
                ? preparationMemory(input, includeTaskContext) : legacyMemory(input));
        payload.put("query", input.query());
        return payload;
    }
    private JsonNode legacyMemory(Input input) {
        JsonNode memory = mapper.valueToTree(input.memory());
        memory.path("recent").forEach(message -> ((ObjectNode) message).remove("at"));
        memory.path("persistent").forEach(item -> ((ObjectNode) item).remove("expiresAt"));
        return memory;
    }
    private ObjectNode preparationMemory(Input input, boolean includeTaskContext) {
        var source = input.memory();
        var memory = mapper.createObjectNode();
        var recent = memory.putArray("recent");
        for (var message : source.recent()) {
            recent.addObject().put("role", message.role()).put("text", message.text());
        }
        if (!includeTaskContext) return memory;
        if (source.olderSummary() != null && !source.olderSummary().isBlank()) memory.put("olderSummary", source.olderSummary());
        if (!source.compaction().isEmpty()) {
            var compaction = memory.putArray("compaction");
            for (var segment : source.compaction()) {
                ObjectNode content = mapper.valueToTree(segment.content());
                content.path("claims").forEach(claim -> {
                    if (claim instanceof ObjectNode fact) fact.remove("source_refs");
                });
                compaction.add(content);
            }
        }
        var focus = source.focus();
        if (focus != null && !focus.request().equals(input.query())) {
            var prior = memory.putObject("focus").put("request", focus.request());
            if (focus.referenceVideoId() != null) prior.put("referenceVideoId", focus.referenceVideoId());
            if (focus.task() != null) prior.set("task", mapper.valueToTree(focus.task()));
        }
        var environment = ModelPageContext.project(source.environment(), input.query());
        if (!environment.isEmpty()) memory.set("environment", mapper.valueToTree(environment));
        return memory;
    }
    private JsonNode call(String id,String variant,String prompt, Map<String, Object> payload, CallControl control, int tokens) {
        return prompts.trace(id,variant,prompt,java.util.List.of("common.json-output"),()->client.complete(config.preparationModel(), client.preparationMessages(prompt,payload,control,tokens), tokens, control));
    }
    @Override public String revision() {
        return revision(client.defaultHarnessProjection());
    }
    @Override public String revision(String projection) {
        return revision(projection, false);
    }
    @Override public String revision(String projection, boolean aiFirst) {
        String inputVersion = Context.scoped(projection) ? "preparation-input-v5" : Context.usesCompactPreparation(projection) ? "preparation-input-v4" : "preparation-input-v3";
        try {
            var material = new java.util.ArrayList<>(java.util.List.of("chat-native-v1",inputVersion,config.baseUrl().toString(),config.preparationModel(),config.preparationMaxTokens(),emotionPrompt,understandingPrompt,intentPrompt,legacyIntentPrompt,videoMatchPrompt));
            if (aiFirst) material.addAll(java.util.List.of("planner-input-v2", plannerPrompt));
            return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256")
                    .digest(mapper.writeValueAsBytes(material)));
        } catch(Exception error){throw new IllegalStateException("Cannot fingerprint preparation model",error);}
    }
    @Override
    public PreparationPlan plan(Input input, List<com.tianmu.agent.query.VideoSearchPort.Candidate> candidates,
                                CallControl control) {
        return plan(input, candidates, null, control);
    }

    @Override
    public PreparationPlan plan(Input input, List<com.tianmu.agent.query.VideoSearchPort.Candidate> candidates,
                                com.tianmu.agent.query.VideoPagePort.Page targetPage, CallControl control) {
        var payload = new LinkedHashMap<String, Object>();
        payload.put("query", input.query());
        payload.put("businessDate", input.businessDate().toString());
        var zone = com.tianmu.agent.core.DanmakuTypes.ZONE;
        var now = input.requestedAt().atZone(zone).toLocalDateTime().withNano(0);
        com.tianmu.agent.preparation.TaskTimeText.rollingFeedbackDays(input.query()).ifPresent(days -> {
            var format = java.time.format.DateTimeFormatter.ISO_LOCAL_DATE_TIME;
            var end = com.tianmu.agent.preparation.TaskTimeText.completeSevenDays(input.query())
                    ? now.toLocalDate().atStartOfDay() : now;
            payload.put("rollingFeedbackRange", Map.of("mode","explicit",
                    "start",format.format(end.minusDays(days)), "end", format.format(end)));
        });
        if (com.tianmu.agent.preparation.TaskTimeText.currentWeek(input.query())) {
            var format = java.time.format.DateTimeFormatter.ISO_LOCAL_DATE_TIME;
            payload.put("rollingFeedbackRange",Map.of("mode","explicit","start",
                    format.format(now.toLocalDate().with(java.time.DayOfWeek.MONDAY).atStartOfDay()),"end",format.format(now)));
        } else {
            com.tianmu.agent.preparation.TaskTimeText.currentWeekDay(input.query(), input.businessDate()).ifPresent(day -> {
                var format = java.time.format.DateTimeFormatter.ISO_LOCAL_DATE_TIME;
                payload.put("rollingFeedbackRange", Map.of("mode", "explicit",
                        "start", format.format(day.atStartOfDay()),
                        "end", format.format(day.plusDays(1).atStartOfDay())));
            });
        }
        payload.put("businessTime", now.toString());
        payload.put("intentCandidates", input.intentCandidates().stream().map(CandidateView::new).toList());
        var memory = preparationMemory(input, true);
        // Unlike legacy task projections, the planner always sees the saved focus and actual page.
        if (input.memory().focus() != null) memory.set("focus", mapper.valueToTree(input.memory().focus()));
        memory.remove("environment");
        payload.put("memory", memory);
        var page = input.memory().environment();
        if (page != null) {
            var facts = new LinkedHashMap<String, Object>();
            facts.put("videoId", page.videoId());
            facts.put("videoTitle", page.videoTitle());
            facts.put("playbackMs", page.playbackMs());
            facts.put("canReadFeedback", input.scope().videoIds().contains(Long.parseLong(page.videoId())));
            if (targetPage != null && page.videoId().equals(targetPage.videoId()) && targetPage.publishedAt() != null) {
                var published = targetPage.publishedAt().atZone(zone).toLocalDateTime().withNano(0);
                facts.put("publishedAt", published.toString());
                facts.put("publishedDate", published.toLocalDate().toString());
            }
            payload.put("page", facts);
        } else if (targetPage != null) {
            var targetFacts = new LinkedHashMap<String, Object>();
            targetFacts.put("videoId", targetPage.videoId());
            targetFacts.put("title", targetPage.title());
            targetFacts.put("durationMs", targetPage.durationMs());
            if (targetPage.publishedAt() != null) {
                var published = targetPage.publishedAt().atZone(zone).toLocalDateTime().withNano(0);
                targetFacts.put("publishedAt", published.toString());
                targetFacts.put("publishedDate", published.toLocalDate().toString());
            }
            payload.put("targetVideo", targetFacts);
        }
        payload.put("candidates", candidates.stream().map(candidate -> {
            var published = candidate.publishedAt().atZone(zone).toLocalDateTime().withNano(0);
            return Map.<String, Object>of(
                    "videoId", candidate.videoId(), "title", candidate.title(), "durationMs", candidate.durationMs(),
                    "publishedDate", published.toLocalDate().toString(),
                    "publishedAt", published.toString());
        }).toList());
        JsonNode result = call("preparation.planner", "AI_FIRST", plannerPrompt, payload, control, 1024);
        return parsePlan(result);
    }

    static PreparationPlan parsePlan(JsonNode result) {
        fields(result, "primary", "related", "matchedVideoIds", "sources", "deliveryMode", "reportFocus",
                "timeRange", "playbackRange", "forceReanalysis", "forceVideoRefresh", "screenTextOnly", "continuePriorFocus", "needsClarification",
                "clarificationQuestion", "issue", "missingFields");
        var ids = new java.util.ArrayList<Long>();
        for (var value : array(result, "matchedVideoIds", 20)) {
            if (value.isIntegralNumber() && value.canConvertToLong()) ids.add(value.longValue());
            else if (value.isTextual() && value.textValue().matches("[1-9][0-9]{0,18}"))
                ids.add(Long.parseLong(value.textValue()));
            else throw new IllegalArgumentException("Invalid planner video ID");
        }
        var sources = java.util.EnumSet.noneOf(com.tianmu.agent.core.AnalysisContract.Source.class);
        for (String source : strings(result, "sources", 3, 16))
            if (!sources.add(com.tianmu.agent.core.AnalysisContract.Source.valueOf(source.toUpperCase(java.util.Locale.ROOT))))
                throw new IllegalArgumentException("Duplicate planner source");
        var time = result.get("timeRange");
        PlanTimeRange timeRange = null;
        if (!time.isNull()) {
            fields(time, "mode", "start", "end");
            timeRange = new PlanTimeRange(TimeMode.valueOf(text(time, "mode").toUpperCase(java.util.Locale.ROOT)),
                    nullableText(time, "start", 19), nullableText(time, "end", 19));
        }
        var playback = result.get("playbackRange");
        PlanPlaybackRange playbackRange = null;
        if (!playback.isNull()) {
            fields(playback, "startMs", "endMs");
            var start = playback.get("startMs");
            var end = playback.get("endMs");
            if (!start.isIntegralNumber() || !start.canConvertToLong() || !end.isIntegralNumber() || !end.canConvertToLong())
                throw new IllegalArgumentException("Planner playback bounds must be integers");
            playbackRange = new PlanPlaybackRange(start.longValue(), end.longValue());
        }
        String question = nullableText(result, "clarificationQuestion", 2000);
        var issue = ClarificationIssue.valueOf(text(result, "issue"));
        var missing = strings(result, "missingFields", 8, 80);
        boolean explicitNoClarification = result.get("needsClarification").isNull()
                && question == null && issue == ClarificationIssue.NONE && missing.isEmpty();
        boolean needsClarification = !explicitNoClarification && flag(result, "needsClarification");
        return new PreparationPlan(text(result, "primary"), strings(result, "related", 4, 80), ids, sources,
                DeliveryMode.valueOf(text(result, "deliveryMode").toUpperCase(java.util.Locale.ROOT)),
                java.util.Objects.requireNonNull(nullableText(result, "reportFocus", 120)), timeRange, playbackRange,
                flag(result, "forceReanalysis"), flag(result, "forceVideoRefresh"),
                flag(result, "screenTextOnly"), flag(result, "continuePriorFocus"), needsClarification,
                question, issue, missing);
    }

    private static JsonNode array(JsonNode result, String name, int maximum) {
        var value = result.get(name);
        if (!value.isArray() || value.size() > maximum) throw new IllegalArgumentException("Invalid planner list");
        return value;
    }

    private static List<String> strings(JsonNode result, String name, int maxCount, int maxLength) {
        var items = new java.util.ArrayList<String>();
        for (var item : array(result, name, maxCount)) {
            if (!item.isTextual() || item.textValue().length() > maxLength)
                throw new IllegalArgumentException("Invalid planner list item");
            items.add(item.textValue());
        }
        return items;
    }

    private static String nullableText(JsonNode result, String name, int maximum) {
        var value = result.get(name);
        if (value.isNull()) return null;
        if (!value.isTextual() || value.textValue().length() > maximum)
            throw new IllegalArgumentException("Invalid planner text field");
        return value.textValue();
    }

    private static boolean flag(JsonNode result, String name) {
        var value = result.get(name);
        if (!value.isBoolean()) throw new IllegalArgumentException("Invalid planner boolean field");
        return value.booleanValue();
    }

    @Override
    public List<Long> matchOwnedVideos(Input input, List<com.tianmu.agent.query.VideoSearchPort.Candidate> candidates,
                                       CallControl control) {
        if (candidates == null || candidates.isEmpty()) return List.of();
        var payload = new LinkedHashMap<String, Object>();
        payload.put("query", input.query());
        payload.put("candidates", candidates.stream().map(candidate -> {
            var view = new LinkedHashMap<String, Object>();
            view.put("videoId", candidate.videoId());
            view.put("title", candidate.title());
            view.put("publishedDate", candidate.publishedAt().atZone(java.time.ZoneId.of("Asia/Shanghai")).toLocalDate().toString());
            view.put("durationMs", candidate.durationMs());
            return view;
        }).toList());
        JsonNode result = call("preparation.video-match", "OWNED_VIDEO", videoMatchPrompt, payload, control, 256);
        fields(result, "videoIds");
        if (!result.path("videoIds").isArray() || result.path("videoIds").size() > 20)
            throw new IllegalArgumentException("Invalid owned video match");
        var ids = new java.util.ArrayList<Long>();
        for (var item : result.path("videoIds")) {
            long id;
            if (item.isNumber()) id = item.longValue();
            else if (item.isTextual() && item.textValue().matches("[1-9][0-9]{0,18}")) id = Long.parseLong(item.textValue());
            else throw new IllegalArgumentException("Invalid owned video id");
            if (!ids.contains(id)) ids.add(id);
        }
        return List.copyOf(ids);
    }

    public Emotion emotion(Input input, CallControl control) {
        JsonNode result = call("preparation.emotion","CLASSIFY",emotionPrompt, context(input,control,false), control, 128);
        fields(result, "emotion"); return Emotion.valueOf(text(result, "emotion"));
    }
    public Intent intent(Input input, CallControl control) {
        return recognizeIntent(input,control).intent();
    }
    @Override public IntentRecognition recognizeIntent(Input input,CallControl control) {
        // Explicit legacy adapter inputs retain their old response contract.
        if(input.intentCandidates().isEmpty()) {
            JsonNode result=call("preparation.intent-legacy","LEGACY",legacyIntentPrompt,context(input,control,true),control,128);
            fields(result,"intent");return new IntentRecognition(Intent.valueOf(text(result,"intent")),null,java.util.List.of(),java.util.List.of());
        }
        var payload = new LinkedHashMap<String, Object>();
        payload.put("intentCandidates", input.intentCandidates().stream().map(CandidateView::new).toList());
        payload.putAll(context(input,control,true));
        JsonNode result=call("preparation.intent","CANDIDATES",intentPrompt,payload,control,256);
        return parseIntent(input,result);
    }
    private IntentRecognition parseIntent(Input input,JsonNode result) {
        fields(result,"primary","related");
        if(!result.path("related").isArray() || result.path("related").size()>4)throw new IllegalArgumentException("Invalid related goals");
        var related=new java.util.ArrayList<String>();
        for(var item:result.path("related")){if(!item.isTextual())throw new IllegalArgumentException("Invalid related goal");related.add(item.textValue());}
        return com.tianmu.agent.preparation.IntentCandidateCatalog.validate(input,
                new IntentRecognition(Intent.UNKNOWN,text(result,"primary"),related,input.intentCandidates()));
    }
    public Understanding understand(Input input, CallControl control) {
        Specification candidate;
        try {
            candidate = TaskMeaning.defaults().resolve(input.query(), input.businessDate(), input.requestedAt(), input.memory());
        } catch (AgentException ambiguous) {
            if (!"AMBIGUOUS_ANALYSIS_SOURCES".equals(ambiguous.code())) throw ambiguous;
            return clarification(input, new Specification("unclassified", Map.of(), Map.of()), true, control);
        }
        return clarification(input, candidate, false, control);
    }
    @Override
    public Understanding clarification(Input input, Specification taskCandidate, boolean requiresClarification, CallControl control) {
        var payload = context(input,control,true);
        payload.put("businessDate", input.businessDate().toString());
        ObjectNode candidate = mapper.valueToTree(taskCandidate);
        candidate.put("requiresClarification", requiresClarification);
        payload.put("serverTaskCandidate", candidate);
        JsonNode result = call("preparation.understanding","CLARIFICATION",understandingPrompt, payload, control, config.preparationMaxTokens());
        return parseUnderstanding(result);
    }
    @Override public boolean supportsJoint(){return true;}
    @Override public Joint joint(Input input,Specification task,boolean required,CallControl control) {
        var payload=context(input,control,true);
        payload.put("businessDate",input.businessDate().toString());
        payload.put("intentCandidates",input.intentCandidates().stream().map(CandidateView::new).toList());
        ObjectNode candidate=mapper.valueToTree(task);
        candidate.put("requiresClarification",required);
        payload.put("serverTaskCandidate",candidate);
        var result=call("preparation.understanding","JOINT_V1",jointPrompt(),payload,control,config.preparationMaxTokens());
        fields(result,"recognition","understanding");
        return new Joint(parseIntent(input,result.path("recognition")),parseUnderstanding(result.path("understanding")));
    }
    @Override public boolean supportsJointV2(){return true;}
    @Override public String policyRevision(String projection,AdaptivePolicy policy,boolean emotion) {
        if(policy==null || !policy.jointV2())return PreparationModelPort.super.policyRevision(projection,policy,emotion);
        var prompt=prompts.get("preparation.joint");
        try {
            var contract=List.of("joint-v2.0",revision(projection),prompt.version(),prompt.content(),policy.tuning(),emotion);
            return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256")
                    .digest(mapper.writeValueAsBytes(contract)));
        } catch(Exception e){throw new IllegalStateException("Cannot fingerprint joint recognition",e);}
    }
    private record ShortCandidate(String id,String label,String boundary,List<String> requiredConditions) {}
    private Object candidate(IntentCandidate c,boolean compact) {
        // Extensions without an explicit boundary keep their full descriptions.
        if(!compact || c.boundary()==null || c.boundary().isBlank() || c.label().equals(c.id()))
            return new CandidateView(c);
        return new ShortCandidate(c.id(),c.label(),c.boundary(),c.requiredConditions());
    }
    private static boolean focusOnly(Input input,TurnScope scope) {
        var focus=input.memory().focus();
        if(focus==null || scope.explicitHistory() || scope.topic()!=TurnScope.Topic.CONTINUE
                || !focus.sourceRunId().equals(scope.anchorRunId()) || focus.referenceVideoId()!=null
                || focus.request().contains("已截断") || input.memory().environment()!=null)return false;
        if(!focus.request().matches("(?s).*(?:什么是|解释|是什么|是什么意思).{0,32}"))return false;
        return input.query().strip().matches("(?:再|继续)(?:举|给)(?:一|另一个|两|几)?个?(?:这种|该|这个)?(?:概念|手法|剪辑手法|技巧)?的?(?:例子|示例)(?:[，,]只用[一二两三四五0-9]句话)?[。！？?]?")
            || input.query().strip().matches("再用更?通俗的话解释刚才的概念(?:[，,]只写一句)?[。？?]?");
    }
    @Override public Joint jointV2(Input input,Specification task,boolean required,boolean emotion,TurnScope scope,CallControl control) {
        var tuning=control.frozenContext().adaptive().tuning();
        var candidates=input.intentCandidates().stream().map(c->candidate(c,tuning.compactCandidates())).toList();
        var memory=preparationMemory(input,true);
        boolean focused=tuning.focusedHistory() && !required && "unclassified".equals(task.type()) && focusOnly(input,scope);
        var options=tuning.response();
        String subject=null;
        if(options!=null && options.selection()!=AdaptivePolicy.Dynamic.OFF) {
            var need=com.tianmu.agent.preparation.ResponsePlanner.dependency(input.query(),scope);
            boolean scopedFocus=!required && "unclassified".equals(task.type()) && input.memory().environment()==null
                    && input.memory().focus()!=null && input.memory().focus().referenceVideoId()==null
                    && input.memory().focus().sourceRunId().equals(scope.anchorRunId())
                    && !input.memory().focus().request().contains("已截断")
                    && input.memory().focus().request().matches("(?s).*(?:什么是|解释|是什么意思|是什么).{0,32}")
                    && (need==com.tianmu.agent.core.ResponsePlan.Need.TOPIC || need==com.tianmu.agent.core.ResponsePlan.Need.NEW_EXAMPLE);
            TraceAttributes.apply(Span.current(),Map.of("context.reference_need",need.name(),"context.selection_mode",options.selection().name()));
            if(options.selection()==AdaptivePolicy.Dynamic.ENFORCE) {
                if(scopedFocus)subject=com.tianmu.agent.preparation.ResponsePlanner.subject(input.memory().focus().request());
                focused=subject!=null;
            }
        }
        if(options!=null && options.performance()!=null && options.performance().sufficiency()==AdaptivePolicy.Dynamic.ENFORCE
                && !required && "unclassified".equals(task.type())
                && com.tianmu.agent.model.ContextSelector.selfContainedTitle(input.query(),scope,input.memory())
                && memory.path("recent") instanceof com.fasterxml.jackson.databind.node.ArrayNode recent){
            while(recent.size()>2)recent.remove(0);
        }
        if(focused) {
            memory.removeAll();
            memory.putObject("focus").put("request",subject==null?input.memory().focus().request():subject);
        }
        var payload=new LinkedHashMap<String,Object>();
        payload.put("intentCandidates",candidates);
        payload.put("emotionEnabled",emotion);
        payload.put("businessDate",input.businessDate().toString());
        payload.put("topic",scope.topic().name());
        payload.put("resource",scope.resource().name());
        ObjectNode candidate=mapper.createObjectNode();
        candidate.put("type",task.type()).put("requiresClarification",required);
        candidate.set("conditions",mapper.valueToTree(task.conditions()));
        if(task.analysis()!=null)candidate.set("analysis",mapper.valueToTree(task.analysis()));
        payload.put("serverTaskCandidate",candidate);
        payload.put("memory",memory);
        payload.put("query",input.query());
        String id="preparation.joint";
        String prompt=prompts.text(id);
        try {
            TraceAttributes.apply(Span.current(),Map.of("preparation.candidate_bytes",mapper.writeValueAsBytes(candidates).length,
                    "preparation.history_bytes",mapper.writeValueAsBytes(memory).length,"preparation.history_mode",focused?"FOCUS":"FULL"));
        } catch(com.fasterxml.jackson.core.JsonProcessingException e){throw new IllegalArgumentException("Invalid joint input",e);}
        try {
            var response=prompts.trace(id,"JOINT_V2",prompt,List.of(),()->client.complete(config.preparationModel(),
                    client.preparationMessages(prompt,payload,control,config.preparationMaxTokens()),config.preparationMaxTokens(),control));
            var joint=JointRecognition.parse(input,response,emotion);
            TraceAttributes.apply(Span.current(),Map.of("preparation.output_state","VALID",
                    "preparation.emotion_degraded",joint.emotionInvalid()));
            return joint;
        } catch(AgentException error) {
            if(!"INVALID_MODEL_RESPONSE".equals(error.code()))throw error;
            TraceAttributes.apply(Span.current(),Map.of("preparation.output_state","MALFORMED"));
            throw new MalformedJoint();
        } catch(MalformedJoint | IllegalArgumentException e) {
            TraceAttributes.apply(Span.current(),Map.of("preparation.output_state",e instanceof MalformedJoint?"MALFORMED":"REJECTED"));
            throw e;
        }
    }
    private Understanding parseUnderstanding(JsonNode result) {
        boolean structured=result.has("issue") || result.has("missingFields");
        if(structured)fields(result,"needsClarification","clarificationQuestion","conditions","rewrittenQuery","issue","missingFields");
        else fields(result, "needsClarification", "clarificationQuestion", "conditions", "rewrittenQuery");
        if (!result.path("needsClarification").isBoolean() || !result.path("conditions").isObject())
            throw new IllegalArgumentException("Invalid understanding structure");
        for (String key : new String[]{"clarificationQuestion", "rewrittenQuery"})
            if (!result.path(key).isNull() && !result.path(key).isTextual())
                throw new IllegalArgumentException("Invalid understanding text");
        Map<String, Object> conditions = mapper.convertValue(result.path("conditions"),
                new com.fasterxml.jackson.core.type.TypeReference<Map<String, Object>>() {});
        if(conditions.get("sources") instanceof java.util.Collection<?> || conditions.get("sources") instanceof Map<?,?>)
            conditions.remove("sources");
        boolean clarify = result.path("needsClarification").booleanValue();
        String rewrite = result.path("rewrittenQuery").textValue();
        if(!structured)return new Understanding(clarify,result.path("clarificationQuestion").textValue(),conditions,rewrite);
        if(!result.path("issue").isTextual() || !result.path("missingFields").isArray())throw new IllegalArgumentException("Invalid clarification issue");
        var missing=new java.util.ArrayList<String>();
        for(var field:result.path("missingFields")){if(!field.isTextual())throw new IllegalArgumentException("Invalid missing field");missing.add(field.textValue());}
        return new Understanding(clarify,result.path("clarificationQuestion").textValue(),conditions,rewrite,ClarificationIssue.valueOf(result.path("issue").asText()),missing);
    }
}
