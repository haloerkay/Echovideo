package com.tianmu.agent.feedback;

import com.tianmu.agent.runtime.control.CallControl;
import org.apache.lucene.analysis.cn.smart.SmartChineseAnalyzer;
import org.apache.lucene.analysis.tokenattributes.OffsetAttribute;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.*;
import java.util.function.Consumer;
import java.util.regex.Pattern;

final class FeedbackReportKeywords {
    private static final Set<String> STOP_WORDS=Set.of("这个","那个","这样","一样","真的","感觉","觉得","可以","就是",
            "还是","有点","还有","一下","已经","比较","时候","什么","没有","一个","视频","观众","大家","因为","所以",
            "但是","如果","其实","非常","这种","那种","应该","然后","里面","回复","doge","bili","call",
            "哈哈","哈哈哈","确实","嘿嘿","呵呵","嘻嘻","同感","确有","up","bilibili","现在","或者",
            "可能","出来","起来","直接","第一","事实","为什么");
    private static final Pattern PLATFORM_MARKUP=Pattern.compile(
            "(?i)回复\\s*[@＠][^:：\\r\\n]{1,80}[:：]|[@＠][\\p{L}\\p{N}_\\-]+|\\[[^\\[\\]\\r\\n]{1,60}\\]|【[^【】\\r\\n]{1,60}】");
    private static final Pattern PLATFORM_REACTIONS=Pattern.compile("[哈呵嘿嘻]{2,}|交\\s*作业");
    private static final int LIMIT=20;

    private FeedbackReportKeywords(){}

    static List<FeedbackReportJson.Keyword> count(Consumer<Consumer<String>> originals,CallControl control){
        var counts=new HashMap<String,Long>();
        try(var analyzer=new SmartChineseAnalyzer()){
            originals.accept(original->{
                control.checkpoint();
                String text=PLATFORM_REACTIONS.matcher(PLATFORM_MARKUP.matcher(original).replaceAll(" ")).replaceAll(" ");
                var matched=new HashSet<String>();
                try(var tokens=analyzer.tokenStream("feedback",text)){
                    var offset=tokens.addAttribute(OffsetAttribute.class);
                    tokens.reset();
                    while(tokens.incrementToken()){
                        var term=text.substring(offset.startOffset(),offset.endOffset()).toLowerCase(Locale.ROOT);
                        if(term.codePointCount(0,term.length())>=2 && term.codePoints().allMatch(Character::isLetterOrDigit)
                                && term.codePoints().anyMatch(Character::isLetter) && !STOP_WORDS.contains(term))matched.add(term);
                    }
                    tokens.end();
                }catch(IOException impossible){throw new UncheckedIOException(impossible);}
                matched.forEach(term->counts.merge(term,1L,Long::sum));
            });
        }
        return counts.entrySet().stream().sorted(Map.Entry.<String,Long>comparingByValue().reversed()
                        .thenComparing(Map.Entry.comparingByKey())).limit(LIMIT)
                .map(hit->new FeedbackReportJson.Keyword(hit.getKey(),hit.getValue())).toList();
    }
}
