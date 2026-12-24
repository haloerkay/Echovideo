package com.tianmu.agent.harness.trace;

import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import java.util.*;

/** Structured outcomes only. Raw messages, arguments, results and reasoning are never exported here. */
public final class TraceSemantics {
    private TraceSemantics() {}
    public static Map<String, Object> identity(com.tianmu.agent.runtime.RunState run) {
        return Map.of("policy.source",run.executionPolicy()==null?"LEGACY_CURRENT_POLICY":"SNAPSHOT_V"+run.executionPolicy().schemaVersion(),"policy.hash",run.executionPolicy()==null?"legacy-v0":run.executionPolicy().contentHash(),"run.id", run.id.toString(), "session.id", run.sessionId.toString(),
                "run.turn_seq", run.turnSeq, "tenant.id", run.owner.tenantId(), "actor.id", run.owner.userId(),
                "task.id",UUID.nameUUIDFromBytes(("agent-task/v1:"+run.id).getBytes(java.nio.charset.StandardCharsets.UTF_8)).toString(),
                "turn.id",UUID.nameUUIDFromBytes(("agent-turn/v1:"+run.sessionId+":"+run.turnSeq).getBytes(java.nio.charset.StandardCharsets.UTF_8)).toString(),"task.scope","REQUEST");
    }
    public static Map<String, Object> result(SpanType type, Object value) {
        if ((type == SpanType.CLARIFICATION_CHECK || type == SpanType.TASK_READINESS) && value instanceof Optional<?> optional)
            return Map.of("clarification.required", optional.filter(Clarification.class::isInstance).map(Clarification.class::cast).map(Clarification::required).orElse(false));
        if (value instanceof Optional<?> && type != SpanType.FAQ_LOOKUP) return Map.of();
        return result(value);
    }
    public static Map<String, Object> result(Object value) {
        Map<String, Object> attrs = new HashMap<>();
        if (value instanceof Decision decision && decision.kind() != null) {
            attrs.put("model.decision", switch (decision.kind()) {
                case TOOL -> "CALL_TOOL"; case ANSWER -> "FINAL_ANSWER"; case CLARIFY -> "CLARIFY";
            });
            if (decision.call() != null) attrs.put("model.selected_tool", decision.call().name());
            var selectedTools = new ArrayList<String>();
            if (decision.call() != null) selectedTools.add(decision.call().name());
            decision.additionalCalls().forEach(call -> selectedTools.add(call.name()));
            if (!selectedTools.isEmpty()) attrs.put("model.selected_tools", List.copyOf(selectedTools));
            if (decision.answer() != null && decision.answer().text() != null)
                attrs.put("output.char_count", decision.answer().text().length());
        } else if (value instanceof Result prepared) {
            attrs.put("request.route", prepared.route().name());
            attrs.put("route.reason", switch (prepared.route()) {
                case FAQ -> "FAQ_HIT"; case CLARIFY -> "CLARIFICATION_REQUIRED"; case HARNESS -> "READY"; case DIRECT -> "HOST_ACKNOWLEDGEMENT";
            });
            attrs.put("preparation.emotion", prepared.request().emotion().name());
            attrs.put("preparation.intent", prepared.request().intent().name());
            if(prepared.request().recognition()!=null)attrs.putAll(intentSelection(prepared.request().recognition()));
            attrs.put("preparation.intent",prepared.request().intent().name());
            var resolution=prepared.request().resolution();
            if(resolution!=null){
                attrs.put("preparation.rule_task",resolution.ruleTask());attrs.put("preparation.effective_task",resolution.effectiveTask());
                attrs.put("preparation.merge_reason",resolution.reason());attrs.put("preparation.defaults",resolution.defaults());
                attrs.put("clarification.reason",resolution.clarificationReason());
                attrs.put("query.rewrite_state",resolution.rewriteState());attrs.put("query.rewrite_reason",resolution.rewriteReason());
            }
            attrs.put("preparation.skipped_stages", prepared.request().skippedStages().stream().sorted().toList());
            attrs.put("preparation.degraded_stages", prepared.request().degradedStages().stream().sorted().toList());
            attrs.put("preparation.degraded_count", prepared.request().degradedStages().size());
            if (prepared.faq() != null) attrs.putAll(faq(prepared.faq()));
        } else if (value instanceof Emotion emotion) {
            attrs.put("preparation.emotion", emotion.name());
        } else if (value instanceof IntentRecognition recognition) {
            attrs.putAll(intentSelection(recognition));
        } else if (value instanceof Intent intent) {
            attrs.put("preparation.intent", intent.name());
        } else if (value instanceof Understanding understood) {
            attrs.put("model.decision", understood.needsClarification() ? "CLARIFY" : "PROCEED");
            attrs.put("clarification.required", understood.needsClarification());
            attrs.put("clarification.reason",understood.issue().name());
            attrs.put("query.rewritten", understood.rewrittenQuery() != null);
        } else if (value instanceof Optional<?> optional) {
            attrs.put("faq.hit", optional.filter(FaqAnswer.class::isInstance).isPresent());
            optional.filter(FaqAnswer.class::isInstance).map(FaqAnswer.class::cast).ifPresent(f -> attrs.putAll(faq(f)));
        } else if (value instanceof ToolResult tool) {
            attrs.put("tool.success", !tool.data().containsKey("error_code"));
            if(tool.data().get("error_code") instanceof String code){attrs.put("error.code",code);attrs.put("node.status","FAILED");}
            attrs.put("tool.has_evidence", tool.evidenceId() != null);
            attrs.put("tool.terminal_delivery", tool.terminalAnswer() != null);
            attrs.put("clarification.required", tool.terminalClarification() != null);
        } else if (value instanceof ModelContext model) {
            attrs.put("agent.available_tools", model.availableTools().stream().map(ToolDefinition::name).limit(32).toList());
            attrs.put("agent.available_tool_count", model.availableTools().size());
            attrs.put("context.observation_count", model.observations().size());
        }
        return attrs;
    }
    private static Map<String,Object> intentSelection(IntentRecognition selection) {
        Map<String,Object> attrs=new HashMap<>();attrs.put("preparation.intent",selection.intent().name());
        attrs.put("preparation.intent_candidates",selection.candidates().stream().map(IntentCandidate::id).toList());
        attrs.put("preparation.intent_selection",selection.primary()==null?"LEGACY":"CANDIDATE");
        if(selection.primary()!=null)attrs.put("preparation.intent_primary",selection.primary());
        attrs.put("preparation.intent_related",selection.related());return attrs;
    }
    public static Map<String, Object> faq(FaqAnswer faq) {
        return Map.of("faq.hit", true, "faq.id", faq.id(), "faq.version", faq.version());
    }
    public static String finishType(Snapshot snapshot) {
        return switch (snapshot.status()) {
            case SUCCEEDED -> snapshot.stopReason().name();
            case NEEDS_INPUT -> "CLARIFICATION";
            case CANCELLED -> snapshot.stopReason().name();
            case FAILED -> snapshot.stopReason().name();
            default -> "INCOMPLETE";
        };
    }
}
