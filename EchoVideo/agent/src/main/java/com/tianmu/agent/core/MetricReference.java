package com.tianmu.agent.core;

import java.util.Optional;
import java.util.regex.Pattern;

/** Only closed, single-purpose references may reuse facts. Extra constraints go through normal preparation. */
public record MetricReference(String date, boolean metricExplicit) {
    private static final String PRIOR = "(?:刚才|刚刚|上一轮|上轮|上一次|上次|前面)";
    private static final String VIDEO = "(?:查(?:询)?的|统计的)?(?:是)?(?:哪个|哪条|哪一个)视频(?:ID|编号)?";
    private static final String COUNT = "弹幕(?:数(?:量)?|量)?(?:一共|总共)?(?:是|有|为)?(?:多少|几)(?:条)?";
    private static final String REPEAT = "(?:只|请|再)?(?:复述|重复|再说|说|告诉我)(?:一下|一遍)?";
    private static final Pattern RECALL = Pattern.compile("(?:请)?(?:"
            + PRIOR+"(?:的)?(?:"+VIDEO+"(?:和)?(?:"+COUNT+")?|(?:查到的|查的|查询的|统计的)?(?:那个视频|视频)?(?:的)?"+COUNT+"|(?:查到的|查询的)?(?:结果|数据)(?:是什么|是多少)?)"
            + "|"+PRIOR+"(?:的)?(?:视频编号|视频ID)(?:和弹幕数(?:量)?)?(?:是什么|是多少)?"
            + "|"+REPEAT+PRIOR+"(?:的)?(?:查询|查到的|查询的)?(?:弹幕数(?:量)?|结果|数据)"
            + "|(?:那个视频|这个视频|该视频|它)(?:的)?"+COUNT
            + ")(?:呢|来着)?(?:"+REPEAT+PRIOR+"的?(?:结果|数据))?");
    private static final Pattern CHANGE = Pattern.compile(
            "(?:那|再查(?:一下)?|换成|改为|改成|同一视频|同一个视频|那个视频|它|刚才的视频|刚才那个视频)?"
            + "(昨天|前天|今天|[0-9]{4}-[0-9]{2}-[0-9]{2})(?:的)?(?:弹幕数(?:量)?|"+COUNT+")?(?:呢|怎么样)?");
    public static Optional<MetricReference> parse(String raw) {
        if (raw.length()>100 || ConversationTopics.switchesTopic(raw)) return Optional.empty();
        String text=raw.replaceAll("[\\s，,。？?！!]","");
        if (RECALL.matcher(text).matches())
            return Optional.of(new MetricReference(null,text.contains("弹幕")));
        var changed=CHANGE.matcher(text);
        if (changed.matches() && !text.equals(changed.group(1)))
            return Optional.of(new MetricReference(changed.group(1),text.contains("弹幕")));
        return Optional.empty();
    }
}
