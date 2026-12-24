package com.tianmu.agent.core;

import java.util.regex.Pattern;

/** Distinguishes explicit general advice/definitions from requests to read business data. */
public final class ConversationTopics {
    private ConversationTopics() {}
    public static boolean switchesTopic(String text) { return text.strip().matches("(?s)^(换个话题|换一个话题|另一个问题|不聊这个|先不说这个).*"); }
    private static final Pattern GENERAL = Pattern.compile("什么是|是什么意思|解释|科普|(?:如何|怎样|怎么)(?:提高|提升|改善|增加|设计|分析|理解)|话术|开场白|通用建议|运营建议|互动建议");
    private static final Pattern DATA_ACTION = Pattern.compile("(?:请|帮我|给我|直接)(?:查询|查一下|统计|分析)|查询|统计|有多少|共有|总共|几条|生成.{0,12}报告|出.{0,8}报告");
    private static final Pattern VIDEO_CONTENT = Pattern.compile("画面|剧情|镜头|对白|(?:视频|片段).{0,12}(?:内容|讲了什么|发生了什么)|(?:看懂|看看|看一下|分析).{0,10}(?:视频|片段)");
    private static final Pattern VIEW_ACTION = Pattern.compile("分析|概括|描述|总结|讲了什么|发生了什么|看懂|看看|看一下|说明|是什么|有什么");
    private static final Pattern CURRENT_PLAYBACK = Pattern.compile("当前播放|当前片段|这段画面|解释(?:一下)?这里|刚才.{0,8}(?:这里|这一段|这段|这个片段)");
    // A comparison of filmmaking concepts has no video target. Require both explicit concepts.
    private static final String TECHNIQUE =
            "(?:[长短]|推|拉|跟|摇|移|空|主观|客观|定焦|变焦|广角|长焦|微距|标准|鱼眼|固定|运动)镜头"
            +"|蒙太奇|景深|光圈|焦距|景别|特写|全景|中景|远景|跳切|转场|运镜|分镜|构图|手持拍摄|稳定器拍摄";
    private static final Pattern COMPARISON = Pattern.compile(
            "(?:对比|比较|区别|差异)[：: ]*(?:"+TECHNIQUE+")(?:与|和|、|及|或|vs)(?:"+TECHNIQUE+")"
            +"|(?:"+TECHNIQUE+")(?:与|和|及|vs)(?:"+TECHNIQUE+")(?:的)?(?:区别|差异|对比|有什么不同)");
    private static final Pattern TARGET = Pattern.compile(
            "视频|片段|这段|这里|我的|刚才|当前|上次|上轮|第.{0,5}(?:秒|分|集)|画面|剧情|对白|弹幕|评论|播放|编号|[0-9]{3,}|[0-9][:：][0-9]|https?://");
    public static boolean general(String text) {
        if (text.matches("(?s).*(?:解释|讲解).*(?:当前播放|当前片段|这个视频|这段画面|这里).*")) return false;
        return !DATA_ACTION.matcher(text).find() && (GENERAL.matcher(text).find()
                || COMPARISON.matcher(text).find() && !TARGET.matcher(text).find());
    }
    public static boolean videoContent(String text) { return !general(text) && VIDEO_CONTENT.matcher(text).find() && VIEW_ACTION.matcher(text).find(); }
    public static boolean currentPlayback(String text) { return CURRENT_PLAYBACK.matcher(text).find(); }
}
