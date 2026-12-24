package com.tianmu.agent.model;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.ModelContext;
import com.tianmu.agent.core.ResponsePlan.Need;
import java.util.*;

/** A per-step observation of the authorized view. Never grants access or supplies an answer. */
public record ContextAssessment(Action action, Coverage coverage, String reason, Paging older, Set<Need> requirements) {
    public enum Action { ANSWER_READY, ALLOW_LOOKUP, MUST_LOOKUP, CLARIFY, REVALIDATE, KEEP_POLICY }
    public enum Coverage { FULL, PARTIAL, MISSING, CONFLICT, REVOKED, UNKNOWN }
    public enum Paging { YES, NO, UNKNOWN }

    public ContextAssessment { requirements=Set.copyOf(requirements); }

    private record Input(Paging older,Set<Need> needs){
        ContextAssessment result(Action action,Coverage coverage,String reason){
            return new ContextAssessment(action,coverage,reason,older,needs);
        }
    }

    public static ContextAssessment evaluate(ModelContext c) {
        var req=c.preparation();
        var plan=ResponsePlan.of(req);
        var mem=c.memory();
        if(plan==null || mem==null)
            return new ContextAssessment(Action.KEEP_POLICY,Coverage.UNKNOWN,"NO_PLAN",Paging.UNKNOWN,Set.of());
        var scope=req.decision().scope();
        var needs=EnumSet.of(plan.need());
        if(scope.explicitHistory())needs.add(Need.EXPLICIT_HISTORY);
        if(plan.need()==Need.NEW_EXAMPLE)needs.add(Need.TOPIC);
        var input=new Input(mem.truncated()?Paging.YES:mem.historyFloor()>0?Paging.UNKNOWN:Paging.NO,needs);
        if(scope.resource()==TurnScope.Resource.CONFLICT)
            return input.result(Action.CLARIFY,Coverage.CONFLICT,"RESOURCE_CONFLICT");
        if(plan.need()==Need.EVIDENCE)
            return input.result(Action.KEEP_POLICY,Coverage.UNKNOWN,"EVIDENCE_POLICY");
        if(c.finalizing() || !c.observations().isEmpty() || !c.exchanges().isEmpty() || !c.activeSkills().isEmpty()
                || c.instructions().toolChoice()!=ModelInstructions.ToolChoice.AUTO || c.reportState()!=null)
            return input.result(Action.KEEP_POLICY,Coverage.UNKNOWN,"ACTIVE_PROTOCOL");
        // Joint recognition may leave the provisional specification unclassified.
        // Only assembly establishes the final task, never infer it from a model label.
        String task=c.task()!=null?c.task().specification().type():
                req.specification()==null?"unclassified":req.specification().type();
        if(scope.explicitHistory() || "resource.lookup".equals(task))
            return input.result(Action.MUST_LOOKUP,Coverage.UNKNOWN,"EXPLICIT_LOOKUP");
        if(scope.topic()==TurnScope.Topic.RESET || scope.topic()==TurnScope.Topic.UNCERTAIN || c.memory().environment()!=null
                || scope.resource()!=TurnScope.Resource.NONE && scope.resource()!=TurnScope.Resource.INHERITED
                || mem.focus()!=null && mem.focus().referenceVideoId()!=null)
            return input.result(Action.KEEP_POLICY,Coverage.UNKNOWN,"SCOPE_BOUNDARY");
        if(plan.need()==Need.NONE || plan.need()==Need.UNCERTAIN)
            return input.result(Action.KEEP_POLICY,Coverage.UNKNOWN,"NO_VALIDATED_REFERENCE");
        if(plan.sourceMessages().isEmpty() || scope.anchorRunId()==null)
            return input.result(Action.ALLOW_LOOKUP,Coverage.MISSING,"NO_ANCHOR");
        if(scope.memoryVersion()!=mem.version() || mem.historyFloor()>plan.historyFloor())
            return input.result(Action.REVALIDATE,Coverage.REVOKED,"STALE_VERSION");
        var pair=mem.recent().stream().filter(m->m.sequence()>=Math.max(mem.historyFloor(),plan.historyFloor())
                && scope.anchorRunId().equals(m.runId())).toList();
        if(!pair.stream().map(MemoryTypes.Message::id).toList().equals(plan.sourceMessages()))
            return input.result(Action.REVALIDATE,Coverage.REVOKED,"SOURCE_CHANGED");
        if(pair.size()!=2 || pair.get(1)!=mem.recent().get(mem.recent().size()-1)
                || pair.get(1).sequence()!=pair.get(0).sequence()+1 || !"user".equals(pair.get(0).role())
                || !"assistant".equals(pair.get(1).role()) || pair.get(0).id().equals(pair.get(1).id())
                || pair.stream().anyMatch(m->m.text().isBlank() || m.text().contains("已截断")))
            return input.result(Action.ALLOW_LOOKUP,Coverage.PARTIAL,"INCOMPLETE_PAIR");
        if(plan.need()==Need.EXACT)
            return input.result(Action.KEEP_POLICY,Coverage.UNKNOWN,"VERBATIM_OR_CORRECTION");
        if(plan.need()==Need.NEW_EXAMPLE)
            return input.result(Action.KEEP_POLICY,Coverage.PARTIAL,"CHECK_PREVIOUS_EXAMPLE");
        if(req.decision().strategy()!=PreparationTypes.Strategy.RECOGNIZE || plan.mode()!=ResponsePlan.Mode.BRIEF
                || !"conversation".equals(task)
                || req.specification()==null || !Set.of("conversation","unclassified").contains(req.specification().type())
                || !req.degradedStages().isEmpty() || scope.historyFloor()!=plan.historyFloor()
                || mem.focus()!=null && !scope.anchorRunId().equals(mem.focus().sourceRunId())
                    && (c.task()==null || !c.task().runId().equals(mem.focus().sourceRunId())))
            return input.result(Action.KEEP_POLICY,Coverage.UNKNOWN,"TASK_BOUNDARY");
        if(plan.need()==Need.TOPIC && "TOPIC_AND_ANSWER".equals(ContextSelector.select(req,mem).reason()))
            return input.result(Action.ANSWER_READY,Coverage.FULL,"SMALL_SOURCE_PRESENT");
        if(plan.need()==Need.PRIOR_ANSWER && req.originalQuery().strip().matches(
                "(?:请)?(?:把|将)?(?:刚才那段|上一段|上段|刚才的回答)(?:改写|缩写|润色)(?:得更通俗|一下)?(?:[，,]只写[一二两]句)?[。？?]?"))
            return input.result(Action.ANSWER_READY,Coverage.FULL,"ORIGINAL_PRESENT");
        return input.result(Action.KEEP_POLICY,Coverage.PARTIAL,"ORIGINAL_REQUIRED");
    }
}
