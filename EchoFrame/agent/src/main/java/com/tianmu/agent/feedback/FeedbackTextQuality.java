package com.tianmu.agent.feedback;

import java.text.Normalizer;

/** Conservative screening of pure cheers; substantive text around cheers is retained. */
final class FeedbackTextQuality {
    private static final java.util.regex.Pattern NON_SUBSTANTIVE_MARKUP=java.util.regex.Pattern.compile(
            "\\[[^\\[\\]\\s]{1,30}\\]|回复\\s*[@＠][^:：\\r\\n]{1,80}[:：]|[@＠][\\p{L}\\p{N}_-]+");
    private FeedbackTextQuality() {}
    static long effectiveChars(String text,int limit){
        return NON_SUBSTANTIVE_MARKUP.matcher(text).replaceAll("").codePoints().filter(Character::isLetterOrDigit).limit(limit).count();
    }
    static String normalized(String text){
        return Normalizer.normalize(text,Normalizer.Form.NFKC).replaceAll("[\\p{Z}\\s]+"," ").strip();
    }
    static String exclusion(String clean,boolean author,int minimum){
        if(author)return "AUTHOR_CONTEXT";
        if(clean.isEmpty())return "EMPTY";
        if(clean.matches("^(?:@[^@\\s]+\\s*)+$"))return "MENTION_ONLY";
        String substantive=clean.replaceAll("\\[[^\\[\\]\\s]{1,30}\\]","").strip();
        if(substantive.codePoints().noneMatch(Character::isLetterOrDigit))return "EMOJI_ONLY";
        if(lowInformation(substantive))return "LOW_INFORMATION";
        return clean.codePoints().filter(Character::isLetterOrDigit).count()<minimum?"SHORT_TEXT":null;
    }
    static boolean lowInformation(String text) {
        String value=Normalizer.normalize(text,Normalizer.Form.NFKC)
                .replaceAll("\\[[^\\[\\]\\s]{1,30}\\]", "")
                .replaceAll("[\\p{P}\\p{Z}\\s]", "");
        int[] points=value.codePoints().toArray();
        if(points.length==0)return true;
        if(points.length>=3 && java.util.Arrays.stream(points).allMatch(p->p==points[0]))return true;
        return value.matches("(?i)(?:6{2,}|8{2,}|9{2,}|233+|[hw]{3,}|(?:哈|呵|啊|哦|噢|哇|嘻|嘿){3,})");
    }
}
