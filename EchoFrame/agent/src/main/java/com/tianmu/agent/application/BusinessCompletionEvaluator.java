package com.tianmu.agent.application;

import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.StopReason;
import com.tianmu.agent.runtime.spi.CompletionEvaluator;
import org.springframework.stereotype.Component;
import java.util.*;
import com.tianmu.agent.feedback.FeedbackChatSummary;

/** Feedback report receipts are business facts, never names interpreted by the generic loop. */
@Component
public final class BusinessCompletionEvaluator implements CompletionEvaluator {
    private final Map<String,CompletionOwner> owners;
    private final List<CompletionRequirement> requirements;
    public BusinessCompletionEvaluator(){this(List.of(new ReportOwner(),new DraftOwner(),new TranscriptCompletionOwner(),new GeneralOwner()));}
    public BusinessCompletionEvaluator(List<CompletionOwner> registered){
        this(registered,List.of(new EvidenceCompletionRequirement()));
    }
    @org.springframework.beans.factory.annotation.Autowired
    public BusinessCompletionEvaluator(List<CompletionOwner> registered,List<CompletionRequirement> requirements){
        var all=new HashMap<String,CompletionOwner>();
        for(var owner:registered)for(String type:owner.taskTypes())if(all.putIfAbsent(type,owner)!=null)throw new IllegalArgumentException("Multiple completion owners: "+type);
        if(!all.containsKey("*"))throw new IllegalArgumentException("Missing completion fallback");owners=Map.copyOf(all);
        var names=new HashSet<String>();for(var requirement:requirements)if(requirement.name()==null || !names.add(requirement.name()))throw new IllegalArgumentException("Duplicate completion requirement");
        this.requirements=List.copyOf(requirements);
    }
    public Decision evaluate(Input input) {
        var pending=input.exchanges().stream().map(e->e.result().pending()).filter(Objects::nonNull).distinct().toList();
        if(pending.size()>1)return new Reject("INVALID_TOOL_RESULT");
        if(!pending.isEmpty())return input.answerProposal()!=null || input.clarificationProposal()!=null ? new Reject("INVALID_TOOL_RESULT") : new Await(pending.get(0));
        var emptyMaterial = FeedbackMaterialEvidence.empty(input.task(), input.exchanges(), input.registeredArtifacts(), input.evidence());
        if (emptyMaterial.isPresent() && !FeedbackMaterialEvidence.requiresVideo(input.task())) return verify(input, new Deliver(
                new Answer(FeedbackMaterialEvidence.message(emptyMaterial.get()), List.of(emptyMaterial.get().id())), StopReason.TOOL_DELIVERY));
        if(input.task()!=null && input.task().specification().reading()!=null
                && input.task().specification().reading().includes(com.tianmu.agent.core.AnalysisContract.Source.VIDEO)){
            var observations=input.exchanges().stream().map(ToolExchange::result).toList();
            if(observations.stream().anyMatch(result->"analyze_video_content".equals(result.tool())
                    && "VIDEO_UNAVAILABLE".equals(result.data().get("status"))))
                return new Clarify(FeedbackRequestRecovery.missingVideo(input.task().specification(),observations));
        }
        if(input.clarificationProposal()!=null || input.answerProposal()!=null){
            var semantic=ResourceSelection.semanticQuestion(input.task()==null?null:input.task().specification(),
                    input.exchanges().stream().map(ToolExchange::result).toList(),
                    input.clarificationProposal()!=null?input.clarificationProposal():input.answerProposal().text());
            if(semantic.isPresent())return new Clarify(semantic.get());
        }
        if(input.clarificationProposal()!=null)return new Clarify(input.clarificationProposal());
        if (emptyMaterial.isPresent()) {
            var material=emptyMaterial.get();
            var proposed=input.answerProposal();
            if (proposed==null) return new Continue("VIDEO_ANSWER_REQUIRED");
            var ids=new ArrayList<>(proposed.evidenceIds());
            if (!ids.contains(material.id())) ids.add(material.id());
            return verify(input,new Deliver(new Answer(FeedbackMaterialEvidence.message(material)+"\n\n"+proposed.text(),ids),StopReason.TOOL_DELIVERY));
        }
        var exhausted=ResourceSelection.exhausted(input.task(),input.exchanges());
        if(exhausted.isPresent())return new Clarify(exhausted.get());
        var selection=ResourceSelection.question(input.task()==null?null:input.task().specification(),input.exchanges().stream().map(ToolExchange::result).toList());
        if(selection.isPresent() && input.answerProposal()!=null)return new Clarify(selection.get());
        String type=input.task()==null?"*":input.task().specification().type();
        return verify(input, MetricFollowUp.completion(input).orElseGet(()->owners.getOrDefault(type,owners.get("*")).evaluate(input)));
    }

    private Decision verify(Input input, Decision decision) {
        if(decision instanceof Deliver deliver)try{for(var requirement:requirements)requirement.verify(input,deliver);}
        catch(com.tianmu.agent.core.AgentException missing){return input.answerProposal()==null?new Continue(missing.code()):new Reject(missing.code());}
        return decision;
    }

    @Component
    public static final class GeneralOwner implements CompletionOwner {
        public Set<String> taskTypes(){return Set.of("*");}
        public Decision evaluate(Input input){return input.answerProposal()==null ? new Continue("NO_TERMINAL_PROPOSAL") : new Deliver(input.answerProposal(),input.proposalReason());}
    }
    @Component
    public static final class DraftOwner implements CompletionOwner {
        public Set<String> taskTypes(){return Set.of("creator.draft");}
        public Decision evaluate(Input input){
            if(input.answerProposal()==null)return new Continue("DRAFT_NOT_READY");
            return input.proposalReason()==StopReason.TOOL_DELIVERY ? new Deliver(input.answerProposal(),input.proposalReason()) : new Reject("DRAFT_REQUIRED");
        }
    }
    @Component
    public static final class ReportOwner implements CompletionOwner {
        public Set<String> taskTypes(){return Set.of("audience.report","danmaku.report","comments.analysis");}
        public Decision evaluate(Input input){
            boolean report=input.task()==null || input.task().specification().reading()!=null && input.task().specification().reading().reportRequired();
            if(report){
                var empty=input.exchanges().stream().map(ToolExchange::result)
                        .filter(FeedbackChatSummary::isEmptyReceipt)
                        .filter(last->!input.registeredArtifacts().contains(last.evidenceId()))
                        .filter(last->input.evidence().containsKey(last.evidenceId()) && input.evidence().get(last.evidenceId()).feedback()!=null)
                        .findFirst();
                if(empty.isPresent()){
                    var last=empty.get();
                    return new Deliver(FeedbackChatSummary.answer(last.tool(),last.data(),last.evidenceId()),StopReason.TOOL_DELIVERY);
                }
                var claimed = FeedbackReportAuthority.latestClaim(input.exchanges());
                if (claimed.isPresent()) {
                    var latest = claimed.get();
                    var receipt = FeedbackReportAuthority.claimedReceipt(latest);
                    if (receipt == null || !input.verifiedArtifacts().contains(receipt)) return new Reject("REPORT_REQUIRED");
                    var answer=FeedbackChatSummary.answer(latest.tool(),latest.data(),receipt.evidenceId());
                    return new Deliver(answer,StopReason.TOOL_DELIVERY);
                }
                if(input.answerProposal()!=null)return new Reject("REPORT_REQUIRED");
            }
            return new GeneralOwner().evaluate(input);
        }
    }
}
