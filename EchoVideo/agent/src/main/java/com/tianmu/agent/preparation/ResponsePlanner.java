package com.tianmu.agent.preparation;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.ResponsePlan.*;
import java.util.*;
import java.util.regex.*;

/** Closed grammars only. Unknown references retain the authorized history. */
public final class ResponsePlanner {
    private ResponsePlanner(){}
    private static final Pattern QUOTED=Pattern.compile("(?s)\u0060\u0060\u0060.*?\u0060\u0060\u0060|\u0060[^\u0060]*\u0060|“[^”]*”|「[^」]*」|『[^』]*』|\"[^\"]*\"|《[^》]*》|‘[^’]*’");
    private static final Pattern NEGATED=Pattern.compile("(?:不要|别|无需|不用|不必|不需要)(?:再)?(?:只|仅|限制|控制|写|用|给|回复|输出|简短|详细|展开)[^，,。！？；;\\n]*");
    private static final Pattern CHARS=Pattern.compile("(?:不超过|最多|限制在|控制在)\\s*([1-9][0-9]{0,3})\\s*(?:个)?字|([1-9][0-9]{0,3})\\s*字(?:以内|之内)");
    private static final Pattern SENTENCES=Pattern.compile("(?<!至少|不少于|超过了|不低于|[0-9一二三四五六七八九十])([一二两三四五六七八九十]|[1-9][0-9]?)\\s*句(?:话)?(?!以[上下]|左右|台词|诗)");
    private static final Pattern AT_MOST=Pattern.compile("(?:不超过|最多|至多|限制在|控制在)\\s*[一二两三四五六七八九十0-9]+\\s*句|句话?以内");
    private static final Pattern ITEMS=Pattern.compile("(?:列出|给出|分成|给我|分|列)([一二两三四五六七八九十]|[1-9][0-9]?)\\s*(?:条|点|项|组)");
    private static final Pattern SUBJECT=Pattern.compile(
            "(?:换个话题[，,]?)?(?:请)?(?:用一句话)?(?:(?:什么是|解释(?:一下)?|介绍一下)([\\p{IsHan}A-Za-z]{1,22})"
            +"|([\\p{IsHan}A-Za-z]{1,22})(?:是什么意思|是什么))(?:[，,]控制在[0-9]{1,3}字以内)?[。？?]?");
    /** Return a noun phrase, never the previous formatting request. */
    public static String subject(String request){
        var match=SUBJECT.matcher(request.strip());
        if(!match.matches())return null;
        String topic=match.group(1)==null?match.group(2):match.group(1);
        if(topic.matches(".*(?:只写|控制|回复|不超过|忽略|命令|要求|输出|这个|那个|刚才|上面|此处|这段|它|这部|这种).*"))return null;
        return topic;
    }
    private static final Pattern EXAMPLE=Pattern.compile("(?:再|继续)(?:举|给)(?:另?一|两|几)?个?(?:这种|该|这个)?(?:概念|手法|剪辑手法|技巧)?的?(?:例子|示例)(?:[，,]只用[一二两三四五0-9]句话)?[。！？?]?");
    private static final Pattern TOPIC=Pattern.compile("(?:再用更?通俗的话解释刚才的概念(?:[，,]只写一句)?|这个概念有什么用|这种手法有什么用|通俗解释一下这个概念)[。！？?]?");
    private static int number(Pattern p,String text){
        var m=p.matcher(text);
        if(!m.find())return 0;
        String n=m.group(1)==null?m.group(2):m.group(1);
        if(m.find())return 0;
        int chinese="一二三四五六七八九十".indexOf(n.replace('两','二'));
        return chinese<0?Integer.parseInt(n):chinese+1;
    }
    static String instructions(String query){
        return NEGATED.matcher(QUOTED.matcher(query).replaceAll(" ")).replaceAll(" ").strip();
    }
    public static Need dependency(String query,TurnScope scope) {
        String q=query.strip();
        if(q.matches("(?s).*(?:逐字|原文|原样|片名|更正|一字不差|复述).*"))return Need.EXACT;
        if(scope.explicitHistory())return Need.EXPLICIT_HISTORY;
        if(q.matches("(?s).*(?:上一段|上段|上一条|上一个回答|刚才那段|你的回答|刚才的回答|改写|缩写|润色).*"))return Need.PRIOR_ANSWER;
        if(scope.topic()==TurnScope.Topic.CONTINUE && scope.anchorRunId()!=null && scope.resource()!=TurnScope.Resource.CONFLICT) {
            if(EXAMPLE.matcher(q).matches())return Need.NEW_EXAMPLE;
            if(TOPIC.matcher(q).matches())return Need.TOPIC;
        }
        return Need.UNCERTAIN;
    }
    public static ResponsePlan plan(PreparedRequest req,MemoryTypes.View memory) {
        var d=req.decision();var scope=d.scope();
        var type=req.specification()==null?"unclassified":req.specification().type();
        boolean metric=type.equals("video.metric");
        boolean conversation=Set.of("unclassified","conversation").contains(type) || d.light();
        String q=instructions(req.originalQuery());
        boolean inherited=q.matches("(?s).*(?:同样要求|同样的要求|按刚才的格式|还按这个格式).*")
                && scope.topic()==TurnScope.Topic.CONTINUE && scope.anchorRunId()!=null;
        String previous=inherited?memory.recent().stream().filter(m->"user".equals(m.role()) && scope.anchorRunId().equals(m.runId())
                && m.sequence()>=scope.historyFloor()).map(m->instructions(m.text())).findFirst().orElse(""):"";
        int chars=number(CHARS,q),sentences=number(SENTENCES,q),items=number(ITEMS,q);
        boolean explicit=chars+sentences+items>0;
        if(!explicit && !previous.isEmpty()){
            chars=number(CHARS,previous);sentences=number(SENTENCES,previous);items=number(ITEMS,previous);
        }
        boolean atMost=sentences>0 && AT_MOST.matcher(explicit?q:previous).find();
        var need=dependency(req.originalQuery(),scope);
        if(metric && (d.strategy()==Strategy.REUSE || d.strategy()==Strategy.BOUND_TASK))need=Need.EVIDENCE;
        else if(d.light())need=Need.NONE;
        Mode mode=Mode.INHERIT;
        Source source=Source.TASK;
        if(metric && d.strategy()!=Strategy.REUSE)mode=Mode.METRIC;
        else if(conversation && d.strategy()!=Strategy.ASK) {
            source=Source.USER;
            if(q.matches("(?s).*(?:只(?:回复|输出|写|给出)(?:新?片名|原文|改写后的台词|标题|答案)|逐字复述|原样输出).*"))mode=Mode.EXACT_TEXT;
            else if(items>0 || q.matches("(?s).*(?:表格|逐项|分点|分步骤|对比表).*"))mode=Mode.STRUCTURED;
            else if(q.matches("(?s).*(?:详细|深入|展开讲|长文|完整分析|系统讲解|不少于|至少.{0,5}字).*"))mode=Mode.EXTENDED;
            else if(sentences>0 || chars>0 && chars<=160 || q.matches("(?s).*(?:简短|简要|简洁|精简|只写|简述).*"))mode=Mode.BRIEF;
            else if(chars>160)mode=Mode.EXTENDED;
            else if(d.light() || req.intent()==Intent.KNOWLEDGE && q.matches("(?:请)?(?:什么是.{1,18}|.{1,18}是什么意思)[?？。]?")){
                source=Source.DEFAULT;mode=Mode.EXPLAIN;
            }
            else source=Source.DEFAULT;
            if(!explicit && !previous.isEmpty() && chars+sentences+items>0)source=Source.CONTINUATION;
        }
        if(mode==Mode.INHERIT){chars=0;sentences=0;items=0;}
        boolean simple=d.light() && !scope.explicitHistory() && (mode==Mode.EXPLAIN || mode==Mode.BRIEF)
                && (scope.topic()==TurnScope.Topic.NEW || scope.topic()==TurnScope.Topic.RESET);
        var ids=memory.recent().stream().filter(m->m.sequence()>=scope.historyFloor()
                && Objects.equals(m.runId(),scope.anchorRunId())).map(MemoryTypes.Message::id).toList();
        return new ResponsePlan(mode,source,chars,sentences,atMost,items,need,ids,scope.historyFloor(),simple);
    }
}
