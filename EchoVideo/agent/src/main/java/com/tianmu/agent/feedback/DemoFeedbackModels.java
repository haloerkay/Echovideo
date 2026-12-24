package com.tianmu.agent.feedback;

import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.runtime.control.CallControl;
import java.util.*;

/** Explicit deterministic demo; never described as semantic model evaluation. */
public final class DemoFeedbackModels implements FeedbackModels {
    public String modelName(){return "demo-scripted-feedback";}
    public String policyHash(){return FeedbackObjects.sha("demo-feedback-v1".getBytes(java.nio.charset.StandardCharsets.UTF_8));}
    @Override public List<Proposal> confirmReranked(Input input,CallControl control){
        control.checkpoint();
        var ids=input.groups().stream().limit(3).map(Group::id).toList();
        if(ids.isEmpty() || ids.size()==1 && !FeedbackRerankConfirmation.confirmationGroup(input.groups().get(0)).startsWith("D"))
            return List.of();
        var selection=new Selection(ids,List.of(),"COHERENT",true,"演示证据");
        return List.of(new Proposal("T1","演示反馈","这是确定性演示分类，不代表真实模型的内容判断。","",ids,selection));
    }
    @Override public List<Proposal> writeReport(Input input,CallControl control){
        control.checkpoint();
        return input.children().stream().map(topic->new Proposal(topic.id(),topic.title(),topic.observation(),topic.recommendation(),
                List.of(topic.id()),topic.selection())).toList();
    }
    public List<Proposal> analyze(Input input,CallControl control){
        control.checkpoint();var ids=input.kind()==WorkKind.CLASSIFY?input.groups().stream().map(Group::id).toList():input.children().stream().map(Topic::id).toList();
        return ids.isEmpty()?List.of():List.of(new Proposal("T1","演示反馈","这是确定性演示分类，不代表真实模型的内容判断。","",ids));
    }
}
