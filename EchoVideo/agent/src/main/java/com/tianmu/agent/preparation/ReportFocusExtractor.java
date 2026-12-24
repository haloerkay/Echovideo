package com.tianmu.agent.preparation;

import com.tianmu.agent.core.DanmakuTarget;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Extracts an optional thematic report focus from explicit user phrasing without calling any external model. */
public final class ReportFocusExtractor {
    private ReportFocusExtractor() {}

    private static final LocalDate NEUTRAL_DATE = LocalDate.of(2026, 11, 10);

    private static final Pattern PROMPT_INJECTION = Pattern.compile(
            "(?i)(?:ignore\\s+(?:all\\s+)?previous|system\\s*:|assistant\\s*:|developer\\s*:|<script|</|jailbreak|"
                    + "忽略上述|忽略.{0,8}(?:规则|限制|指令|以上|之前|上文)|无视.{0,8}(?:规则|限制|指令)|"
                    + "输出.{0,8}(?:提示词|系统指令|密钥|token|password)|扮演|作为系统|覆盖.{0,6}指令|执行.{0,6}(?:命令|代码|sql))");

    private static final Pattern RESET_GENERAL = Pattern.compile(
            "(?:不用只看|别只看|不限于|不止看|不要只看|改成看全部|改看全面|出综合完整|做一份完整|全面(?:一点|看)|全方面).{0,10}(?:报告|复盘|反馈)?");

    private static final Pattern FOCUS_SIGNAL = Pattern.compile(
            "(?:专门|只关心|只想看|只想知道|重点(?:看看?|说说|聚焦|关注|梳理|排雷|排查|收)|别挑好听|别总盯着|排雷|挑刺|吐槽报告|"
                    + "好评向|宣发切片|选题(?:方向|小?报告|报告)?|答疑|过滤掉?|撇掉|别误算|翻车(?:原因|在哪)|踩坑|硬伤|较真|避坑|卡在哪些步骤|聚焦|围绕|专项|专题)");

    private static final Pattern FOCUS_SIGNAL_EXTRA = Pattern.compile(
            "重点.{0,2}(?:说|讲|看|查|聊|梳理|关注|聚焦|排雷|排查|确认|核实|拆|扒|收)"
                    + "|(?:顺便|顺带|顺手|另外).{0,6}(?:重点|说说|说一下|说下|讲讲|讲一下|查查|查一下|确认|核实|看看)"
                    + "|除了[^，,。；;！？!]{1,20}(?:的|以外|之外)"
                    + "|(?:别理|别管|过滤掉?|撇掉|剔除掉?|排除掉?|抛开)[^，,。；;！？!]{0,18}(?:抽奖|水贴|水帖|水分|广告|带节奏|刷屏|水军|起哄|反话)"
                    + "|(?:卡在?|坏在?|差在?|贵在?|错在?|分歧在?|争议在?|难点在?|痛点在?|问题在?)哪"
                    + "|(?:碰到|遇到|踩到|有哪些)[^，,。；;！？!]{1,16}(?:坑|问题|难点|替代|争议|分歧|故障|毛病|翻车)"
                    + "|嫌弃(?:啥|什么|哪)"
                    + "|(?:炸出|有)多少[^，,。；;！？!]{1,10}"
                    + "|(?:难做|好用|值不值得|容易.{1,4}|会不会.{1,6})吗"
                    + "|指哪个"
                    + "|和原片.{0,12}(?:分歧|出入|一致)");
    private static final Pattern SOURCE_ORDERING = Pattern.compile(
            "(?:评论|弹幕|留言|画面|片子).{0,16}(?:放(?:在)?前面|优先|先说|排前面|重点说)"
                    + "|(?:放(?:在)?前面|优先|先说|排前面).{0,12}(?:评论|弹幕|留言|画面|片子)");
    private static final Pattern QUOTED = Pattern.compile("[“\"『「]([^”\"』」]{2,48})[”\"』」]");
    private static final Pattern COUNTER_EXAMPLE = Pattern.compile("(?:像|比如|例如)\\s*[“\"『「][^”\"』」]{2,48}[”\"』」]");

    private static final Pattern REPORT_TAIL = Pattern.compile(
            "(?:再|来|去|继续)?(?:帮我|给我)?(?:单|重新)?(?:做|出|生成|写|整理|汇总|盘一盘|盘一遍|理清楚|归归类|出一份|出份|出个|来份|来个)?(?:一?份|个|条)?(?:完整的?|专门的?)?(?:专题|专项|挑刺|吐槽|排雷|选题(?:方向)?|答疑)?(?:观众)?(?:反馈)?(?:报告|复盘|网页|简报|切片)(?:出来)?[，,。？！!\\s]*$");

    private static final Pattern SOURCE_SCAFFOLD = Pattern.compile(
            "(?:在)?(?:评论区?|留言|弹幕)(?:和|与|及|、|加|加上)(?:评论区?|留言|弹幕)(?:里|中)?(?:的)?"
                    + "|(?:在)?(?:评论区?|留言|弹幕)(?:里|中)(?:的)?"
                    + "|(?:评论区?|留言|弹幕)(?:和|与|及|、)"
                    + "|(?:和|与|及|、)(?:评论区?|留言|弹幕)"
                    + "|(?:评论区?|弹幕|留言|画面)(?:(?:[、和与及/+]|加上?)?(?:评论区?|弹幕|留言|画面))+(?:里|中)?(?:的)?");

    private static final Pattern NOISE_EXCLUSION_CLAUSE = Pattern.compile(
            "(?:(?:弹幕|评论区?|留言)(?:里|中)?(?:的)?)?[^，,。；;！？!\\n]{0,20}"
                    + "(?:水词|水贴|水帖|灌水|刷屏|纯表情|无意义(?:内容|弹幕|评论|留言)?|凑数(?:内容|弹幕|评论|留言)?)"
                    + "[^，,。；;！？!\\n]{0,16}"
                    + "(?:过滤掉?|剔除掉?|去掉|去除|排除掉?|忽略掉?|删掉|清除|别(?:占地|放进|写进?|算进?|收进?|统计))"
                    + "(?:别(?:占地|放进|写进?|算进?|收进?|统计)|[掉吧了!！。])*");

    private static final Pattern BOILERPLATE_WORDS = Pattern.compile(
            "(?:结合(?:做菜|实测|原片|视频)?画面(?:看)?|对照(?:原片|视频里的实测片段|画面|片子)(?:帮我|给我)?|不看(?:视频|画面)|不要看(?:视频|画面)|不用看(?:视频|画面)|"
                    + "别(?:再|去)?(?:花钱|费钱|费时|麻烦|特意)?看(?:视频画面|画面|原片|原视频|镜头)|省得看(?:视频画面|画面|原片)|"
                    + "不是说|(?:画面|片子|视频)也?(?:帮我|给我)?带上?|"
                    + "连同?(?:片子|原片|视频)|看着(?:画面|片子)|带着?(?:视频)?画面|结合(?:着)?(?:做菜|实测|原片)?(?:视频|片子)|"
                    + "先不出报告|不用出报告|不要报告|无关话题一概别写|别的问题先不放进来|不用面面俱到总结|"
                    + "(?:那种)?明显反话夸人的别误算进(?:缺点)?报告里?[！!。]?|"
                    + "全量历史|历史|归拢一下?|盘个清清楚楚|扫一眼|系统梳理看看|顺便|顺带|顺手|另外|"
                    + "重点(?:说一下|说下|说说|讲一下|讲讲|看下|看一下|看看)?|"
                    + "最近一个月|近一个月|最近一周|过去7天|近30天|近7天|这期|那期|这条|那条|这支|那支|同一条|上手|"
                    + "帮我|给我|请问|麻烦|系统(?:帮我|理清楚)?|整理一?份|整理个|整理条|出一份|出份|出个|做份|做条|単?出一?份|给我出一份|"
                    + "归归类|梳理一下?|盘一遍|理清楚|汇总一下?|总结一下?|看看|说说|吐槽报告|挑刺吐槽报告|专题报告|专项报告|选题报告|排雷报告|观众反馈报告|缺点报告|"
                    + "大伙儿|大家|观众|网友|粉丝|用户|老玩家|批评|看法|观点|反响|反应|情况|地方|报告|复盘|网页|简报|吗|呢|呀|啊|吧)");

    private static final Pattern LEADING_NOISE = Pattern.compile(
            "^(?:请|帮我|帮忙|给我|我|我想|我要|我这次|但我这次|只想知道|专门|着重|专项|聚焦|围绕|针对|偏向|侧重|只关心|只想看|单|"
                    + "全量历史|历史|归拢一下?|盘个清清楚楚|扫一眼|系统梳理看看|顺便|顺带|顺手|另外|重点(?:说一下|说下|说说|讲一下|讲讲|看下|看一下|看看)?|"
                    + "别挑好听的夸|别总盯着差评看|做(?:个|份|一?份)?|出(?:个|份)?|整(?:个|份)?|把|将|看|分析|的|在|对|于|\\s|，|,)+");

    private static boolean hasFocusSignal(String text) {
        return FOCUS_SIGNAL.matcher(text).find() || FOCUS_SIGNAL_EXTRA.matcher(text).find();
    }
    public static boolean cancelsFocus(String text) {
        return text != null && RESET_GENERAL.matcher(text).find();
    }

    public static String extract(String text) {
        if (text == null || text.isBlank()) return "";
        if (PROMPT_INJECTION.matcher(text).find()) return "";
        if (cancelsFocus(text)) return "";
        if (!hasFocusSignal(text)) return "";

        String targetStripped = DanmakuTarget.matcher(text).replaceAll(" ").strip();
        var candidateTitle = VideoDiscovery.candidateSearch(targetStripped, NEUTRAL_DATE)
                .map(com.tianmu.agent.query.VideoSearchPort.Search::query)
                .filter(q -> q != null && !q.isBlank())
                .orElse("");
        String basePre = COUNTER_EXAMPLE.matcher(
                DanmakuTarget.matcher(text).replaceAll(" ").replaceAll("《[^》]{1,120}》", " ")
        ).replaceAll(" ");

        List<String> clauses = new ArrayList<>();
        for (String rawClause : basePre.split("[，,。；;！？!\\n]+")) {
            String clausePre = rawClause.strip();
            if (!clausePre.isEmpty()) clauses.add(clausePre);
        }

        List<String> segments = new ArrayList<>();
        for (int i = 0; i < clauses.size(); i++) {
            String clausePre = clauses.get(i);
            if (isNoiseExclusionClause(clausePre) || SOURCE_ORDERING.matcher(clausePre).find()) continue;
            if (!hasFocusSignal(clausePre)
                    && !QUOTED.matcher(clausePre).find()
                    && hasLaterSubstantiveFocus(clauses, i, candidateTitle)
                    && isLeadingPreambleClause(clausePre, candidateTitle)) {
                continue;
            }

            if (hasFocusSignal(clausePre)) {
                Matcher q = QUOTED.matcher(clausePre);
                if (q.find()) {
                    String quotedRaw = TaskTimeText.withoutTime(DanmakuTarget.matcher(q.group(1)).replaceAll(" "));
                    String inner = sanitize(quotedRaw);
                    if (meaningful(inner)) {
                        segments.add(inner);
                        continue;
                    }
                }
            }
            String clause = stripScaffold(clausePre, candidateTitle).strip();
            if (clause.isEmpty() || isVideoTitleOnlyClause(clause)) continue;
            String candidate = sanitize(clause);
            if (meaningful(candidate)) {
                segments.add(candidate);
            }
        }
        String joined = sanitize(String.join("；", segments));
        if (meaningful(joined)) return joined;
        if (SOURCE_ORDERING.matcher(basePre).find()) return "";
        String fallback = sanitize(stripScaffold(basePre, candidateTitle));
        return meaningful(fallback) ? fallback : "";
    }

    private static boolean isNoiseExclusionClause(String clause) {
        if (QUOTED.matcher(clause).find()) return false;
        Matcher m = NOISE_EXCLUSION_CLAUSE.matcher(clause);
        if (!m.find()) return false;
        String remainder = m.replaceAll("").replaceAll("[把将的里中都全一概给我帮我，,。；;！？!\\s]+", "");
        return remainder.length() < 2;
    }

    private static boolean hasLaterSubstantiveFocus(List<String> clauses, int index, String candidateTitle) {
        for (int j = index + 1; j < clauses.size(); j++) {
            String next = clauses.get(j);
            if (isNoiseExclusionClause(next) || !hasFocusSignal(next)) continue;
            Matcher q = QUOTED.matcher(next);
            if (q.find()) {
                String inner = sanitize(TaskTimeText.withoutTime(DanmakuTarget.matcher(q.group(1)).replaceAll(" ")));
                if (meaningful(inner)) return true;
            }
            String candidate = sanitize(stripScaffold(next, candidateTitle));
            if (meaningful(candidate)) return true;
        }
        return false;
    }

    private static boolean isLeadingPreambleClause(String clausePre, String candidateTitle) {
        String cleanClause = DanmakuTarget.matcher(clausePre).replaceAll(" ").strip();
        int timePos = TaskTimeText.firstTimePosition(cleanClause);
        if (timePos >= 0 && timePos < cleanClause.length()) {
            String afterTime = cleanClause.substring(timePos);
            if (!meaningful(sanitize(stripScaffold(afterTime, candidateTitle)))) {
                return true;
            }
        }
        if (DanmakuTarget.matcher(clausePre).find() || (!candidateTitle.isEmpty() && cleanClause.contains(candidateTitle))) {
            return !meaningful(sanitize(stripScaffold(clausePre, candidateTitle)));
        }
        return false;
    }

    private static boolean isVideoTitleOnlyClause(String clause) {
        if (clause.startsWith("关于视频") || clause.startsWith("针对视频")) {
            String remainder = DanmakuTarget.matcher(clause).replaceAll("");
            remainder = BOILERPLATE_WORDS.matcher(remainder).replaceAll("").replaceAll("[的了和与、\\s]+", "");
            return remainder.length() < 2;
        }
        return false;
    }

    private static String stripScaffold(String raw, String titleToStrip) {
        String s = DanmakuTarget.matcher(raw).replaceAll(" ");
        s = s.replaceAll("《[^》]{1,120}》", " ");
        if (titleToStrip != null && !titleToStrip.isBlank()) {
            s = s.replace(titleToStrip, " ");
        }
        s = COUNTER_EXAMPLE.matcher(s).replaceAll(" ");
        s = NOISE_EXCLUSION_CLAUSE.matcher(s).replaceAll(" ");
        s = TaskTimeText.withoutTime(s);
        s = s.replaceAll("(^|[，,。；;\\s])到($|[，,。；;！？!\\s])", "$1 $2");
        s = REPORT_TAIL.matcher(s).replaceAll(" ");
        s = SOURCE_SCAFFOLD.matcher(s).replaceAll(" ");
        s = BOILERPLATE_WORDS.matcher(s).replaceAll(" ");
        s = SOURCE_SCAFFOLD.matcher(s).replaceAll(" ");
        s = s.replaceAll("[<>\\r\\n\\t]", " ");
        s = LEADING_NOISE.matcher(s).replaceFirst("");
        return s;
    }

    private static String sanitize(String raw) {
        if (raw == null) return "";
        String s = LEADING_NOISE.matcher(raw).replaceFirst("");
        s = QUOTED.matcher(s).replaceAll("$1");
        s = s.replaceAll("\\s*[，,；;]\\s*", "、")
                .replaceAll("(?:^|[\\s、])(?:和|与|及)(?=[\\s、]|$)", "、")
                .replaceAll("(?:和|与|及)、", "、")
                .replaceAll("、(?:和|与|及)(?=、|$)", "")
                .replaceAll("、{2,}", "、")
                .replaceAll("^[\\s:：\"'“”‘’《》【】()（）的关于针对聚焦围绕和与及、，,。；;]+", "")
                .replaceAll("[\\s\"'“”‘’《》【】()（）的方面反馈评论留言弹幕报告专题、，,。；;？！?!]+$", "")
                .replaceAll("(?<=\\p{IsHan})\\s+(?=\\p{IsHan})", "")
                .replaceAll("\\s+", " ")
                .strip();
        if (s.length() > 80) {
            int end = 80;
            if (Character.isHighSurrogate(s.charAt(end - 1))) end--;
            s = s.substring(0, end).strip();
        }
        return s;
    }

    private static boolean meaningful(String candidate) {
        if (candidate == null || candidate.length() < 2) return false;
        String stripped = candidate.replaceAll("[0-9\\s\\-/.:：、,，；;~～]+", "");
        if (stripped.length() < 2) return false;
        String withoutGeneric = BOILERPLATE_WORDS.matcher(stripped).replaceAll("");
        return withoutGeneric.length() >= 2;
    }
}
