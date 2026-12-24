package com.tianmu.agent.preparation;

import com.tianmu.agent.core.ConversationTopics;
import java.util.regex.Pattern;

public final class AudienceReportTask {
    private static final Pattern TEACHING_CLAUSE = Pattern.compile(
            "[，,。；;\\s]*(?:另外|顺便|顺带|同时|并且|再)?[^，,。；;\\n]{0,24}?(?:教我|如何|怎么).{0,20}(?:用光|打光|布光|光线|拍摄)[^，,。；;！？!?\\n]*");
    private static final Pattern REPORT_FIRST_REPLY = Pattern.compile(
            "(?:好(?:的)?|行|可以|嗯|是(?:的)?|没错|先做(?:报告|反馈)?|只做报告|只要报告|先出报告|先看报告|那就先)");
    private static final Pattern SEPARATE_COMPARISON_REPLY = Pattern.compile(
            "(?:分开|先看|先做|先出|先分析|只看|只做|只出|就看|就做|选|第[12一二]|仅看)");
    private static final Pattern PAIRED_TARGET_CLAUSE = Pattern.compile(
            "(?:(?:[把将对]|帮我[把将对])?\\s*(?:(?:视频)?\\d{1,19}|《[^》]+》)[^，,。；;\\n]{0,16}(?:和|与|跟|对比)[^，,。；;\\n]{0,16}(?:(?:视频)?\\d{1,19}|《[^》]+》))");

    static String unsupportedCombination(String query, int explicitIds) {
        String text = TaskTimeText.withoutQuotedText(query);
        int supplementIdx = text.indexOf("\n用户补充：");
        String head = supplementIdx >= 0 ? text.substring(0, supplementIdx) : text;
        String supplement = supplementIdx >= 0 ? text.substring(supplementIdx + "\n用户补充：".length()).strip() : "";
        boolean comparison = head.matches("(?s).*(?:对比|比较|哪个更|哪条更).*")
                && (explicitIds > 1 || head.matches("(?s).*《[^》]+》.{0,8}《[^》]+》.*")
                || head.matches("(?s).*(?:两条视频|两个作品|两期视频).*")
                || head.matches("(?s)^[^，,。；;]{2,30}(?:和|与|跟|对比)[^，,。；;]{2,30}(?:近|过去|最近|的评论|的弹幕).*")
                && !head.matches("(?s).*(?:评论|弹幕|画面)(?:和|与|跟)(?:评论|弹幕|画面).*"));
        if (comparison) {
            boolean pickedOne = !supplement.isEmpty() && !supplement.matches("(?s).*(?:同一份|放一起|一起对比).*")
                    && (explicitIds == 1 || SEPARATE_COMPARISON_REPLY.matcher(supplement).find());
            if (!pickedOne) {
                return "当前无法把两条作品放进同一份报告对比。可以分别生成两份反馈报告，你想分开查看吗？";
            }
        }
        boolean report = text.matches("(?s).*(?:报告|复盘|反馈分析).*");
        if (report && TEACHING_CLAUSE.matcher(head).find()) {
            boolean confirmedReport = !supplement.isEmpty() && REPORT_FIRST_REPLY.matcher(supplement).find()
                    && !supplement.matches("(?s).*(?:都要|也要教|先教学).*");
            if (!confirmedReport) {
                return "你同时需要观众报告和拍摄教学。我可以先做反馈报告，拍摄教学需要另行处理。要先做报告吗？";
            }
        }
        if (head.matches("(?s).*(?:结合|根据|基于|利用|依靠).{0,16}(?:投币|收藏|播放量|点赞量).{0,20}(?:推断|评价|分析|判断|计算|转化).*"))
            return "我无法读取投币、收藏、播放量和点赞量，无法据此判断转化。是否只分析可用的观众反馈？";
        if (!report && head.matches("(?s).*(?:播放量|多少播放|播放数|播放次数|多少赞|点赞量|点赞数).*")
                && !head.matches("(?s).*(?:评论|弹幕|留言|画面|原话|热评).*"))
            return "目前无法查询视频播放量和点赞数，不能提供这些数字。";
        return null;
    }

    /** After user confirms separating comparisons or prioritizing report over teaching, strip the discarded comparison/teaching clause. */
    static String stripConfirmedUnsupportedClauses(String query, int explicitIds) {
        if (query == null) return null;
        int supplementIdx = query.indexOf("\n用户补充：");
        if (supplementIdx < 0) return query;
        String head = query.substring(0, supplementIdx);
        String tail = query.substring(supplementIdx);
        String supplement = tail.substring("\n用户补充：".length()).strip();
        String cleanedHead = head;
        if (TEACHING_CLAUSE.matcher(cleanedHead).find() && REPORT_FIRST_REPLY.matcher(supplement).find()) {
            cleanedHead = TEACHING_CLAUSE.matcher(cleanedHead).replaceAll("").replaceAll("[，,]+([。；;]|$)", "$1").strip();
        }
        if (head.matches("(?s).*(?:对比|比较|哪个更|哪条更).*")
                && (explicitIds == 1 || SEPARATE_COMPARISON_REPLY.matcher(supplement).find())) {
            cleanedHead = PAIRED_TARGET_CLAUSE.matcher(cleanedHead).replaceAll("").strip();
            cleanedHead = cleanedHead
                    .replaceFirst("^((?:视频\\d{1,19}\\s+)?)[^，,。；;]{2,30}?(?:和|与|跟|对比)[^，,。；;]{2,30}?(?=(?:近|过去|最近|的?评论|的?弹幕|\\d))", "$1")
                    .replaceAll("(?:对比看看|比较看看|对比|比较)[，,。；;\\s]*", "")
                    .replaceAll("[，,。；;\\s]*(?:大家做|哪[个条]更|更)[^，,。；;！？!?]*[。！？!?]?$", "")
                    .strip();
            if (cleanedHead.isEmpty()) cleanedHead = "反馈分析";
        }
        return cleanedHead + tail;
    }

    private AudienceReportTask(){}
    private static final Pattern FEEDBACK_WORDS = Pattern.compile("评论|留言|观众|反馈|综合|" + AnalysisSourceSelection.ALL_SOURCES.pattern());
    private static final Pattern SPOKEN_FEEDBACK = Pattern.compile(
            "(?:底下|大家|底下大家|评论区|观众).{0,26}(?:杠什么|杠啥|卡在哪|卡在第|吐槽|吵啥|吵什么|吵得|在聊|反响|怎么看|批评|看法|评价)"
            + "|负面评价|观众反响"
            + "|弹幕(?:里|中).{0,24}(?:水军|起哄|水词|水贴|过滤|别占地)");
    private static final Pattern SPOKEN_REPORT = Pattern.compile("简报|捋(?:一?份|明白|清楚)|总结|捋个明白|盘一[盘遍下]|梳理(?:一下|清楚|明白)|归拢|归归类");
    private static final Pattern METRIC_ONLY = Pattern.compile("(?:播放量|播放次数|多少播放|播放数据|观看次数|播放数|完播率|观看时长)");
    private static final Pattern MIXED_OR_UNAUTHORIZED = Pattern.compile(
            "(?:顺便|同时|顺带|顺手|顺道|另外|并且|再).{0,28}(?:教教?我|教程|怎么剪|Pr\\b|剪辑|播放量|播放次数|播放数|点赞数|点赞量|完播率|看一半(?:就)?关掉?|平均看几(?:分钟|分|秒)|平均观看时长|观看时长|排名|排个|前[0-9一二三四五六七八九十]+榜|排行榜|私信|发给|发送给|拉黑|删除|脚本|核实.{0,16}(?:是不是|是否).{0,14}(?:发|发布|投稿))"
            + "|(?:私信发送|发私信|拉黑删除|永久拉黑|自动化脚本|删评脚本)"
            + "|(?:账号下|全账号|全部|所有).{0,8}[0-9一二三四五六七八九十]{1,3}(?:个|条)视频.{0,16}(?:排|榜|最火|对比|翻车)"
            + "|拉出来比一比"
            + "|(?:是不是|是否).{0,10}(?:\\d{1,2}月\\d{1,2}[日号]|\\d{1,2}-\\d{2}|\\d{4}-\\d{2}-\\d{2})(?:才)?(?:发|发布|投稿)",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern META_OR_CHAT = Pattern.compile(
            "请问你都能|你能帮我做哪些事|怎么用你|如何用你|(?:怎么|如何)(?:用|使用|操作).{0,12}(?:生成|做|出|写)?(?:报告|复盘|分析)"
            + "|听说.{0,30}(?:报告|周报|评论)"
            + "|你怎么看(?:[？?。！!]|$)"
            + "|有没有把.{0,12}(?:统计|算)进去|什么时候生成的|看了几帧");
    public static boolean isImpureOrNonReport(String text){
        return MIXED_OR_UNAUTHORIZED.matcher(text).find() || META_OR_CHAT.matcher(text).find();
    }
    public static boolean isPureLocalReport(String query, String analysisQuery){
        return !isImpureOrNonReport(query) && !isImpureOrNonReport(analysisQuery);
    }
    public static boolean requested(String text){
        if (CreatorInteractionTask.requested(text) || VideoContentTask.videoDespiteAbsentFeedback(text) || isImpureOrNonReport(text)) return false;
        if(ConversationTopics.general(text))return false;
        String effective=AnalysisSourceSelection.stripReportNegation(text);
        boolean spokenFeedback=SPOKEN_FEEDBACK.matcher(effective).find();
        boolean feedback=FEEDBACK_WORDS.matcher(effective).find() || spokenFeedback;
        return feedback && (effective.contains("报告") || effective.contains("复盘")
                || effective.contains("弹幕") && effective.contains("评论") && effective.contains("分析")
                || (SPOKEN_REPORT.matcher(effective).find() || spokenFeedback && effective.contains("整理"))
                && !METRIC_ONLY.matcher(effective).find());
    }
}
