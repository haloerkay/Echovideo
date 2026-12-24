package com.tianmu.agent.preparation;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import java.math.BigDecimal;
import java.util.*;
import java.util.regex.Pattern;

/** Supported playback grammar is deterministic; unsupported or conflicting ranges require clarification. */
public final class VideoContentTask {
    private VideoContentTask() {}
    private static final String JOIN = "\\s*(?:到|至|[-~～—])\\s*";
    private static final Pattern SECONDS = Pattern.compile("(?<![\\d.])第?([+-]?\\d+(?:\\.\\d+)?)\\s*秒?" + JOIN + "第?([+-]?\\d+(?:\\.\\d+)?)\\s*秒");
    private static final Pattern MIN_SEC = Pattern.compile("(?<![\\d.])第?(\\d{1,3})\\s*分\\s*(\\d{1,2}(?:\\.\\d+)?)\\s*秒" + JOIN + "第?(\\d{1,3})\\s*分\\s*(\\d{1,2}(?:\\.\\d+)?)\\s*秒");
    private static final Pattern CLOCK = Pattern.compile("(?<![\\d:])(\\d{1,3}:[0-5]\\d(?:\\.\\d{1,3})?)" + JOIN + "(\\d{1,3}:[0-5]\\d(?:\\.\\d{1,3})?)(?![\\d:])");
    private static final Pattern ABSENT_FEEDBACK = Pattern.compile("(?:没有|没(?:有)?(?:收到|看到|查到)?|零|暂无|(?<!\\d)0)\\s*(?:新(?:增|的)?|一条|任何|条|观众的?)*\\s*(?:留言|评论|弹幕|观众反馈)");
    private static final String VISUAL_ACTION = "(?:看看|看一下|看一看|看下|分析|检查|复盘|看|结合|参考|读(?:取)?|对照|评估|审视|回顾|审阅)";
    private static final Pattern VISUAL_REQUEST = Pattern.compile(VISUAL_ACTION
            + ".{0,12}(?:画面|镜头|字幕|原片|视频\\d*(?:本身|自身|的?(?:实际)?内容)|视频\\d*(?=\\s*(?:$|哪里|哪儿|怎么改|做得|找|有何|有什么|好不好)))"
            + "|视频(?:本身|自身|画面|内容).{0,12}(?:哪里|改进|问题|做得|复盘|分析)");
    public static boolean explicitlyRequested(String text) {
        for (String clause : text.split("[，,。；;！!？?\\n]")) {
            if (VISUAL_REQUEST.matcher(clause).find() && !clause.matches("(?s).*(?:不用|无需|不要|不必|不需要|别|不看|排除).{0,12}(?:画面|镜头|字幕|原片|视频).*")) return true;
        }
        return false;
    }
    static boolean videoDespiteAbsentFeedback(String text) {
        return ABSENT_FEEDBACK.matcher(text).find() && explicitlyRequested(text)
                && !text.matches("(?s).*(?:生成|制作|写|出|做|给我|来)[^，,。；;！!？?]{0,14}报告.*")
                && !text.matches("(?s).*(?:也|再|同时|另外)(?:帮我)?(?:看|统计|分析|检查|读取|查)(?:看|看一下|一下)?(?:下|一下)?(?:观众)?(?:评论|弹幕|留言|反馈).*");
    }
    public static boolean currentSegmentRequested(String text) {
        return ConversationTopics.currentPlayback(text);
    }
    public static boolean requested(String text) {
        if (CreatorInteractionTask.requested(text)) return false;
        if (videoDespiteAbsentFeedback(text)) return true;
        if (audienceFeedbackIntent(text) && !pureVideoInstruction(text)) return false;
        if (!text.matches("(?s).*只(?:看|分析|读取|关注)(?:视频(?:内容)?|画面).*")
                && !text.contains("视频内容报告")
                && text.matches("(?s).*(?:生成|制作|写|出|做|整理|梳理|给我|来)[^，,。；;！!？?]{0,16}(?:报告|复盘).*")
                && text.matches("(?s).*(?:评论|留言|弹幕|观众|网友|粉丝|大家|反馈|吐槽|批评|好评|差评|争议).*")) return false;
        return !AudienceReportTask.requested(text) && !DanmakuReportTask.requested(text) && !CommentAnalysisTask.requested(text) && !text.contains("弹幕") && !ConversationTopics.general(text)
                && (text.matches("(?s).*(画面|剧情|镜头|对白|讲了什么|发生了什么).*")
                    || text.contains("内容") && (text.contains("视频") || text.contains("片段") || DanmakuTarget.matcher(text).find())
                    || ConversationTopics.videoContent(text) || currentSegmentRequested(text));
    }
    private static boolean audienceFeedbackIntent(String text) {
        return text.matches("(?s).*(?:(?:评论区|观众|大家|大伙儿?|网友|粉丝|底下).{0,26}(?:讨论|吐槽|吵|骂|夸|批评|评价|看法|反响|争议|反馈|怎么看|杠)"
                + "|(?:评论|弹幕|留言|反馈).{0,16}(?:观众|大家|网友|粉丝|底下)).*");
    }
    private static boolean pureVideoInstruction(String text) {
        return text.matches("(?s).*(?:只看|只分析|仅看|单看|纯看|专门看).{0,8}(?:视频|画面|镜头|原片|内容).*");
    }
    public static Specification parse(String text) {
        var ids = DanmakuTarget.matcher(text).results().toList();
        if (ids.size() != 1) throw new IllegalArgumentException("请明确一个要分析的视频ID。");
        Map<String, Object> values = new LinkedHashMap<>();
        try { values.put("video_id", Long.parseLong(ids.get(0).group(1))); }
        catch (NumberFormatException e) { throw new IllegalArgumentException("请提供有效的视频ID。"); }
        var seconds = SECONDS.matcher(text).results().toList();
        var clocks = CLOCK.matcher(text).results().toList();
        var minSecs = MIN_SEC.matcher(text).results().toList();
        if (seconds.size() + clocks.size() + minSecs.size() > 1) throw new IllegalArgumentException("请一次指定一个播放区间。");
        String remaining = text;
        if (!seconds.isEmpty()) {
            var match = seconds.get(0);
            values.put("start_ms", millis(match.group(1))); values.put("end_ms", millis(match.group(2)));
            remaining = text.substring(0, match.start()) + text.substring(match.end());
        } else if (!clocks.isEmpty()) {
            var match = clocks.get(0);
            values.put("start_ms", clock(match.group(1))); values.put("end_ms", clock(match.group(2)));
            remaining = text.substring(0, match.start()) + text.substring(match.end());
        } else if (!minSecs.isEmpty()) {
            var match = minSecs.get(0);
            values.put("start_ms", minSecMillis(match.group(1), match.group(2)));
            values.put("end_ms", minSecMillis(match.group(3), match.group(4)));
            remaining = text.substring(0, match.start()) + text.substring(match.end());
        }
        if (Pattern.compile("秒|分钟|\\d\\s*分|\\d\\s*[:：]|时段|区间|时间范围").matcher(remaining).find())
            throw new IllegalArgumentException("请用完整播放区间，例如第2秒到第6秒，或00:02到00:06（最多120秒）。");
        Map<String, String> provenance = new LinkedHashMap<>();
        values.keySet().forEach(key -> provenance.put(key, "user_input"));
        try { return new Specification("video.content", values, provenance); }
        catch (IllegalArgumentException e) { throw new IllegalArgumentException("播放区间须从非负时间开始，结束晚于开始，且不超过120秒。"); }
    }
    private static long minSecMillis(String minutes, String seconds) {
        BigDecimal sec = new BigDecimal(seconds);
        if (sec.compareTo(BigDecimal.valueOf(60)) >= 0) throw new IllegalArgumentException("播放时间秒数须小于60秒。");
        return Math.addExact(Math.multiplyExact(Long.parseLong(minutes), 60_000), millis(seconds));
    }
    private static long millis(String value) {
        try { return new BigDecimal(value).movePointRight(3).longValueExact(); }
        catch (ArithmeticException e) { throw new IllegalArgumentException("播放时间须为毫秒精度的有效数字。"); }
    }
    /** Extract only playback syntax; report collection dates remain a separate constraint. */
    static Optional<TaskConditions.Video> playbackBounds(String text, long videoId) {
        return playbackBounds(text, videoId, false);
    }
    static Optional<TaskConditions.Video> playbackBounds(String text, long videoId, boolean reportTask) {
        var seconds = SECONDS.matcher(text).results().toList();
        var clocks = CLOCK.matcher(text).results().toList();
        var minSecs = MIN_SEC.matcher(text).results().toList();
        if (seconds.isEmpty() && clocks.isEmpty() && minSecs.isEmpty()) {
            if (reportTask && !text.matches("(?s).*(?:播放区间|播放范围|(?:\\d+\\s*[分秒]|:\\d{2}).{0,4}(?:到|至|~|～|—)).*")) {
                return Optional.empty();
            }
            if (!text.contains("秒") && !text.matches("(?s).*播放\\s*\\d.*")) return Optional.empty();
        }
        if (seconds.size() + clocks.size() + minSecs.size() != 1)
            throw new IllegalArgumentException("请指定一个完整播放区间，例如第2秒到第6秒（最多120秒）。");
        String range = !seconds.isEmpty() ? seconds.get(0).group() : !clocks.isEmpty() ? clocks.get(0).group() : minSecs.get(0).group();
        return Optional.of((TaskConditions.Video) parse("视频" + videoId + " " + range).typed());
    }
    private static long clock(String value) {
        String[] parts = value.split(":");
        return Math.addExact(Math.multiplyExact(Long.parseLong(parts[0]), 60_000), millis(parts[1]));
    }
}
