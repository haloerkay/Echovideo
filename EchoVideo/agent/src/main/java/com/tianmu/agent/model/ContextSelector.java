package com.tianmu.agent.model;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.MemoryTypes.*;
import com.tianmu.agent.core.ResponsePlan.Need;
import com.tianmu.agent.core.PreparationTypes.PreparedRequest;
import java.util.*;
import java.util.regex.Pattern;

/** Operates only on an authorized view. A reference is never a new instruction or a business fact. */
public final class ContextSelector {
    private ContextSelector(){}
    public record Selection(List<Message> history, String topic, String example, String reason, boolean pinned, String shortAnswer) {
        Selection(List<Message> history,String topic,String example,String reason,boolean pinned) {
            this(history,topic,example,reason,pinned,null);
        }
        public Selection { history=List.copyOf(history); }
        public boolean focused(){return topic!=null;}
    }
    private static final Pattern EXAMPLE=Pattern.compile("(?m)^(?:[-*] )?(?:\\*\\*)?(?:例如|比如|举例|例子|举个例子|举个例子来说|举个例子吧)[：:，, ]?.*");
    private static String previousExample(String raw) {
        if(raw.contains("\u0060") || raw.contains("|"))return null;
        var m=EXAMPLE.matcher(raw);
        if(!m.find())return null;
        String paragraph=m.group().strip();
        if(m.find() || paragraph.length()>360 || paragraph.length()<10
                || !paragraph.matches(".*[。！？!?][”’」』]?$"))return null;
        // Do not cut through a list or a paragraph which wraps onto another line.
        int at=raw.indexOf(paragraph);
        String tail=raw.substring(at+paragraph.length()).replace("\r\n","\n");
        if(!tail.isBlank() && !tail.startsWith("\n\n"))return null;
        if(!raw.replace(paragraph,"").matches("(?s)^(?!.*(?:例如|比如|举例|例子|示例|案例)).*$"))return null;
        return paragraph;
    }
    /** Exact local recall may omit older turns only when the last pair provides a complete,
     * unambiguous literal. Corrections, competing references and explicit history stay pinned. */
    public static boolean selfContainedTitle(String query,TurnScope scope,View memory){
        if(scope.topic()!=TurnScope.Topic.CONTINUE || scope.explicitHistory() || scope.anchorRunId()==null
                || scope.resource()==TurnScope.Resource.CONFLICT || memory.environment()!=null
                || scope.memoryVersion()!=memory.version() || memory.recent().size()<=2
                || !query.strip().matches("(?:刚才|刚刚|上轮|上一轮)(?:的|我给出的)?(?:虚构|电影)?片名(?:是什么|叫什么)?[？?，,。]?(?:只(?:写|回复|输出)片名)?[。？?]?"))
            return false;
        var all=memory.recent();
        var user=all.get(all.size()-2);
        var reply=all.get(all.size()-1);
        if(!"user".equals(user.role()) || !"assistant".equals(reply.role()) || reply.sequence()!=user.sequence()+1
                || !scope.anchorRunId().equals(user.runId()) || !user.runId().equals(reply.runId())
                || user.sequence()<Math.max(scope.historyFloor(),memory.historyFloor())
                || all.subList(0,all.size()-2).stream().anyMatch(m->m.text().matches("(?s).*(?:更正|片名|《|改名).*")))return false;
        var literal=Pattern.compile("[^《》]{0,50}(?:起名|取名|片名是|片名为)(《[^《》\\n]{1,80}》)[。！!，,]?(?:请?只(?:写|回复|输出)片名[。！!]?)?").matcher(user.text());
        return literal.matches() && !user.text().matches(".*(?:不要|更正|改名|曾经|并非|取消|不叫|不是).*")
                && literal.group(1).equals(reply.text().strip());
    }

    public static Selection select(PreparedRequest request,View memory,boolean optimize){
        var base=select(request,memory);
        var plan=ResponsePlan.of(request);
        if(!optimize || plan==null || plan.need()!=Need.EXACT || plan.sourceMessages().size()!=2
                || !selfContainedTitle(request.originalQuery(),request.decision().scope(),memory))return base;
        var all=memory.recent();
        var pair=all.subList(all.size()-2,all.size());
        return pair.stream().map(Message::id).toList().equals(plan.sourceMessages())
                ?new Selection(pair,null,null,"LITERAL_PAIR",true):base;
    }
    public static Selection select(PreparedRequest request,View memory) {
        var plan=ResponsePlan.of(request);
        var all=memory.recent();
        if(plan==null)return new Selection(all,null,null,"LEGACY",false);
        var need=plan.need();
        long floor=Math.max(memory.historyFloor(),plan.historyFloor());
        var visible=all.stream().filter(m->m.sequence()>=floor).toList();
        var scope=request.decision().scope();
        if(need==Need.NONE)return new Selection(List.of(),null,null,"INDEPENDENT",false);
        if(need==Need.EVIDENCE && request.decision().strategy()==PreparationTypes.Strategy.BOUND_TASK
                && request.originalQuery().strip().matches("(?:那|那么)?(?:前天|昨天|今天|\\d{4}-\\d{2}-\\d{2})呢[？?。]?"))
            return new Selection(List.of(),null,null,"REBOUND_DATE",false);
        if(need==Need.TOPIC || need==Need.NEW_EXAMPLE) {
            var pair=visible.stream().filter(m->Objects.equals(m.runId(),scope.anchorRunId())).toList();
            if(pair.size()==2 && pair.stream().map(Message::id).toList().equals(plan.sourceMessages())
                    && "user".equals(pair.get(0).role()) && "assistant".equals(pair.get(1).role())
                    && pair.get(1).sequence()==pair.get(0).sequence()+1 && pair.get(1)==visible.get(visible.size()-1)
                    && memory.environment()==null && !scope.explicitHistory() && scope.topic()==TurnScope.Topic.CONTINUE
                    && scope.resource()!=TurnScope.Resource.CONFLICT && (memory.focus()==null || memory.focus().referenceVideoId()==null)){
                var topic=com.tianmu.agent.preparation.ResponsePlanner.subject(pair.get(0).text());
                if(topic!=null){
                    String example=need==Need.NEW_EXAMPLE?previousExample(pair.get(1).text()):null;
                    if(need==Need.TOPIC){
                        String answer=pair.get(1).text();
                        if(answer.codePointCount(0,answer.length())<=160)
                            return new Selection(List.of(),topic,null,"TOPIC_AND_ANSWER",false,answer);
                        return new Selection(List.of(),topic,null,"TOPIC_ONLY",false);
                    }
                    if(example!=null)return new Selection(List.of(),topic,example,"TOPIC_AND_EXAMPLE",false);
                }
            }
        }
        boolean pin=need==Need.EXACT || need==Need.PRIOR_ANSWER || need==Need.EXPLICIT_HISTORY
                || need==Need.NEW_EXAMPLE || need==Need.TOPIC;
        if(pin && !visible.stream().map(Message::id).toList().containsAll(plan.sourceMessages()))
            return new Selection(visible,null,null,"MISSING_SOURCE",true);
        return new Selection(visible,null,null,pin?"KEEP_SOURCE":"KEEP_WINDOW",pin);
    }
}
