package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.spi.CompletionEvaluator;
import com.tianmu.agent.runtime.store.RunRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;
import java.time.*;
import java.util.*;

/** Memory identifies a candidate only. The previous delivered receipt and its owned facts are authoritative. */
@Component
public final class MetricFollowUp {
    private final ObjectProvider<RunRepository> repositories;
    public MetricFollowUp(ObjectProvider<RunRepository> repositories) { this.repositories=repositories; }

    public record Binding(DecisionRecord decision, Specification task, String question) {}
    private static final String MISSING="上轮没有可核验的弹幕统计。请提供视频编号和日期，我可以重新查询。";
    private static Binding ask(TurnScope scope,String reason,String question) {
        return new Binding(new DecisionRecord(Strategy.ASK,reason,scope),null,question);
    }
    public Optional<Binding> resolve(RunState run,TurnScope scope) {
        var parsed=MetricReference.parse(run.message);
        if(parsed.isEmpty())return Optional.empty();
        var reference=parsed.get();
        long previous=TurnScope.sequence(run.turnSeq)-1;
        var id=run.memory().recent().stream()
                .filter(m->m.sequence()==previous && m.sequence()>=scope.historyFloor() && "assistant".equals(m.role()))
                .map(MemoryTypes.Message::runId).findFirst().orElse(null);
        var prior=source(run,id);
        if(prior==null) {
            var focus=run.memory().focus();
            boolean metricFocus=focus!=null && focus.task()!=null && focus.task().typed() instanceof TaskConditions.Metric;
            if(!reference.metricExplicit() && !metricFocus)return Optional.empty();
            return Optional.of(ask(scope,"NO_VERIFIED_METRIC",MISSING));
        }
        var data=prior.data();
        var bound=new TurnScope(TurnScope.Topic.CONTINUE,TurnScope.Resource.INHERITED,scope.historyFloor(),scope.memoryVersion(),id,false);
        boolean reuse=reference.date()==null;
        LocalDate date=data.date();
        if(!reuse) {
            try {
                date=switch(reference.date()){
                    case "昨天" -> run.businessDate.minusDays(1);
                    case "前天" -> run.businessDate.minusDays(2);
                    case "今天" -> run.businessDate;
                    default -> LocalDate.parse(reference.date());
                };
            } catch(DateTimeException invalid) { date=null; }
        }
        if(date==null || !date.isBefore(run.businessDate) || date.isBefore(run.businessDate.minusDays(30)))
            return Optional.of(ask(bound,"METRIC_DATE_UNAVAILABLE","请选择最近 30 天内已经结束的一个自然日。"));
        var spec=new Specification("video.metric",Map.of("video_id",data.videoId(),"date",date.toString(),"metric",data.metric()),
                Map.of("video_id","previous_result","date",reuse?"previous_result":"user_input","metric","previous_result",
                        "source_run",id.toString(),"source_evidence",prior.id()),AnalysisContract.legacy("video.metric"));
        var decision=new DecisionRecord(reuse?Strategy.REUSE:Strategy.BOUND_TASK,
                reuse?"VERIFIED_PREVIOUS_METRIC":"INHERITED_VIDEO_NEW_DATE",bound);
        return Optional.of(new Binding(decision,spec,null));
    }

    private Evidence source(RunState run, UUID id) {
        if(id==null || run.turnSeq<2)return null;
        run.checkpoint();
        run.verifyMemory();
        try {
            var prior=repositories.getObject().load(id,run.owner);
            if(!run.sessionId.equals(prior.sessionId) || prior.turnSeq!=run.turnSeq-1 || !run.owner.covers(prior.owner))return null;
            var snapshot=prior.snapshot();
            if(snapshot.status()!=Status.SUCCEEDED || snapshot.answer()==null || snapshot.answer().evidenceIds().size()!=1
                    || snapshot.task()==null || !(snapshot.task().specification().typed() instanceof TaskConditions.Metric expected)
                    || !run.owner.videoIds().contains(expected.videoId()) || !prior.owner.videoIds().contains(expected.videoId()))return null;
            if(run.pageContext()!=null && !run.pageContext().videoId().equals(Long.toString(expected.videoId())))return null;
            var evidenceId=snapshot.answer().evidenceIds().get(0);
            var e=prior.evidenceStore().get(evidenceId);
            if(e==null || !e.id().equals(evidenceId) || !e.runId().equals(id) || !e.owner().equals(prior.owner))return null;
            var data=e.data();
            return matches(expected,data) ? e : null;
        } catch(AgentException unavailable) {
            if(Set.of("RUN_NOT_FOUND","FORBIDDEN","EVIDENCE_NOT_FOUND","SESSION_NOT_FOUND").contains(unavailable.code()))return null;
            throw unavailable;
        }
    }

    /** Re-read after assembly and create a new receipt through the normal query and grant checks. */
    public void attach(RunState run) {
        var decision=run.preparedRequest().decision();
        if(decision==null || decision.strategy()!=Strategy.REUSE)return;
        var spec=run.task().specification();
        var prior=source(run,decision.scope().anchorRunId());
        if(prior!=null && prior.id().equals(spec.provenance().get("source_evidence")))
            new BusinessEvidencePolicy().registerEvidence(run,prior.data());
    }

    private static boolean matches(TaskConditions.Metric expected,MetricData data) {
        return data!=null && expected.videoId()==data.videoId() && expected.date().equals(data.date())
                && expected.metric().equals(data.metric()) && data.value()>=0 && data.complete() && "Asia/Shanghai".equals(data.timezone());
    }

    static Optional<CompletionEvaluator.Decision> completion(
            CompletionEvaluator.Input input) {
        var task=input.task();
        if(task==null || task.preparation()==null || task.preparation().decision()==null) return Optional.empty();
        var decision=task.preparation().decision();
        if(decision.strategy()==Strategy.BOUND_TASK && "INHERITED_VIDEO_NEW_DATE".equals(decision.reason())
                && input.policy()!=null && input.policy().boundMetric()!=null)
            return changedDate(input);
        if(decision.strategy()!=Strategy.REUSE)return Optional.empty();
        var evidence=input.evidence();
        if(evidence.size()!=1)return Optional.of(new CompletionEvaluator.Clarify(MISSING));
        var e=evidence.values().iterator().next();
        var d=e.data();
        if(!(task.specification().typed() instanceof TaskConditions.Metric expected) || !matches(expected,d))
            return Optional.of(new CompletionEvaluator.Reject("INVALID_EVIDENCE"));
        String text="上轮查询的是视频 "+d.videoId()+"，"+d.date()+" 的弹幕共 "+d.value()+" 条。"+(d.demo()?"（演示模拟数据）":"");
        return Optional.of(new CompletionEvaluator.Deliver(
                new Answer(text,List.of(e.id())),StopReason.ANSWER));
    }

    /** One fresh receipt answers the newly bound date. Equal counts say nothing about date identity. */
    private static Optional<CompletionEvaluator.Decision> changedDate(CompletionEvaluator.Input input) {
        var task=input.task();
        if (input.exchanges().isEmpty() || input.answerProposal()!=null || input.clarificationProposal()!=null
                || !"video.metric".equals(task.specification().type())
                || !(task.specification().typed() instanceof TaskConditions.Metric expected)
                || task.specification().analysis()!=null && task.specification().analysis().reportRequired())
            return Optional.empty();
        var exchange=input.exchanges().get(input.exchanges().size()-1);
        var result=exchange.result();
        if (!"query_video_metrics".equals(exchange.call().name()) || !exchange.call().name().equals(result.tool())
                || result.data().containsKey("error_code") || result.evidenceId()==null || result.pending()!=null
                || result.terminalClarification()!=null || !result.additionalEvidenceIds().isEmpty())
            return Optional.empty();
        var receipt=input.evidence().get(result.evidenceId());
        boolean valid=input.evidence().size()==1 && receipt!=null && receipt.id().equals(result.evidenceId())
                && receipt.runId().equals(task.runId()) && receipt.owner().equals(task.scope())
                && matches(expected,receipt.data());
        if (input.policy().boundMetric()!=AdaptivePolicy.Dynamic.ENFORCE) return Optional.empty();
        if (!valid) return Optional.of(new CompletionEvaluator.Reject("INVALID_EVIDENCE"));
        var d=receipt.data();
        var text="视频 "+d.videoId()+" 在 "+d.date()+" 的弹幕数为 "+d.value()+" 条。"+(d.demo()?"（演示模拟数据）":"");
        return Optional.of(new CompletionEvaluator.Deliver(new Answer(text,List.of(receipt.id())),StopReason.TOOL_DELIVERY));
    }
}
