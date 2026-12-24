package com.tianmu.agent.feedback;

import com.tianmu.agent.feedback.FeedbackModels.*;
import java.util.*;
import java.util.regex.Pattern;

/** Presentation gate, not a general fact checker. Dataset statistics belong to the host ledger. */
public final class FeedbackNarrativePolicy {
    private FeedbackNarrativePolicy() {}
    private static final String NUMBER="[0-9零〇一二两三四五六七八九十百千万]+";
    private static final Pattern COUNTS=Pattern.compile(
            "(?:作者|观众|用户|反馈|弹幕|评论|消息|记录)(?:的)?(?:发言|评论|弹幕|消息|反馈|记录|人数|数量)?(?:一共|总共|共有|共计|合计|共|有|为|是|仅有|仅|约|至少|超过|不足|不到|近|达|达到)?[\\s:：]*"+NUMBER+"(?:条|人|次)"
            +"|"+NUMBER+"条(?:均|都|全部)(?:为|是)?(?:作者|观众)"
            +"|(?:共计|合计|共有|共|总计|一共)"+NUMBER+"条(?:评论|弹幕|反馈|消息|记录|发言)"
            +"|(?:本次|本批|本批次|这批|本报告|反馈样本)(?:共有|包含|包括|覆盖|涉及|处理|一共|合计|共|有|计)?"+NUMBER+"条"
            +"|(?:占比|好评率|负面率|正面率)(?:为|是|约|达到|达)?[\\s:：]*"+NUMBER+"(?:\\.[0-9]+)?[%％]"
            +"|"+NUMBER+"(?:\\.[0-9]+)?[%％]的(?:观众|用户|评论|弹幕|反馈)"
            +"|百分之"+NUMBER+"的(?:观众|用户|评论|弹幕|反馈)");
    private static final Pattern REFERENCES=Pattern.compile(
            "(?<![A-Za-z0-9_])(?:[DEGCKT]:?[1-9][0-9]*|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}:T[1-9][0-9]*)(?![A-Za-z0-9_])");
    private static final Pattern EXAGGERATION=Pattern.compile(
            "(?:大?多数|绝大(?:多数|部分)|大部分|一半|半数)\\s*(?:的?)(?:观众|用户|评论|弹幕|反馈|人)"
            +"|半数以上|过半(?:的)?(?:观众|用户|评论|弹幕|反馈|人)|全网\\s*(?:都|一致)|普遍\\s*(?:不满|认为|反映|吐槽|认可)"
            +"|(?:几乎|近乎)\\s*(?:所有|全体)(?:的)?(?:观众|用户|评论|弹幕|反馈|人)"
            +"|清一色|一边倒|一致认为|所有(?:观众|用户|人)都");
    private static final Pattern EXAGGERATION_NEGATION=Pattern.compile(
            "(?:并非是?|并不是|倒不是|不是|远算不上|算不上|不算|谈不上|远非|并未|没有|没到|并不|未必)(?:\\s*的)?\\s*$");
    private static final Pattern QUOTE=Pattern.compile("“([^”]*)”|「([^」]*)」|\"([^\"]*)\"");

    public static void validate(Input input,List<Proposal> proposals){
        String source=sourceCorpus(input.groups());
        String corpus=corpus(input,source);
        for(var proposal:proposals){
            for(String text:List.of(proposal.title(),proposal.observation(),proposal.recommendation(),proposal.tone(),proposal.replyDraft(),proposal.videoComparison()))
                validateText(text,corpus,source,proposals);
        }
    }

    static void validateSourceProse(List<Group> groups,List<Proposal> proposals,String... texts){
        validateSourceProse(groups,null,proposals,texts);
    }

    static void validateSourceProse(List<Group> groups,com.tianmu.agent.core.VideoContent.Facts video,List<Proposal> proposals,String... texts){
        String source=sourceCorpus(groups);
        String corpus=appendVideo(new StringBuilder(source),video).toString();
        for(String text:texts)validateText(text,corpus,source,proposals);
    }

    static boolean overstatesEvidence(String observation,List<Group> sources){
        return hasUnnegatedExaggeration(withoutVerifiedQuotes(observation,sourceCorpus(sources)));
    }

    private static void validateText(String text,String corpus,String source,List<Proposal> proposals){
        String generated=withoutVerifiedQuotes(text,corpus);
        if(COUNTS.matcher(generated).find())reject(proposals,"NARRATIVE_DATASET_COUNTS");
        if(hasUnnegatedExaggeration(withoutVerifiedQuotes(text,source)))reject(proposals,"NARRATIVE_EXAGGERATION");
        if(unsupportedReferences(generated,corpus).findAny().isPresent())
            reject(proposals,"NARRATIVE_INTERNAL_REFERENCE");
    }

    static boolean referencesAnotherTopic(Proposal current,List<Proposal> topics,List<Group> groups,
                                          com.tianmu.agent.core.VideoContent.Facts video){
        String corpus=appendVideo(new StringBuilder(sourceCorpus(groups)),video).toString();
        return unsupportedReferences(withoutVerifiedQuotes(current.observation(),corpus),corpus)
                .anyMatch(token->topics.stream().anyMatch(other->other!=current && token.equals(other.key())));
    }

    private static java.util.stream.Stream<String> unsupportedReferences(String generated,String corpus){
        // G1 can be a real device model. Only source-supported identifiers are exempt.
        return REFERENCES.matcher(generated).results().map(java.util.regex.MatchResult::group)
                .filter(token->!Pattern.compile("(?<![A-Za-z0-9_])"+Pattern.quote(token)+"(?![A-Za-z0-9_])")
                        .matcher(corpus).find());
    }

    private static String sourceCorpus(List<Group> groups){
        var text=new StringBuilder();
        groups.forEach(g->text.append(g.text()).append('\n').append(g.replyContext()).append('\n'));
        groups.forEach(g->g.replies().forEach(r->text.append(r.text()).append('\n')));
        return text.toString();
    }
    private static String corpus(Input input,String source){
        var text=new StringBuilder(source);
        input.children().forEach(t->text.append(t.title()).append('\n').append(t.observation()).append('\n').append(t.recommendation()).append('\n'));
        return appendVideo(text,input.video()).toString();
    }
    private static StringBuilder appendVideo(StringBuilder text,com.tianmu.agent.core.VideoContent.Facts video){
        if(video!=null){text.append(video.summary()).append('\n').append(video.transcript());video.moments().forEach(m->text.append('\n').append(m.observation()));}
        return text;
    }
    private static String withoutVerifiedQuotes(String text,String corpus){
        var quotes=QUOTE.matcher(text);var clean=new StringBuilder();int end=0;
        while(quotes.find()){
            clean.append(text,end,quotes.start());
            String content=quotes.group(1)!=null?quotes.group(1):quotes.group(2)!=null?quotes.group(2):quotes.group(3);
            clean.append(!content.isBlank() && corpus.contains(content)?" ":quotes.group());end=quotes.end();
        }
        return clean.append(text,end,text.length()).toString();
    }
    private static boolean hasUnnegatedExaggeration(String text){
        var matches=EXAGGERATION.matcher(text);
        while(matches.find()){
            String prefix=text.substring(Math.max(0,matches.start()-6),matches.start());
            if(!EXAGGERATION_NEGATION.matcher(prefix).find())return true;
        }
        return false;
    }
    private static void reject(List<Proposal> proposals,String issue){
        throw new FeedbackCorrectionException(new Correction(proposals,List.of(),List.of(),List.of(),issue));
    }
}
