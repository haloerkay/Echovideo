package com.tianmu.agent.preparation;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import java.time.*;
import java.util.*;

/** Reconcile untrusted proposals against the original task without issuing tools or mutating a run. */
final class PreparationResolver {
    private final TaskMeaning meaning;
    PreparationResolver(TaskMeaning meaning){this.meaning=meaning;}
    record Resolved(Specification effective, Intent recognized, IntentRecognition recognition,
                    Resolution resolution, String rewritten, String question) {}

    Resolved resolve(Input contextInput, Specification specification, String query, boolean resourceLookup,
                     Long durationMs, Optional<Clarification> requiredConditions, IntentRecognition recognition,
                     Understanding result, Set<String> degraded) {
        var recognized=recognition.intent();
        var effective=specification;
        String mergeReason="RULE_MATCHED",clarificationReason="NONE";

        if(requiredConditions.isEmpty() && specification.type().equals("unclassified")) {
            try {
                var candidate=meaning.reportCandidate(contextInput,recognition);
                if(candidate.isPresent()){effective=candidate.get();mergeReason="CAPABILITY_DEFAULTS";}
            } catch(AgentException e) {
                if(!e.code().equals("AMBIGUOUS_ANALYSIS_SOURCES"))throw e;
                requiredConditions=Optional.of(new Clarification(true,e.getMessage()));
            }
        }
        authorizeTask(effective,contextInput.scope());
        var defaults=defaultFields(effective,contextInput);
        if(requiredConditions.isEmpty() && (degraded.contains("understanding") || degraded.contains("intent") && effective.type().equals("unclassified")))
            throw new AgentException("MODEL_UNAVAILABLE","前置识别暂不可用，请稍后重试。");
        if (requiredConditions.isPresent()) {
            result=Understanding.clarify(requiredConditions.get().question());clarificationReason="REQUIRED_CONDITIONS";
        } else if (recognized == Intent.UNKNOWN && effective.type().equals("unclassified")) {
            result=Understanding.clarify("你希望完成什么任务？请简要说明目标。");clarificationReason="UNKNOWN_GOAL";
        } else if(effective.type().equals("unclassified") && !validIntent(effective.type(),recognized)) {
            result=Understanding.clarify(recognized==Intent.DANMAKU_REPORT?"请说明要生成哪类报告，以及要处理的视频。":"要查询哪个视频的什么数据？请补充必要条件。");
            clarificationReason="UNRESOLVED_TASK";
        } else {
            // A parser miss is not a contradiction. An authoritative original/page-derived
            // task also does not become ambiguous because a model misclassified or omitted it.
            if(!validIntent(effective.type(),recognized) && !effective.type().equals("unclassified")){
                recognized=intentFor(effective.type());mergeReason="RULE_PRESERVED";
                recognition=hostSelection(recognition,effective.type(),recognized);
            }
            if(result.needsClarification() && result.issue()==ClarificationIssue.MISSING_FIELDS
                    && !effective.type().equals("unclassified") && missingSatisfied(result,effective)){
                result=Understanding.proceed(effective.conditions(),null);mergeReason="DEFAULTS_SATISFIED";
            } else if(!result.needsClarification() && !resourceLookup && !validConditions(effective.conditions(),result.conditions())){
                // Discard unsupported model values; never substitute them into the frozen task.
                if(!effective.type().equals("unclassified")){
                    result=Understanding.proceed(effective.conditions(),null);mergeReason="MODEL_CONDITIONS_REJECTED";
                }else{
                    result=Understanding.clarify("请补充这项任务需要的具体条件。");clarificationReason="UNRESOLVED_CONDITIONS";
                }
            }
            if(result.needsClarification() && clarificationReason.equals("NONE"))clarificationReason=result.issue().name();
        }
        var resolution=new Resolution(specification.type(),effective.type(),mergeReason,defaults,clarificationReason);
        if(result.needsClarification())return new Resolved(null,recognized,recognition,
                resolution.withRewrite("SKIPPED","CLARIFICATION_REQUIRED"),query,result.clarificationQuestion());
        String candidate=result.rewrittenQuery(),rewritten=query;
        if(candidate!=null && !candidate.equals(query)) {
            boolean accepted=false;
            if(PreparationService.safeRewrite(query,candidate) && !resourceLookup && !effective.type().equals("unclassified"))try{
                var rewrittenInput=new Input(candidate,contextInput.businessDate(),contextInput.scope(),contextInput.memory(),contextInput.requestedAt(),contextInput.intentCandidates());
                var proposed=meaning.resolve(candidate,contextInput.businessDate(),contextInput.requestedAt(),contextInput.memory(),durationMs);
                if(proposed.type().equals("unclassified"))proposed=meaning.reportCandidate(rewrittenInput,recognition).orElse(proposed);
                accepted=sameTask(effective,proposed);
            }catch(AgentException|IllegalArgumentException rejected){ /* Untrusted rewrite never aborts the original request. */ }
            if(accepted){rewritten=candidate;resolution=resolution.withRewrite("ACCEPTED","TASK_EQUIVALENT");}
            else{degraded.add("rewrite");resolution=resolution.withRewrite("REJECTED","SEMANTIC_CHANGE_OR_UNVERIFIABLE");}
        }
        return new Resolved(effective,recognized,recognition,resolution,rewritten,null);
    }
    private boolean validIntent(String type, Intent intent) {
        if(intent==Intent.UNKNOWN)return false;
        return switch (type) {
            case "danmaku.report", "audience.report", "comments.analysis", "danmaku.overview" -> intent == Intent.DANMAKU_REPORT;
            case "resource.lookup" -> intent != Intent.UNKNOWN;
            case "video.metric" -> intent == Intent.VIDEO_METRIC;
            default -> intent != Intent.VIDEO_METRIC && intent != Intent.DANMAKU_REPORT;
        };
    }
    static void authorizeTask(com.tianmu.agent.core.TaskTypes.Specification spec,com.tianmu.agent.core.AgentTypes.AccessScope owner){
        if(!(spec.conditions().get("video_id") instanceof Number video))return;
        if(!owner.readableVideoIds().contains(video.longValue()))throw new AgentException("FORBIDDEN","Video is outside the authenticated scope");
        if(spec.reading()!=null && !spec.reading().textSources().isEmpty() && !owner.videoIds().contains(video.longValue()))throw new AgentException("FORBIDDEN","Feedback access requires author permission for the selected video");
    }
    private boolean missingSatisfied(Understanding proposal,com.tianmu.agent.core.TaskTypes.Specification spec){
        return proposal.missingFields().stream().allMatch(field->switch(field){
            case "report_type"->spec.reading()!=null && spec.reading().reportRequired();
            case "sources"->spec.reading()!=null;
            case "time_range"->spec.conditions().containsKey("start") && spec.conditions().containsKey("end");
            case "output_style"->spec.reading()!=null && spec.reading().reportRequired();
            case "playback_range"->spec.conditions().containsKey("start_ms") && spec.conditions().containsKey("end_ms");
            default->spec.conditions().containsKey(field);
        });
    }
    private boolean sameTask(com.tianmu.agent.core.TaskTypes.Specification a,com.tianmu.agent.core.TaskTypes.Specification b){
        return a.type().equals(b.type()) && a.conditions().equals(b.conditions()) && Objects.equals(a.reading(),b.reading());
    }
    private Intent intentFor(String type){return switch(type){
        case "video.metric"->Intent.VIDEO_METRIC;
        case "audience.report","danmaku.report","comments.analysis","danmaku.overview"->Intent.DANMAKU_REPORT;
        default->Intent.OTHER;
    };}
    private IntentRecognition hostSelection(IntentRecognition original,String type,Intent intent){
        String primary=switch(type){case "video.metric"->"video-metrics";case "audience.report"->"audience-report";case "danmaku.report","danmaku.overview"->"danmaku-analysis";case "comments.analysis"->"comment-analysis";case "video.content"->"video-content";default->null;};
        if(primary==null || original.candidates().stream().noneMatch(c->c.id().equals(primary)))return new IntentRecognition(intent,null,List.of(),original.candidates());
        return new IntentRecognition(intent,primary,List.of(),original.candidates());
    }
    static List<String> defaultFields(com.tianmu.agent.core.TaskTypes.Specification spec,Input input){
        var fields=new ArrayList<String>();
        if(spec.conditions().containsKey("video_id") && !com.tianmu.agent.core.DanmakuTarget.matcher(input.query()).find() && input.memory().environment()!=null)fields.add("video_id");
        if(spec.reading()!=null && spec.reading().reportRequired())fields.add("report_template");
        if(spec.reading()!=null && !AnalysisSourceSelection.mentions(input.query()))fields.add("sources");
        if(spec.typed() instanceof com.tianmu.agent.core.TaskConditions.Report report && report.query().allTime())fields.add("time_range");
        return List.copyOf(fields);
    }
    /** Model candidates never grant scope or supply missing server-side task conditions. */
    private boolean validConditions(Map<String, Object> expected, Map<String, Object> proposed) {
        if (!expected.keySet().containsAll(proposed.keySet())) return false;
        return proposed.entrySet().stream().allMatch(proposal -> {
            var e=Map.entry(proposal.getKey(),expected.get(proposal.getKey()));
            Object actual = proposed.get(e.getKey());
            if (Set.of("start", "end").contains(e.getKey()) && e.getValue() instanceof String expectedTime && actual instanceof String candidateTime) {
                try { return LocalDateTime.parse(expectedTime).equals(LocalDateTime.parse(candidateTime)); }
                catch (DateTimeException ignored) { return false; }
            }
            if (e.getValue() instanceof Number number && actual instanceof Number candidate)
                return new java.math.BigDecimal(number.toString()).compareTo(new java.math.BigDecimal(candidate.toString())) == 0;
            return Objects.equals(e.getValue(), actual);
        });
    }
}
