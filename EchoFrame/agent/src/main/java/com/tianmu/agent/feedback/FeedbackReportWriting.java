package com.tianmu.agent.feedback;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import java.util.*;
import java.util.regex.Pattern;

/** The writer supplies prose; confirmed titles, evidence and counts remain host-owned. */
public final class FeedbackReportWriting {
    public static final int OBSERVATION_LIMIT=200, RECOMMENDATION_LIMIT=170, REPLY_LIMIT=160, SUMMARY_LIMIT=120, VIDEO_FACT_LIMIT=120;
    public static final String MISSING_TOPICS="REPORT_TOPIC_COUNT";

    private static final Pattern TONE=Pattern.compile("[\\p{IsHan}]{2,12}");
    private static final Pattern SUMMARY_PREFIX=Pattern.compile("^([^：:\\s][^：:\\n]{0,13})[：:]\\s*(.+)$");
    private static final Pattern REPLY_INTENT=Pattern.compile("请问|求问|想问|问一下|求解|求教|求证|"
            +"怎么|怎样|如何|为何|为什么|为啥|多少|多久|多长|哪里|哪儿|哪样|哪(?:个|种|款|里|台|部|家|版|边|一)|"
            +"什么|啥|第几|几(?:个|颗|勺|克|块|次|天|年|月|分|秒|倍|种|款|台|步|分钟|小时)|谁|怎么个|[?？]|"
            +"能否|是否|可否|能不能|可不可以|是不是|有没有|要不要|行不行|买不买|值不值|选不选|能用|够用|有必要|"
            +"纠结|犹豫|担心|可惜|限制|兼容|区别|差异|推荐|值得|适合|建议|"
            +"质疑|不信任|不值得|太差|很差|不好用|难用|难吃|不入味|缺失|不足|没适配|未适配|卡死|故障|缺陷|问题|吐槽|脱节|翻车|不放心|期待|希望|想看|"
            +"还是.*(?:合适|划算|更好|[？?])|(?:该|选|买|要用)哪|以为|误以为|误解|搞错|没弄明白|"
            +"不懂|不明白|(?:[吗么][呀啊呢]?|[呢吧])(?:\\[[^\\[\\]\\s]{1,30}\\])*[？?。！!\\s]*$|"
            +"[啊呀](?:\\[[^\\[\\]\\s]{1,30}\\])+[？?。！!\\s]*$");

    private FeedbackReportWriting() {}
    public static ResultNode validate(String workId,Input input,List<Proposal> proposals){
        if(proposals==null)throw invalid();
        return validate(workId,input,new ReportDraft(List.of(),proposals));
    }
    public static ResultNode validate(String workId,Input input,ReportDraft draft){
        var proposals=draft.topics();
        if(proposals.size()<input.children().size())throw missingTopics();
        if(proposals.size()!=input.children().size())throw invalid();
        var byId=new HashMap<String,Proposal>();
        for(var p:proposals){
            if(p.members().size()!=1 || byId.putIfAbsent(p.members().get(0),p)!=null
                    || p.observation()==null || p.observation().isBlank() || !within(p.observation(),OBSERVATION_LIMIT)
                    || p.recommendation()==null || !within(p.recommendation(),RECOMMENDATION_LIMIT)
                    || !within(p.replyDraft(),REPLY_LIMIT)
                    || !within(p.videoComparison(),VIDEO_FACT_LIMIT)
                    || !p.tone().isEmpty() && !TONE.matcher(p.tone()).matches())throw invalid();
        }
        var confirmedIds=new HashSet<String>();
        var topics=new ArrayList<Topic>();
        for(var child:input.children()){
            var p=byId.remove(child.id());if(p==null)throw invalid();
            confirmedIds.addAll(child.members());
            var sources=input.groups().stream().filter(group->child.members().contains(group.id())).toList();
            boolean noise = child.interactionNoise();
            String videoComparison=input.video()==null || noise?"":p.videoComparison();
            String observation=p.observation();
            if(!sources.isEmpty() && child.observation()!=null && !child.observation().isBlank()
                    && within(child.observation(),OBSERVATION_LIMIT)
                    && (FeedbackNarrativePolicy.overstatesEvidence(observation,sources)
                    || FeedbackNarrativePolicy.referencesAnotherTopic(p,proposals,sources,input.video()))){
                observation=child.observation();
            }
            FeedbackNarrativePolicy.validateSourceProse(sources,input.video(),proposals,
                    observation,p.recommendation(),p.tone(),p.replyDraft(),videoComparison);
            String reply=!noise && groundedReply(sources,p.replyDraftEvidence())?p.replyDraft():"";
            topics.add(new Topic(workId+":T"+(topics.size()+1),child.title(),noise ? child.observation() : observation,
                    noise ? "" : p.recommendation(),List.of(child.id()),child.messages(),child.authorMessages(),
                    child.selection(),noise ? "" : p.tone(),reply,videoComparison,child.kind()));
        }
        if(!byId.isEmpty())throw invalid();
        var summary=draft.overallSummary();
        var confirmed=input.groups().stream().filter(group->confirmedIds.contains(group.id())).toList();
        FeedbackNarrativePolicy.validateSourceProse(confirmed,input.video(),proposals,summary.toArray(String[]::new));
        int maxPoints=FeedbackRerankConfirmation.smallSample(input.groups())?2:3;
        if(confirmed.isEmpty() || summary.size()>maxPoints || summary.stream().anyMatch(point->
                point.isBlank() || !within(point,SUMMARY_LIMIT) || point.indexOf('\n')>=0 || point.indexOf('\r')>=0))
            summary=List.of();
        summary=summary.stream().map(FeedbackReportWriting::normalizePoint).toList();
        return new ResultNode(workId,WorkKind.MERGE,topics,topics.stream().mapToLong(Topic::messages).sum(),
                topics.stream().mapToLong(Topic::authorMessages).sum(),summary);
    }
    static String toneLabel(String tone){
        if(tone.matches(".*(?:吐槽|诟病|质疑|争议|不满|反感|嫌弃|差评).*"))return "吐槽";
        if(tone.matches(".*(?:买账|认可|好评|正向|喜欢|称赞|期待|肯定|赞赏).*"))return "买账";
        return "纠结";
    }
    static String[] summaryParts(String point){
        var matcher=SUMMARY_PREFIX.matcher(point);
        return matcher.matches()?new String[]{matcher.group(1).strip(),matcher.group(2).strip()}:null;
    }
    private static String normalizePoint(String point){
        var parts=summaryParts(point);
        return parts==null?point:parts[0]+"："+parts[1];
    }
    private static boolean groundedReply(List<Group> sources,ReplyEvidence evidence){
        if(evidence==null || evidence.expressionId()==null || evidence.quote()==null)return false;
        String quote=evidence.quote().strip();
        if(quote.length()<4 || !within(quote,REPLY_LIMIT) || FeedbackTextQuality.lowInformation(quote)
                || !REPLY_INTENT.matcher(quote).find())return false;
        return sources.stream().filter(group->!group.author() && group.id().equals(evidence.expressionId()))
                .anyMatch(group->group.text().contains(quote) || group.replies().stream().anyMatch(reply->reply.text().contains(quote)));
    }
    private static boolean within(String text,int limit){
        return text.codePointCount(0,text.length())<=limit;
    }
    public static AgentException missingTopics(){
        return new FeedbackCorrectionException(new Correction(List.of(),List.of(),List.of(),List.of(),MISSING_TOPICS));
    }
    private static AgentException invalid(){return new AgentException("INVALID_ANALYSIS","Report writing must preserve every confirmed topic");}
}
