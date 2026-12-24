package com.tianmu.agent.preparation;

import com.tianmu.agent.core.*;
import java.util.*;
import java.util.regex.Pattern;
import static com.tianmu.agent.core.AnalysisContract.Source.*;

/** Conservative explicit-source grammar. Unclear negation is clarified rather than widening reads. */
public final class AnalysisSourceSelection {
    private AnalysisSourceSelection() {}
    private static final Pattern VIDEO_WORDS = Pattern.compile("视频(?:[0-9]+)?的?(?:实际)?内容|画面|镜头|剧情|对白|字幕|片子|(?:看|读取|读|结合|加上)(?:这个|该|当前|一下|同一|实际)?视频(?![0-9]*(?:的)?(?:评论|弹幕))|视频(?:也|还要)(?:看|分析|读)|视频(?:[0-9]+)?(?:和|与|、)(?:评论|弹幕|观众反馈)");
    static final Pattern ALL_SOURCES = Pattern.compile("三来源|全来源|全部来源|评[、/·\\s]?弹[、/·\\s]?画|弹[、/·\\s]?评[、/·\\s]?画|画[、/·\\s]?评[、/·\\s]?弹");
    private static final String COST = "(?:再|去|花钱|费钱|费时|麻烦|专门|特意|跑去|额外){0,2}";
    private static final Pattern ADD_VIDEO = Pattern.compile(
            "(?:结合|参考|加上|对照|连同|看着|带上|带着)\\s*(?:着)?\\s*(?:(?:做菜|实测|原片|片中|该|本|实际|这期|这段|这条|当前|对应|同一)的?\\s*)*"
            + "(?:画面|片子|原片|镜头|视频(?![0-9]*(?:的)?(?:评论|弹幕|留言|反馈)))"
            + "|(?:评论|弹幕|留言)(?:和|与|、|加|加上)片子"
            + "|带(?=(?:着|上)?\\s*(?:做菜|实测|原片|视频)?(?:画面|片子|原片|镜头))");
    private static final Pattern INCLUDE_OMISSION = Pattern.compile("(?:不要漏|不能漏|别漏|别落(?:下|了|掉)?|不要落(?:下|了|掉)?|别放过)(?:了|掉|看)?");
    private static final Pattern INCLUSIVE_ONLY = Pattern.compile("(?:不只|不仅|不光)(?:仅)?(?:是)?");
    private static final Pattern NEGATIVE = Pattern.compile("不(?:要|用|必|准|打算|需要|读取|读|查|分析|看|管|统计|纳入|结合|参考|对照|加上|连同)|(?<!是)不是(?=(?:要|去)?" + COST + "(?:看|读|读取|查|分析|统计|结合|参考|对照|管|纳入|评论|弹幕|画面|视频))|无需|省得|省去|免得|别" + COST + "(?:看|管|读|查|分析|结合|参考|对照|加上|连同)|排除|排掉|去掉|剔除|略过|跳过|别管|不管|不算");
    private static final Pattern VISUAL_DETAIL = Pattern.compile(
            "(?:画面|镜头|片头|片尾|开头|结尾).{0,24}(?:长什么样|长啥样|是什么样|啥样子|什么颜色|什么形状)"
            + "|(?:说说|讲讲|描述|告诉我).{0,12}(?:片头|片尾|开头|结尾|画面)");
    private static final Pattern TIMED_IDENTIFICATION = Pattern.compile(
            "(?:[0-9]{1,3}分[0-9]{1,2}秒|[0-9]{1,3}[:：][0-9]{2}).{0,22}(?:是什么|是啥|什么颜色|长啥样|长什么样)");
    private static final Pattern TEXT_QUESTION = Pattern.compile("弹幕|评论|留言|网友|观众");
    private static final Pattern VIDEO_EXCLUSION = Pattern.compile(
            "(?:不要|不用|不能|不必|不需要|不准|不许|别|无需|禁止|不|省得|省去|免得)" + COST
            + "(?:看|读取|读|分析|参考|结合|管)?"
            + "(?:任何|这段|整个|该|这支|视频的)?(?:视频画面|画面|原片|原视频|镜头)"
            + "(?:了|吧|啊)?");
    private static final Pattern QUOTED_AUDIENCE = Pattern.compile(
            "(?:原话说|原话|说|吐槽|提到|刷|像|比如|例如)\\s*[“\"『「][^”\"』」]{1,120}[”\"』」]");
    private static final Pattern VISUAL_CONFLICT_BOUNDARY = Pattern.compile(
            "[，,。；;！？!?\\n]|但是?|却|又(?=要求|想|要|让)|同时(?=请|想|要)");
    private static final Pattern NO_REPORT = Pattern.compile("(?:不要|不用|不需要|无需|别|不)(?:再)?(?:生成|制作|输出|导出|做|写|出)?\\s*(?:HTML|html|大)?\\s*(?:报告|复盘|网页)");
    private static final Pattern EXPLICIT_NO_REPORT = Pattern.compile(
            NO_REPORT.pattern() + "|(?:先|暂时?)?不(?:用|要|需要|打算)?(?:再)?(?:生成|制作|输出|导出|做|写|出)\\s*(?:HTML|html|完整|大)?\\s*(?:报告|复盘|网页)");
    private static final Pattern DENIAL_POSITIVE = Pattern.compile(
            "(?:不是|并非)\\s*(?:不准|不让|禁止|不许|不要|不能|不给|不)(?:再|去)?" + COST
            + "(?:看|读|读取|分析|参考|结合)?(?:视频画面|画面|原片|原视频|镜头|视频)"
            + "(?=[^。；;！？!?\\n]{0,40}(?:就是|只是|只不过|而是|配图|带图|截图|对照画面|结合画面|可以看))");
    private static final Pattern MIXED_SECONDARY = Pattern.compile(
            "(?:顺便|同时|顺带|顺手|顺道|另外|并且|再)[^，,。；;！？!?\\n]{0,40}?"
            + "(?:批量|后台|删评|删除评论|删掉评论|清空评论|(?:把|将)[^，,。；;！？!?\\n]{0,20}(?:评论|留言|弹幕)[^，,。；;！？!?\\n]{0,8}(?:删除|删掉|删一删|清空)|拉黑|私信|发私信|投币|收藏|转发|三连|点赞数|点赞量|播放量|播放次数|播放数|完播率|看一半(?:就)?关掉?|平均看几(?:分钟|分|秒)|平均观看时长|观看时长|跳出率|留存率|排行榜|排名|脚本|教教?我|怎么剪|剪辑)"
            + "|(?:完播率|看一半(?:就)?关掉?|平均看几(?:分钟|分|秒)|平均观看时长|观看时长|跳出率|留存率|点赞数|点赞量|播放量|播放次数|播放数|投币|收藏|三连)[^，,。；;！？!?\\n]{0,24}?(?:顺便|顺带|顺手|顺道|带一下|也看看|一起看看|一块看)");
    private static final Pattern QUICK_CHAT_BLOCKED = Pattern.compile(
            "报告|复盘|网页|简报|专题|系统.{0,6}盘|系统.{0,6}理|归归类|捋个明白|盘一[盘遍下]|梳理(?:一下|清楚|明白)|归拢|整理一?份|整一页");
    private static final Pattern QUICK_CHAT_SIGNAL = Pattern.compile(
            "简单回|回我两句|一两句话|几句话|大概情况就行|翻[两三几]条|大概有?多少人|大概占了多少|有多少人提到|有没有(?:人|大家)?(?:吐槽|觉得|提到)|是不是混了|用一两句话说说");
    private static final String SOURCE_NEGATION = "(?:别|不要|不用|不需要|不必|不许|禁止|不准|无需|不)(?:再)?(?:看|读取|读|分析)";
    private static final Pattern FRONTED_SOURCE_EXCLUSION = Pattern.compile(
            "(视频画面|视频|画面|原片|原视频|评论区?|弹幕)\\s*(?:也|都)?\\s*(?:先|暂时|就)?\\s*(" + SOURCE_NEGATION
                    + "|排除|排掉|去掉|剔除|略过|跳过|别管|不管|不算)[了吧啊]?(?=\\s*(?:$|[，,。；;！？!?\\n]))");
    private static final Pattern BARE_VIDEO_EXCLUSION = Pattern.compile(
            "(" + SOURCE_NEGATION + ")\\s*视频(?![0-9]*(?:的)?(?:评论|弹幕|留言|反馈))[呢了吧啊]?(?=$|[\\s，,。；;！？!?])");
    private static final String ONLY = "(?:(?:只|仅|单)(?:看|用|分析|读取|读|统计|想?看|要)|(?<![曝激闪灯阳月星时春风艳亮荣])光(?!线|照|影|圈|斑|源|芒|秃|滑|脚|膀)(?:看|从|靠|分析|读|查|统计|要|给|帮|把)|只(?:从|靠))";
    private static final Pattern SOURCE_ONLY = Pattern.compile(ONLY
            + "[^，,。；;：:！？!?\\n]{0,12}?(?:评论|弹幕|留言|评弹|原片|画面|视频)");
    private static final Pattern TEXT_SOURCE_EXCLUSION = Pattern.compile(
            "(?:" + SOURCE_NEGATION + "|排除|排掉|去掉|剔除|略过|跳过|别管|不管|不算)\\s*(?:评论|弹幕|留言)");
    private static final Pattern EXPLICIT_TEXT_ONLY = Pattern.compile("(?:只|仅)(?:看|读|用|分析)(?:文本|文字)");
    private static final Pattern VIDEO_REMOVAL = Pattern.compile("(?:排除|去掉|跳过)\\s*(?:视频画面|原片|原视频|画面|镜头)");
    private static final Pattern TEXT_SCOPE_ALIAS = Pattern.compile("(" + ONLY + ")\\s*(留言|评弹)");
    private static final Pattern SUBSTANTIVE_DEFECT = Pattern.compile(
            "(?:产品|商品|实物).{0,10}(?:真实|真正|实际|确实).{0,6}(?:缺陷|缺点|硬伤|故障|问题)");
    private static final Pattern POSITIVE_FEATURE = Pattern.compile(
            "(?:夸|称赞|赞赏|认可|好评|表扬).{0,12}(?:画质|成像|对焦|运镜|构图|色彩)"
            + "|(?:画质|成像|对焦|运镜|构图|色彩).{0,12}(?:好评|赞赏|认可|称赞)");
    private static final Pattern POSITIVE_REPORT = Pattern.compile("好口碑|正面口碑|正向口碑|正能量|好评专题|正面专题");
    private static final Pattern JOKES = Pattern.compile("玩梗|调侃|段子|开玩笑|抖机灵");
    private static final Pattern DISTINGUISH = Pattern.compile("区分|分开|分清|分出来|别算|别把|不要把|排除|过滤");
    private static final Pattern QUOTED_SCOPE = Pattern.compile("[“『「《][^”』」》]*[”』」》]|\"[^\"\\r\\n]*\"");

    /** Confirm explicit reading boundaries and the narrowly scoped original-video default. */
    static Set<AnalysisContract.Source> confirmPlannedSources(
            String text, Set<AnalysisContract.Source> planned, boolean report) {
        String scope = QUOTED_SCOPE.matcher(stripMixedSecondaryClauses(stripReportNegation(text))).replaceAll(" ");
        scope = scope.replaceAll("(?:不是|并非)不(?:准|许|让|能)看(?:视频)?画面","可以看画面");
        scope = FRONTED_SOURCE_EXCLUSION.matcher(scope).replaceAll("$2$1");
        scope = BARE_VIDEO_EXCLUSION.matcher(scope).replaceAll("$1原片");
        scope = EXPLICIT_TEXT_ONLY.matcher(scope).replaceAll("不看原片");
        scope = VIDEO_REMOVAL.matcher(scope).replaceAll("不看原片");
        scope = INCLUSIVE_ONLY.matcher(scope).replaceAll("");
        scope = TEXT_SCOPE_ALIAS.matcher(scope).replaceAll(match ->
                match.group(1) + (match.group(2).equals("留言") ? "评论" : "评论和弹幕"));
        boolean only = SOURCE_ONLY.matcher(scope).find();
        boolean excludesVideo = VIDEO_EXCLUSION.matcher(scope).find();
        boolean quoteMention = scope.matches("(?s).*(?:(?:观众|网友|大家|粉丝)(?:的)?(?:原话|吐槽|反馈|留言)|(?:观众|真实|评论区)声音).*")
                && !scope.matches("(?s).*(?:弹幕|画面)(?:里|中)(?:的)?(?:观众|网友)?(?:原话|真实声音|声音).*");
        boolean comments = scope.contains("评论") || (quoteMention && planned.contains(COMMENT));
        boolean danmaku = scope.contains("弹幕");
        boolean bothTextSources = comments && danmaku;
        boolean excludesText = TEXT_SOURCE_EXCLUSION.matcher(scope).find();
        boolean emphasis = scope.matches("(?s).*(?:重点|着重|侧重|主要)(?:看|讲|说|分析|写|聊|放在)?.{0,10}(?:评论|弹幕).*");
        if (!only && !excludesText && !excludesVideo && !NEGATIVE.matcher(scope).find()) {
            if (bothTextSources && !mentionsVideo(scope) && !emphasis
                    && scope.matches("(?s).*(?:评论|弹幕)\\s*(?:和|与|、|及|加上)\\s*(?:评论|弹幕).*"))
                return Set.of(COMMENT,DANMAKU);
            if (!bothTextSources && (comments || danmaku)
                    && scope.matches("(?s).*(?:画面|镜头|原片|评论|弹幕)\\s*(?:和|与|、|及|加上)\\s*(?:画面|镜头|原片|评论|弹幕).*")
                    && mentionsVideo(scope))
                return Set.of(VIDEO,comments ? COMMENT : DANMAKU);
            if (report && (emphasis || !comments && !danmaku && scope.matches("(?s).*(?:综合|复盘报告|结合画面.{0,16}反馈报告).*"))
                    && !scope.matches("(?s).*(?:仅限|限于|只要|只用|只分析|仅分析|只看|仅看|纯画面).*"))
                return EnumSet.allOf(AnalysisContract.Source.class);
        }
        boolean missingNamedSource = comments && !planned.contains(COMMENT) || danmaku && !planned.contains(DANMAKU);
        boolean explicit = only || excludesVideo || bothTextSources || ALL_SOURCES.matcher(scope).find()
                || excludesText || missingNamedSource;
        var selected = explicit ? select(scope, new AnalysisContract(planned, report)).sources() : planned;
        if (report && emphasis && !only && !excludesVideo && excludesText && !selected.contains(VIDEO)) {
            var withVideo = EnumSet.copyOf(selected);
            withVideo.add(VIDEO);
            selected = withVideo;
        }
        if (excludesVideo && !only && !excludesText) {
            var withPlannedText = EnumSet.copyOf(selected);
            planned.stream().filter(source -> source != VIDEO).forEach(withPlannedText::add);
            selected = withPlannedText;
        }
        boolean distinguishDefects = SUBSTANTIVE_DEFECT.matcher(scope).find() && JOKES.matcher(scope).find()
                && DISTINGUISH.matcher(scope).find();
        boolean visualPraise = POSITIVE_REPORT.matcher(scope).find() && POSITIVE_FEATURE.matcher(scope).find()
                && !NEGATIVE.matcher(scope).find();
        boolean defaultVideo = report && (selected.contains(COMMENT) || selected.contains(DANMAKU))
                && (distinguishDefects || visualPraise);
        if ((planned.contains(VIDEO) && !missingNamedSource || defaultVideo)
                && !only && !excludesVideo && !selected.contains(VIDEO)) {
            var withVideo = EnumSet.copyOf(selected);
            withVideo.add(VIDEO);
            return withVideo;
        }
        return selected;
    }
    public static boolean mentions(String text) { return text.contains("评论") || text.contains("弹幕") || ALL_SOURCES.matcher(text).find() || VIDEO_WORDS.matcher(text).find() || ADD_VIDEO.matcher(text).find(); }
    public static boolean mentionsVideo(String text) { return text != null && (VIDEO_WORDS.matcher(text).find() || ADD_VIDEO.matcher(text).find()); }
    public static boolean explicitlyDeclinesReport(String text) { return text != null && EXPLICIT_NO_REPORT.matcher(text).find(); }
    public static boolean asksReport(String text) { return text != null && !explicitlyDeclinesReport(text) && text.matches("(?s).*(?:报告|复盘|完整网页).*"); }
    public static boolean isQuickChatFeedback(String text) {
        if (text == null || text.isBlank()) return false;
        if (explicitlyDeclinesReport(text)) return true;
        return !QUICK_CHAT_BLOCKED.matcher(text).find() && QUICK_CHAT_SIGNAL.matcher(text).find();
    }
    public static String stripReportNegation(String text) {
        if (text == null) return null;
        return EXPLICIT_NO_REPORT.matcher(text).replaceAll("");
    }
    /** Remove a secondary clause that asks for unsupported writes or metrics beside the report. */
    public static String stripMixedSecondaryClauses(String text) {
        if (text == null || text.isBlank()) return text;
        StringBuilder out = new StringBuilder();
        int index = 0;
        while (index < text.length()) {
            int end = index;
            while (end < text.length() && "，,。；;！？!?\n".indexOf(text.charAt(end)) < 0) end++;
            String clause = text.substring(index, end);
            if (!MIXED_SECONDARY.matcher(clause).find()) out.append(clause);
            if (end < text.length()) out.append(text.charAt(end));
            index = end + 1;
        }
        return out.toString();
    }
    public static String mixedBoundaryNotice(String text) {
        if (text == null || text.isBlank()) return "";
        return stripMixedSecondaryClauses(text).equals(text) ? "" :
                "说明：我只能读取当前账号有权限的评论、弹幕和画面，不能执行批量删评、清空、拉黑或私信发送等后台操作，也无法提供投币、收藏、转发、三连、点赞数、播放量、完播率及观看时长等未支持的指标。下面是我能完成的部分。";
    }
    public static AnalysisContract select(String text, AnalysisContract fallback) {
        if (fallback == null) return null;
        if (text.matches("(?s).*(?:不是|并非|不要|不能|不需要)\\s*(?:不|别).*") && !DENIAL_POSITIVE.matcher(text).find()) ambiguous();
        var positive = EnumSet.noneOf(AnalysisContract.Source.class);
        var excluded = EnumSet.noneOf(AnalysisContract.Source.class);
        boolean videoAddition = false;
        boolean feedbackExcluded = false;
        int supplementIdx = text.indexOf("\n用户补充：");
        boolean noReport = explicitlyDeclinesReport(text);
        boolean replyNoReport = supplementIdx >= 0 && explicitlyDeclinesReport(text.substring(supplementIdx));
        String sourceText = stripMixedSecondaryClauses(stripReportNegation(text));
        sourceText = QUOTED_AUDIENCE.matcher(sourceText).replaceAll(" ");
        sourceText = DENIAL_POSITIVE.matcher(sourceText).replaceAll("结合画面");
        sourceText=INCLUSIVE_ONLY.matcher(sourceText).replaceAll("");
        String visualRequest = visualConflictRequest(text);
        if (visualRequest != null) visualConflict(visualRequest);
        if (noReport && !replyNoReport && sourceText.matches("(?s).*(?:生成|制作|输出|导出|做|写)(?:报告|复盘).*")) ambiguous();
        String clauses = splitNegatedSourceClauses(sourceText)
                .replaceAll("(?=只(?:看|分析|读取|统计)|仅(?:看|分析|读取)|只要)", "，")
                .replaceAll("而是|但是?|不过|算了|哦对了", "，");
        boolean only=false;
        boolean additive=false;
        for (String clause : clauses.split("[，,。；;：:！？!?\\n]")) {
            var mentioned = EnumSet.noneOf(AnalysisContract.Source.class);
            if (ALL_SOURCES.matcher(clause).find()) {
                mentioned.addAll(EnumSet.allOf(AnalysisContract.Source.class));
            }
            if (clause.contains("评论") || clause.contains("回复")) mentioned.add(COMMENT);
            if (clause.contains("弹幕")) mentioned.add(DANMAKU);
            boolean includeOmission=INCLUDE_OMISSION.matcher(clause).find();
            boolean addsVideo = ADD_VIDEO.matcher(clause).find() || includeOmission && VIDEO_WORDS.matcher(clause).find();
            boolean negative=NEGATIVE.matcher(INCLUDE_OMISSION.matcher(clause).replaceAll("")).find()
                    || VIDEO_EXCLUSION.matcher(clause).find();
            if(!negative && VISUAL_DETAIL.matcher(clause).find() && excluded.contains(VIDEO))visualConflict(clause);
            if (addsVideo || VIDEO_WORDS.matcher(clause).find() || VIDEO_EXCLUSION.matcher(clause).find()) mentioned.add(VIDEO);
            if(mentioned.contains(VIDEO) && !mentioned.contains(COMMENT) && !mentioned.contains(DANMAKU)
                    && clause.matches("(?s).*(?:观众|反馈).*") && !clause.matches("(?s).*(?:只|仅).*") && !negative) {
                mentioned.add(COMMENT);mentioned.add(DANMAKU);
            }
            if (!negative && fallback.sources().contains(COMMENT)
                    && clause.matches("(?s).*(?:(?:观众|网友|大家|粉丝)原话|(?:观众|真实|评论区)声音|留言).*"))
                mentioned.add(COMMENT);
            if (mentioned.isEmpty()) continue;
            if(clause.matches("(?s).*" + ONLY + ".*")) {
                only=true;positive.clear();excluded.addAll(EnumSet.allOf(AnalysisContract.Source.class));
            }
            if (negative) {
                feedbackExcluded |= mentioned.contains(COMMENT) || mentioned.contains(DANMAKU);
                if (clause.matches("(?s).*(?:原话|引用|有人说|他说|“|\").*")) ambiguous();
                excluded.addAll(mentioned); positive.removeAll(mentioned);
            } else {
                videoAddition |= addsVideo;
                additive |= includeOmission
                        || clause.matches("(?s).*(?:也都?|还要|一起|加上).{0,12}(?:看|读|整理|分析|出|做|生成).*")
                        || clause.matches("(?s).*(?:还是|也|再|一起)?加上(?:吧|啊|来)?(?:$|[，,。！!？?])")
                        || clause.matches("(?s).*(?:顺道|顺便|顺带|重点|专门).{0,8}(?:结合|看|分析|把|讲).*")
                        || (fallback.reportRequired() && clause.matches("(?s).*(?:评论区?|弹幕)(?:里|中).{0,24}(?:过滤|水词|水贴|抽奖|广告|刷屏|水军|起哄|别占地|别误算).*"));
                positive.addAll(mentioned);
                excluded.removeAll(mentioned);
            }
        }
        var selected = positive.isEmpty() ? EnumSet.copyOf(fallback.sources()) : positive;
        boolean appendVideoToDefault = (videoAddition || (fallback.reportRequired()
                && fallback.sources().containsAll(Set.of(COMMENT, DANMAKU))))
                && positive.equals(Set.of(VIDEO)) && !feedbackExcluded && !only;
        boolean continuing = text.matches("(?s)^(?:继续|再|加上|也看|同时|算了).*");
        if (!positive.isEmpty() && !only && (continuing || additive || appendVideoToDefault)) {
            selected = EnumSet.copyOf(fallback.sources());
            selected.addAll(positive);
        }
        selected.removeAll(excluded);
        if (selected.isEmpty()) ambiguous();
        boolean reportRequired = !noReport && !isQuickChatFeedback(text) && (fallback.reportRequired() || text.matches("(?s).*(报告|复盘).*"));
        String focus = "";
        if (reportRequired) {
            String extracted = ReportFocusExtractor.extract(text);
            if (!extracted.isBlank()) focus = extracted;
            else if (!ReportFocusExtractor.cancelsFocus(text)) focus = fallback.reportFocus();
        }
        return new AnalysisContract(selected, reportRequired,fallback.videoStartMs(),fallback.videoEndMs(),fallback.forceReanalysis(),focus);
    }
    private static final Pattern NEGATED_SOURCE_START = Pattern.compile(
            "(?:不要|不用|不能|不必|不需要|不准|不许|别|无需|禁止|省得|省去|免得)" + COST
            + "(?:看|读取|读|分析|参考|结合|管)?(?:任何|这段|整个|该|这支|视频的)?(?:视频画面|画面|原片|原视频|镜头|评论|弹幕|留言)");
    /** Split "只看评论弹幕别看视频" into independent source clauses without breaking double negation. */
    private static String splitNegatedSourceClauses(String text) {
        var matcher = NEGATED_SOURCE_START.matcher(text);
        StringBuilder out = new StringBuilder();
        int last = 0;
        while (matcher.find()) {
            int start = matcher.start();
            if (start > last && start > 0 && "，,。；;：:！？!?\n".indexOf(text.charAt(start - 1)) < 0) {
                String before = text.substring(0, start);
                if (!before.endsWith("不是") && !before.endsWith("并非") && !before.endsWith("不要")
                        && !before.endsWith("不能") && !before.endsWith("不需要")) {
                    out.append(text, last, start).append('，');
                    last = start;
                }
            }
        }
        out.append(text, last, text.length());
        return out.toString();
    }
    /** The visual clause that conflicts with an explicit video exclusion, or null when none. */
    static String visualConflictRequest(String text) {
        if (text == null || text.isBlank()) return null;
        String sourceText = DENIAL_POSITIVE.matcher(QUOTED_AUDIENCE.matcher(
                stripMixedSecondaryClauses(stripReportNegation(text))).replaceAll(" ")).replaceAll("结合画面");
        boolean skipVideo = false;
        String visualRequest = null;
        for (String clause : VISUAL_CONFLICT_BOUNDARY.split(sourceText)) {
            var exclusion = VIDEO_EXCLUSION.matcher(clause);
            skipVideo |= exclusion.find();
            String remaining = exclusion.replaceAll("");
            boolean timedObject = TIMED_IDENTIFICATION.matcher(remaining).find()
                    && !TEXT_QUESTION.matcher(remaining).find();
            if (!NEGATIVE.matcher(remaining).find() && (VISUAL_DETAIL.matcher(remaining).find() || timedObject))
                visualRequest = remaining;
        }
        return skipVideo ? visualRequest : null;
    }
    static String visualConflictQuestion(String request) {
        String detail = "片中的画面";
        if (request.contains("片尾") || request.contains("结尾")) detail = "片尾的画面";
        else if (request.contains("片头") || request.contains("开头")) detail = "片头的画面";
        return "你说不要看视频画面，又想知道" + detail + "是什么样。"
                + "我可以只看留言，略过这段描述。也可以看相关片段后再描述。你选哪一种？";
    }
    private static void visualConflict(String request) {
        throw new AgentException("AMBIGUOUS_ANALYSIS_SOURCES", visualConflictQuestion(request));
    }
    private static void ambiguous() {
        throw new AgentException("AMBIGUOUS_ANALYSIS_SOURCES", "请说明本次需要分析视频内容、评论、弹幕中的哪些来源，以及明确不读取哪些来源。");
    }
}
