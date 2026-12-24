package com.tianmu.agent.preparation;

import java.time.DayOfWeek;
import java.time.LocalDate;
import java.time.MonthDay;
import java.time.DateTimeException;
import java.time.temporal.TemporalAdjusters;
import java.util.OptionalInt;
import java.util.regex.Pattern;

/** Bounded date spelling support; an unparsed explicit date must never mean an absent date. */
public final class TaskTimeText {
    private TaskTimeText() {}
    public static final String REPORT_TIME_GUIDANCE =
            "你选的时间超出了可查询范围。请选择最近 30 天内已结束的时段，例如过去 7 天；也可以不指定日期，查看这条视频全部已保留的留言。";
    public static final String VAGUE_REPORT_TIME_GUIDANCE =
            "你想看哪段时间的反馈？可以说最近 7 天、最近 30 天、全部，或者告诉我开始和结束日期。";
    public static final String REVERSED_REPORT_TIME_GUIDANCE =
            "结束日期不能早于开始日期，请调整后重新发送。";
    public static final String UNPARSED_REPORT_TIME_GUIDANCE =
            "请提供明确有效的完整日期或起止时间，例如2026-10-26；未能识别的时间不能按全量查询。";
    public static final String THIS_WEEK_EMPTY_GUIDANCE =
            "本周还没有已结束的完整自然日，请选择最近 7 天或指定已结束的起止日期。";
    public static final String CONFLICTING_REPORT_TIME_GUIDANCE =
            "你同时提到了不限时间或冲突的时间范围，请明确只按其中一个时间范围生成报告。";
    static boolean isAlwaysForwardedGuidance(String message) {
        return REPORT_TIME_GUIDANCE.equals(message)
                || VAGUE_REPORT_TIME_GUIDANCE.equals(message)
                || REVERSED_REPORT_TIME_GUIDANCE.equals(message)
                || THIS_WEEK_EMPTY_GUIDANCE.equals(message)
                || CONFLICTING_REPORT_TIME_GUIDANCE.equals(message);
    }
    private static final Pattern CHINESE_DATE = Pattern.compile("(?<!\\d)(\\d{4})\\s*年\\s*(\\d{1,2})\\s*月\\s*(\\d{1,2})\\s*[日号](?!\\d)");
    private static final Pattern ISO_DATE = Pattern.compile("(?<!\\d)\\d{4}-\\d{2}-\\d{2}(?!\\d)");
    private static final String SHORT_DAY = "(?:(?<!\\d)(\\d{1,2})\\s*月\\s*(\\d{1,2})\\s*[日号]|(?<![\\d./\\-])(\\d{1,2})-(\\d{2})(?![\\d./\\-]))";
    private static final String SHORT_DAY_OPT = "(?:(?<!\\d)(\\d{1,2})\\s*月\\s*(\\d{1,2})\\s*[日号]?|(?<![\\d./\\-])(\\d{1,2})-(\\d{2})(?![\\d./\\-]))";
    /** Spoken ranges may use a single dash; dash dates keep a stricter boundary to avoid slicing dot/slash dates. */
    private static final String RANGE = "\\s*(?:到|至|~|～|〜|—|--|-)\\s*";
    private static final String CN_NUM = "零〇一二两三四五六七八九十";
    private static final Pattern CHINESE_MONTH_DAY_RANGE = Pattern.compile(
            "(?<![\\d零〇一二两三四五六七八九十年])([" + CN_NUM + "]{1,3})\\s*月\\s*([" + CN_NUM + "]{1,3})\\s*[日号]"
            + "\\s*(?:到|至|~|～|〜|—|--|-)\\s*"
            + "(?:([" + CN_NUM + "]{1,3})\\s*月\\s*)?([" + CN_NUM + "]{1,3})\\s*[日号]");
    private static final Pattern CHINESE_MONTH_DAY = Pattern.compile(
            "(?<![\\d零〇一二两三四五六七八九十年])([" + CN_NUM + "]{1,3})\\s*月\\s*([" + CN_NUM + "]{1,3})\\s*[日号]");
    private static final Pattern SHORT_CN_RANGE = Pattern.compile("(?<!\\d)(\\d{1,2})\\s*月\\s*(\\d{1,2})\\s*[日号]?(" + RANGE + ")(\\d{1,2})\\s*月\\s*(\\d{1,2})\\s*[日号]?(?!\\d)");
    private static final Pattern SHORT_RANGE_DAY = Pattern.compile(SHORT_DAY_OPT + "(" + RANGE + ")(\\d{1,2})\\s*[日号]");
    private static final Pattern SHORT_DOT_RANGE = Pattern.compile("(?<![\\d./\\-])(\\d{1,2})\\.(\\d{1,2})(?![\\d./])(" + RANGE + ")(\\d{1,2})\\.(\\d{1,2})(?![\\d./\\-%元分秒倍寸万亿a-zA-Z])");
    private static final Pattern SHORT_SLASH = Pattern.compile("(?<![\\d./\\-a-zA-Z])(\\d{1,2})/(\\d{1,2})(?![\\d./\\-])");
    private static final Pattern SHORT_DATE = Pattern.compile(SHORT_DAY);
    private static final Pattern ALL_TIME = Pattern.compile("全部|全量|不限时间|不限日子|不限日期|不限天数|不限制(?:天数|日期|时间|日子)|全周期");
    private static final Pattern VAGUE_REPORT_TIME = Pattern.compile("前一?阵子|(?:前|前一|这|近)段时间|前些天|早些时候|最近|近期|近来|这几天|这些天");
    private static final Pattern VAGUE_PUBLICATION_WINDOW = Pattern.compile(
            "(?:刚(?:刚)?(?:发(?:布|出(?:来)?)?|上线|上传|投稿)|(?:发布|发出(?:来)?|上线|上传|投稿)(?:后|之后|以后|以来)?)"
                    + "[的\\s]*(?:那(?:几天|段时间|会儿?|阵(?:子)?|个时候)|头几天|前几天|起初|最初几天|早期)");

    public static boolean hasVaguePublicationWindow(String text) {
        return VAGUE_PUBLICATION_WINDOW.matcher(text).find();
    }
    private static final String WEEK_PREFIX = "(?:这礼拜|本礼拜|本周|这周)";
    private static final String WEEKDAY_CHAR = "[一二三四五六日天]";
    private static final String MEASURE_FOLLOW = "[个条次份篇期支遍点分秒位名类项种组批版段句则百千万亿十两]";
    private static final Pattern THIS_WEEK_DAY = Pattern.compile(
            WEEK_PREFIX + "\\s*(?:(?:周|星期|礼拜)\\s*)?(" + WEEKDAY_CHAR + ")(?!\\s*(?:[一二三四五六日天末]|" + MEASURE_FOLLOW + "))");
    private static final Pattern THIS_WEEK_WEEKEND = Pattern.compile(WEEK_PREFIX + "\\s*末");
    private static final Pattern THIS_WEEK = Pattern.compile(
            WEEK_PREFIX + "(?!\\s*(?:(?:周|星期|礼拜)\\s*[一二三四五六日天1-7]|末|[1-7](?!\\d|\\s*" + MEASURE_FOLLOW + ")|" + WEEKDAY_CHAR + "(?!\\s*" + MEASURE_FOLLOW + ")))");
    private static final Pattern UNPARSED_WEEK_REF = Pattern.compile(
            "(?:这|本|下)(?:周|礼拜)|(?:这|本|上|下)(?:周|礼拜)末|(?:周|星期|礼拜)[一二三四五六日天]");
    private static final Pattern UNTIL_NOW = Pattern.compile("(?:(?:从|自)\\s*)?(\\d{4}-\\d{2}-\\d{2})\\s*(?:(?:到|至)\\s*(?:现在|目前|如今|至今)|至今|以来)");
    private static final Pattern UNPARSED_SPOKEN_TIME = Pattern.compile("(?:刚发视频)?头[0-9〇零一二两三四五六七八九十]{1,2}天|(?:从\\s*)?上个月?底|(?:从\\s*)?\\d{1,2}月初|(?:从\\s*)?上(?:周|礼拜)[一二三四五六日天]?");
    private static final String AMOUNT = "[0-9]+|[一二两三四五六七八九十]{1,3}";
    private static final Pattern PUBLICATION_DAYS = Pattern.compile(
            "(?:刚刚?)?(?:发(?:布|出(?:来)?)?|上线|上传|投稿)(?:视频)?(?:之后|以后|后|起)?[的\\s]*"
                    + "(?:头|最初|前|首)\\s*(" + AMOUNT + ")\\s*天");

    public static OptionalInt publicationDays(String text) {
        var match = PUBLICATION_DAYS.matcher(text);
        if (!match.find()) return OptionalInt.empty();
        int days = number(match.group(1));
        if (days < 1 || days > 30 || match.find())
            throw new IllegalArgumentException("Expected one publication window of 1 to 30 days");
        return OptionalInt.of(days);
    }

    static String withoutPublicationDays(String text) {
        return PUBLICATION_DAYS.matcher(text).replaceAll(" ");
    }
    private static final Pattern METRIC_RECENT_DAYS = Pattern.compile("(?:过去|最近|近)\\s*(?:([0-9]+|七)\\s*天|([0-9]+|一|两)\\s*周|半\\s*个\\s*月)");
    private static final Pattern RECENT_DAYS = Pattern.compile("(?:过去|最近|近)\\s*(?:这\\s*)?"
            + "(?:(" + AMOUNT + ")\\s*天|(" + AMOUNT + ")\\s*周|(半|一)\\s*个?\\s*月)"
            + "|(?<![之以此布目当先发播])前\\s*(" + AMOUNT + ")\\s*天");
    private static final String NEGATED_TIME_PREFIX = "(?:先)?(?:不看|不要看?|不用看?|别看|别管|不算|不是|改成不要|取消|去掉|抛开|撇开)\\s*(?:原本的?|原来的?|刚才的?|之前的?|上面的?|那个|这)?\\s*";
    private static final String NEGATED_DATE_TOKEN = "(?:\\d{4}\\s*(?:[-/.]|年)\\s*)?\\d{1,2}\\s*(?:[-/.]|月)\\s*\\d{1,2}\\s*[日号]?";
    private static final Pattern NEGATED_TIME_CLAUSE = Pattern.compile(
            NEGATED_TIME_PREFIX + "(?:"
                    + RECENT_DAYS.pattern()
                    + "|这\\s*(?:" + AMOUNT + ")\\s*天"
                    + "|" + ALL_TIME.pattern()
                    + "|" + THIS_WEEK_DAY.pattern()
                    + "|" + THIS_WEEK_WEEKEND.pattern()
                    + "|" + THIS_WEEK.pattern()
                    + "|昨天"
                    + "|" + NEGATED_DATE_TOKEN + "(?:" + RANGE + NEGATED_DATE_TOKEN + ")?"
                    + ")\\s*了?");
    /** Remove an explicitly negated old time clause only when another valid time range remains. */
    public static String stripNegatedTimeClauses(String text) {
        if (text == null || text.isBlank()) return text;
        String stripped = NEGATED_TIME_CLAUSE.matcher(text).replaceAll("");
        if (!stripped.equals(text) && (hasTime(stripped) || hasTimeSpanAllTime(stripped))) {
            return stripped;
        }
        return text;
    }
    public static boolean hasAllTime(String text) {
        return text != null && hasTimeSpanAllTime(stripNegatedTimeClauses(text));
    }
    /**
     * A bare "全部" can also count data sources ("评论弹幕画面全部一起带着"). Only treat it as a
     * collection window when it is not immediately followed by a source/grouping continuation.
     */
    private static boolean hasTimeSpanAllTime(String text) {
        if (text == null) return false;
        if (Pattern.compile("全量|全周期|不限(?:制)?(?:天数|日期|时间|日子)|全部(?:历史|时期|时间|周期|过程|范围)").matcher(text).find())
            return true;
        var matcher = Pattern.compile("全部").matcher(text);
        while (matcher.find()) {
            String rest = text.substring(matcher.end());
            if (rest.matches("^\\s*(?:一起|都|也|还|和|与|及|、|带上|带着|看|看看|画面|片子|视频|评论|弹幕|留言|数据|来源|内容|人).*"))
                continue;
            return true;
        }
        return false;
    }
    /** Bounded collection policy: relative ranges never exceed the existing 30-day query contract. */
    public static boolean currentWeek(String text) {
        if (text == null) return false;
        String cleaned = withoutQuotedText(stripNegatedTimeClauses(text));
        var week = THIS_WEEK.matcher(cleaned);
        if (!week.find()) return false;
        String rest=week.replaceFirst(" ");
        return !hasFeedbackDate(rest) && !hasAllTime(rest) && !UNPARSED.matcher(rest).find()
                && !rest.matches("(?s).*\\d{1,2}:\\d{2}.*");
    }

    /** Resolve an unambiguous single completed weekday in the current ISO week before businessDate. */
    public static java.util.Optional<LocalDate> currentWeekDay(String text, LocalDate businessDate) {
        if (text == null || businessDate == null) return java.util.Optional.empty();
        String cleaned = withoutQuotedText(stripNegatedTimeClauses(text));
        var matches = THIS_WEEK_DAY.matcher(cleaned).results().toList();
        if (matches.size() != 1) return java.util.Optional.empty();
        String rest = THIS_WEEK_DAY.matcher(cleaned).replaceFirst(" ");
        if (hasFeedbackDate(rest) || hasAllTime(rest) || UNPARSED.matcher(rest).find()
                || rest.matches("(?s).*(?:\\d{1,2}:\\d{2}|\\d{1,2}点).*")) return java.util.Optional.empty();
        LocalDate target = resolveCurrentWeekDay(matches.get(0).group(1), businessDate);
        return target.isBefore(businessDate) ? java.util.Optional.of(target) : java.util.Optional.empty();
    }

    public static String replaceCurrentWeekDays(String text, LocalDate businessDate) {
        if (text == null || businessDate == null) return text;
        return THIS_WEEK_DAY.matcher(text).replaceAll(match -> {
            LocalDate target = resolveCurrentWeekDay(match.group(1), businessDate);
            if (target.isAfter(businessDate)) throw new IllegalArgumentException(REPORT_TIME_GUIDANCE);
            return target.equals(businessDate) ? " 今天 " : " " + target + " ";
        });
    }

    private static LocalDate resolveCurrentWeekDay(String weekday, LocalDate businessDate) {
        int dayIndex = "一二三四五六日天".indexOf(weekday.charAt(0));
        LocalDate monday = businessDate.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY));
        return monday.plusDays(Math.min(dayIndex, 6));
    }

    public static boolean hasUnparsedWeekExpression(String text) {
        return text != null && UNPARSED_WEEK_REF.matcher(text).find();
    }

    public static boolean completeSevenDays(String text) {
        var match = RECENT_DAYS.matcher(withoutQuotedText(stripNegatedTimeClauses(text)));
        return match.find() && match.group().endsWith("天") && ("7".equals(match.group(1)) || "七".equals(match.group(1)));
    }

    public static OptionalInt recentDays(String text) {
        text = stripNegatedTimeClauses(text);
        var matches=RECENT_DAYS.matcher(text).results().toList();
        if(matches.isEmpty())return OptionalInt.empty();
        if(matches.size()!=1)throw new IllegalArgumentException("请只提供一个明确的相对时间范围。");
        int days;
        var match = matches.get(0);
        try {
            if (match.group(3) != null) days = "半".equals(match.group(3)) ? 15 : 30;
            else if (match.group(1) != null) days = number(match.group(1));
            else if (match.group(4) != null) days = number(match.group(4));
            else days = Math.multiplyExact(number(match.group(2)),7);
        } catch (NumberFormatException | ArithmeticException tooLong) {
            throw new IllegalArgumentException(REPORT_TIME_GUIDANCE);
        }
        if(days<1 || days>30)throw new IllegalArgumentException(REPORT_TIME_GUIDANCE);
        return OptionalInt.of(days);
    }
    private static final Pattern QUOTED_TEXT = Pattern.compile("“[^”]*”|「[^」]*」|『[^』]*』|《[^》]*》|\"[^\"\\r\\n]*\"");
    static String withoutQuotedText(String text) {
        return QUOTED_TEXT.matcher(text).replaceAll(" ");
    }

    /** Optional planner hint only. The final proposal must still pass the full calendar validation. */
    public static OptionalInt rollingFeedbackDays(String query) {
        String text = withoutQuotedText(query);
        var match = RECENT_DAYS.matcher(text);
        if (!match.find() || match.group().startsWith("前") || PUBLICATION_DAYS.matcher(text).find()
                || hasAllTime(text) || text.matches("(?s).*(?:过去|最近|近).{1,8}(?:发布|投稿|上传|发的|上线).*"))
            return OptionalInt.empty();
        String rest = match.replaceFirst(" ");
        if (hasTime(rest) || UNPARSED.matcher(rest).find()) return OptionalInt.empty();
        try {
            return recentDays(text);
        } catch (IllegalArgumentException invalid) {
            return OptionalInt.empty();
        }
    }

    private static int number(String value) {
        if(Character.isDigit(value.charAt(0)))return Integer.parseInt(value);
        String digits="零一二三四五六七八九";
        value=value.replace('两','二');
        int ten=value.indexOf('十');
        if(value.length()==1 && ten<0)return digits.indexOf(value.charAt(0));
        if(ten<0 || ten>1 || value.length()-ten>2 || value.lastIndexOf('十')!=ten)throw new NumberFormatException();
        return 10*(ten==0?1:digits.indexOf(value.charAt(0)))+(ten==value.length()-1?0:digits.indexOf(value.charAt(ten+1)));
    }
    /** Remove superseded time text only when a clarification explicitly supplies a new time. */
    public static String withoutTime(String text) {
        text=text.replaceAll("(?:从\\s*|自\\s*)?(?:\\d{4}\\s*年\\s*\\d{1,2}\\s*月\\s*\\d{1,2}\\s*[日号]|\\d{4}-\\d{2}-\\d{2})(?:[ T]\\d{1,2}:\\d{2}(?::\\d{2})?)?(?:\\s*(?:到|至|~|～|—|--|-)\\s*|\\s*(?:以来|至今))?", "");
        text=CHINESE_MONTH_DAY_RANGE.matcher(text).replaceAll("");
        text=CHINESE_MONTH_DAY.matcher(text).replaceAll("");
        text=SHORT_DOT_RANGE.matcher(text).replaceAll("");
        text=SHORT_SLASH.matcher(text).replaceAll("");
        text=SHORT_CN_RANGE.matcher(text).replaceAll("");
        text=SHORT_RANGE_DAY.matcher(text).replaceAll("");
        text=SHORT_DATE.matcher(text).replaceAll("");
        text=RECENT_DAYS.matcher(text).replaceAll("");
        text=THIS_WEEK_DAY.matcher(text).replaceAll("");
        text=THIS_WEEK_WEEKEND.matcher(text).replaceAll("");
        text=THIS_WEEK.matcher(text).replaceAll("");
        text=UNPARSED_SPOKEN_TIME.matcher(text).replaceAll("");
        return VAGUE_REPORT_TIME.matcher(text).replaceAll("").replaceAll("昨天|今天|前天|明天|后天|上周|上礼拜|上月|本月|全部|全量|全周期|不限(?:制)?(?:时间|日子|日期|天数)|为止", "");
    }
    public static boolean hasTime(String text) {
        return hasFeedbackDate(text) || Pattern.compile("\\d{1,2}:\\d{2}|\\d{1,2}点").matcher(text).find()
                || hasTimeSpanAllTime(text);
    }
    static boolean hasFeedbackDate(String text) {
        return ISO_DATE.matcher(text).find() || CHINESE_DATE.matcher(text).find() || CHINESE_MONTH_DAY_RANGE.matcher(text).find()
                || CHINESE_MONTH_DAY.matcher(text).find() || SHORT_DATE.matcher(text).find()
                || SHORT_CN_RANGE.matcher(text).find() || SHORT_DOT_RANGE.matcher(text).find() || SHORT_SLASH.matcher(text).find()
                || RECENT_DAYS.matcher(text).find() || THIS_WEEK_DAY.matcher(text).find()
                || THIS_WEEK_WEEKEND.matcher(text).find() || THIS_WEEK.matcher(text).find()
                || text.contains("昨天");
    }
    static int firstTimePosition(String text) {
        int first=text.length();
        for (var pattern : java.util.List.of(ISO_DATE, CHINESE_DATE, CHINESE_MONTH_DAY_RANGE, CHINESE_MONTH_DAY, SHORT_DOT_RANGE, SHORT_SLASH, SHORT_CN_RANGE, SHORT_DATE, RECENT_DAYS, THIS_WEEK_DAY, THIS_WEEK_WEEKEND, THIS_WEEK, UNPARSED_SPOKEN_TIME, VAGUE_REPORT_TIME, ALL_TIME)) {
            var matcher=pattern.matcher(text);
            if(matcher.find())first=Math.min(first,matcher.start());
        }
        return first;
    }
    private static final Pattern UNPARSED = Pattern.compile(
            "[0-9〇零一二两三四五六七八九十]{1,4}\\s*年|[0-9〇零一二两三四五六七八九十]{1,2}\\s*月|[0-9〇零一二两三四五六七八九十]{1,2}\\s*[日号]"
            + "|(?<!\\d)\\d{4}\\s*[-/.]\\s*\\d{1,2}|(?<!\\d)\\d{1,2}/\\d{1,2}(?!\\d)"
            + "|去年|今年|前年|明年|昨日|今日|昨晚|昨夜|今早|今晚|今天|前天|明天|后天|上个?月|下个?月|本月|这个月|这周|上周|下周|本周|这礼拜|上礼拜|本礼拜|下礼拜|(?:这|本|上|下)(?:周|礼拜)末|头[0-9〇零一二两三四五六七八九十]{1,2}天|月初|月底|上个月?底|上午|下午|晚上|早上|凌晨|中午|傍晚"
            + "|(?:周|星期|礼拜)[一二三四五六日天]|" + RECENT_DAYS.pattern());

    public static String normalize(String text) {
        return normalize(text,null);
    }
    public static String normalize(String text,LocalDate businessDate) {
        text = stripNegatedTimeClauses(text);
        var dates=CHINESE_DATE.matcher(text);
        String normalized=dates.replaceAll(match -> LocalDate.of(Integer.parseInt(match.group(1)),
                Integer.parseInt(match.group(2)),Integer.parseInt(match.group(3))).toString());
        if(businessDate!=null){
            try {
                normalized=CHINESE_MONTH_DAY_RANGE.matcher(normalized).replaceAll(m->{
                    int month=number(m.group(1)),day=number(m.group(2));
                    int endMonth=m.group(3)==null?month:number(m.group(3)),endDay=number(m.group(4));
                    if(month<1 || month>12 || endMonth<1 || endMonth>12 || day<1 || endDay<1
                            || day>java.time.Month.of(month).maxLength() || endDay>java.time.Month.of(endMonth).maxLength())
                        throw new IllegalArgumentException("请重新确认日期，填写有效的开始和结束日期。");
                    return month+"月"+day+"日到"+endMonth+"月"+endDay+"日";
                });
                normalized=CHINESE_MONTH_DAY.matcher(normalized).replaceAll(m->{
                    int month=number(m.group(1)),day=number(m.group(2));
                    if(month<1 || month>12 || day<1 || day>java.time.Month.of(month).maxLength())
                        throw new IllegalArgumentException("请重新确认日期，填写有效的开始和结束日期。");
                    return month+"月"+day+"日";
                });
                normalized=SHORT_DOT_RANGE.matcher(normalized).replaceAll(m->{
                    var d1=MonthDay.of(Integer.parseInt(m.group(1)),Integer.parseInt(m.group(2)));
                    var d2=MonthDay.of(Integer.parseInt(m.group(4)),Integer.parseInt(m.group(5)));
                    return d1.getMonthValue()+"月"+d1.getDayOfMonth()+"日到"+d2.getMonthValue()+"月"+d2.getDayOfMonth()+"日";
                });
                normalized=SHORT_SLASH.matcher(normalized).replaceAll(m->{
                    var d=MonthDay.of(Integer.parseInt(m.group(1)),Integer.parseInt(m.group(2)));
                    return d.getMonthValue()+"月"+d.getDayOfMonth()+"日";
                });
                normalized=SHORT_CN_RANGE.matcher(normalized).replaceAll(m->{
                    var d1=MonthDay.of(Integer.parseInt(m.group(1)),Integer.parseInt(m.group(2)));
                    var d2=MonthDay.of(Integer.parseInt(m.group(4)),Integer.parseInt(m.group(5)));
                    return d1.getMonthValue()+"月"+d1.getDayOfMonth()+"日到"+d2.getMonthValue()+"月"+d2.getDayOfMonth()+"日";
                });
                normalized=SHORT_RANGE_DAY.matcher(normalized).replaceAll(m->{
                    MonthDay first=monthDay(m.group(1),m.group(2),m.group(3),m.group(4));
                    return first.getMonthValue()+"月"+first.getDayOfMonth()+"日到"+first.getMonthValue()+"月"+m.group(6)+"日";
                });
                var parts=SHORT_DATE.matcher(normalized).results().toList();
                if(parts.size()==2 && normalized.substring(parts.get(0).end(),parts.get(1).start()).matches(RANGE)){
                    var first=parts.get(0);var last=parts.get(1);
                    var end=latestDate(monthDay(last.group(1),last.group(2),last.group(3),last.group(4)),businessDate);
                    var start=monthDay(first.group(1),first.group(2),first.group(3),first.group(4));
                    int year=end.getYear()-(start.getMonthValue()>end.getMonthValue()?1:0);
                    normalized=normalized.substring(0,first.start())+atYear(start,year)
                            +normalized.substring(first.end(),last.start())+end+normalized.substring(last.end());
                } else {
                    normalized=SHORT_DATE.matcher(normalized).replaceAll(m->
                            latestDate(monthDay(m.group(1),m.group(2),m.group(3),m.group(4)),businessDate).toString());
                }
                normalized=UNTIL_NOW.matcher(normalized).replaceAll(m->{
                    LocalDate start=LocalDate.parse(m.group(1));
                    LocalDate yesterday=businessDate.minusDays(1);
                    return start.isAfter(yesterday)?m.group(0):start+"到"+yesterday;
                });
                normalized=normalized.replaceAll("(?<=\\d{4}-\\d{2}-\\d{2})\\s*(?:这周|这礼拜)(?!\\s*(?:[一二三四五六日天末1-7]|(?:周|星期|礼拜)\\s*[一二三四五六日天1-7]))","");
                normalized=replaceCurrentWeekDays(normalized,businessDate);
                if(!ISO_DATE.matcher(normalized).find() && !normalized.contains("昨天")
                        && !RECENT_DAYS.matcher(normalized).find()) {
                    var weekMatches=THIS_WEEK.matcher(normalized).results().toList();
                    if(weekMatches.size()==1 && !UNPARSED.matcher(THIS_WEEK.matcher(normalized).replaceAll("")).find()) {
                        LocalDate monday=businessDate.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY));
                        LocalDate yesterday=businessDate.minusDays(1);
                        if(yesterday.isBefore(monday))throw new IllegalArgumentException(THIS_WEEK_EMPTY_GUIDANCE);
                        normalized=THIS_WEEK.matcher(normalized).replaceFirst(monday+"到"+yesterday);
                    }
                }
            } catch(DateTimeException invalid) {
                throw new IllegalArgumentException("请重新确认日期，填写有效的开始和结束日期。");
            }
        }
        String remainder=ISO_DATE.matcher(normalized).replaceAll("");
        boolean explicit=ISO_DATE.matcher(normalized).find() || normalized.contains("昨天");
        Pattern acceptedRelative=businessDate==null?METRIC_RECENT_DAYS:RECENT_DAYS;
        boolean hasRecent=acceptedRelative.matcher(normalized).find();
        if(businessDate!=null && explicit && hasRecent)
            throw new IllegalArgumentException(CONFLICTING_REPORT_TIME_GUIDANCE);
        boolean relative=!explicit && hasRecent && recentDays(normalized).isPresent();
        boolean allTime=hasTimeSpanAllTime(normalized);
        if(businessDate!=null && (explicit || relative) && allTime)
            throw new IllegalArgumentException(CONFLICTING_REPORT_TIME_GUIDANCE);
        if(relative)remainder=acceptedRelative.matcher(remainder).replaceAll("");
        if(UNPARSED.matcher(remainder).find())
            throw new IllegalArgumentException(UNPARSED_REPORT_TIME_GUIDANCE);
        if(businessDate!=null && !explicit && !relative && !allTime
                && VAGUE_REPORT_TIME.matcher(normalized).find())throw new IllegalArgumentException(VAGUE_REPORT_TIME_GUIDANCE);
        return normalized;
    }
    private static MonthDay monthDay(String month,String day,String dashMonth,String dashDay) {
        return MonthDay.of(Integer.parseInt(month==null?dashMonth:month),Integer.parseInt(day==null?dashDay:day));
    }
    private static LocalDate latestDate(MonthDay date,LocalDate businessDate) {
        int year=businessDate.getYear()-(date.compareTo(MonthDay.from(businessDate))>0?1:0);
        return atYear(date,year);
    }
    private static LocalDate atYear(MonthDay date,int year) {
        return LocalDate.of(year,date.getMonthValue(),date.getDayOfMonth());
    }
}
