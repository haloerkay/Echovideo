package com.tianmu.agent.preparation;

import com.tianmu.agent.core.DanmakuTypes.*;
import com.tianmu.agent.core.DanmakuTarget;
import com.tianmu.agent.core.TaskTypes.Specification;
import java.time.*;
import java.util.*;
import java.util.regex.Pattern;

/** Deterministic first-version grammar; ambiguous ranges are clarified, never inferred by a model. */
public final class DanmakuReportTask {
    private DanmakuReportTask() {}
    public static boolean requested(String text) { return !CreatorInteractionTask.requested(text) && !VideoContentTask.videoDespiteAbsentFeedback(text) && !AudienceReportTask.requested(text) && !com.tianmu.agent.core.ConversationTopics.general(text) && text.contains("弹幕") && (text.contains("报告") || text.contains("分析")); }
    public static Query parse(String text, LocalDate date) {
        return parse(text, date, date.atStartOfDay(ZONE));
    }
    private static final ZoneId ZONE = ZoneId.of("Asia/Shanghai");
    public static Query parse(String text, LocalDate date, ZonedDateTime requestedAt) {
        text = AnalysisSourceSelection.stripMixedSecondaryClauses(text);
        boolean currentWeek = TaskTimeText.currentWeek(text);
        if (!currentWeek) text = TaskTimeText.normalize(text,date);
        var ids = DanmakuTarget.matcher(text).results().toList();
        if (ids.size() != 1) throw new IllegalArgumentException("请明确一个videoId，例如视频1001或直播间1001。");
        if (currentWeek) {
            var end=requestedAt.withZoneSameInstant(ZONE).toLocalDateTime().withNano(0);
            var monday=end.toLocalDate().with(java.time.temporal.TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY));
            return new Query(Long.parseLong(ids.get(0).group(1)),monday.atStartOfDay(),end);
        }
        if(Pattern.compile("今天|前天|明天|后天|上周|上月|本月").matcher(text).find())
            throw new IllegalArgumentException("请提供完整起止时间，未指定时间时默认全量弹幕和评论。");
        var times = Pattern.compile("\\d{4}-\\d{2}-\\d{2}[ T]\\d{2}:\\d{2}(?::\\d{2})?").matcher(text).results().map(m -> m.group().replace(' ', 'T')).toList();
        LocalDateTime start, end;
        if (times.size() == 2 && Pattern.compile("\\d{4}-\\d{2}-\\d{2}").matcher(text).results().count()==2) {
            start = LocalDateTime.parse(times.get(0)); end = LocalDateTime.parse(times.get(1));
            if(end.isBefore(start))throw new IllegalArgumentException(TaskTimeText.REVERSED_REPORT_TIME_GUIDANCE);
        }
        else if (!times.isEmpty()) throw new IllegalArgumentException("请提供完整的开始和结束时间，例如2026-10-23 20:00到2026-10-23 22:00。");
        else {
            var dates = Pattern.compile("\\d{4}-\\d{2}-\\d{2}").matcher(text).results().map(m -> m.group()).toList();
            if(dates.size()==1) {
                String day=Pattern.quote(dates.get(0));
                if(Pattern.compile("(?:从|自|截至|截止到?|到|至)\\s*"+day+"|"+day+"\\s*(?:之后|之前|以前|以后|以来|起)").matcher(text).find())
                    throw new IllegalArgumentException("请提供完整的开始和结束时间，不能将单侧时间范围当作一天。");
            }
            var relativeDays=TaskTimeText.recentDays(text);
            if (dates.isEmpty() && !text.contains("昨天")) {
                if (Pattern.compile("\\d{1,2}:\\d{2}|\\d{1,2}点|今天|前天|上周|本周|上月|本月|近\\s*\\d+\\s*天|过去\\s*\\d+\\s*天").matcher(text).find()
                        && relativeDays.isEmpty())
                    throw new IllegalArgumentException("请明确起止时间；未指定时默认全量弹幕和评论。");
                end = requestedAt.withZoneSameInstant(ZONE).toLocalDateTime().withNano(0);
                if (TaskTimeText.completeSevenDays(text)) end=end.toLocalDate().atStartOfDay();
                return new Query(Long.parseLong(ids.get(0).group(1)), relativeDays.isPresent()?end.minusDays(relativeDays.getAsInt()):com.tianmu.agent.core.DanmakuTypes.ALL_TIME_START, end);
            }
            if (dates.size() == 1 && !text.contains("昨天")) start = LocalDate.parse(dates.get(0)).atStartOfDay();
            else if(dates.size()==2 && !text.contains("昨天")) {
                if(Pattern.compile("\\d{1,2}:\\d{2}|\\d{1,2}点").matcher(text).find())
                    throw new IllegalArgumentException("日期区间包含时刻时，请提供完整的开始和结束日期时间。");
                var occurrences=Pattern.compile("\\d{4}-\\d{2}-\\d{2}").matcher(text).results().toList();
                if(!text.substring(occurrences.get(0).end(),occurrences.get(1).start()).matches("\\s*(?:到|至|~|～|—|--)\\s*"))
                    throw new IllegalArgumentException("请用到或至明确起止日期，不能把多个独立日期当作连续区间。");
                LocalDate first=LocalDate.parse(dates.get(0)), last=LocalDate.parse(dates.get(1));
                if(last.isBefore(first))throw new IllegalArgumentException(TaskTimeText.REVERSED_REPORT_TIME_GUIDANCE);
                return checkedQuery(Long.parseLong(ids.get(0).group(1)),first.atStartOfDay(),last.plusDays(1).atStartOfDay());
            }
            else if (dates.isEmpty() && text.contains("昨天")) start = date.minusDays(1).atStartOfDay();
            else throw new IllegalArgumentException("请指定一天，或提供完整的开始和结束日期时间。");
            // Do not silently discard a bare clock interval attached to a day.
            if (Pattern.compile("\\d{1,2}:\\d{2}|\\d{1,2}点").matcher(text).find())
                throw new IllegalArgumentException("请用完整日期时间描述区间，例如2026-10-23 20:00到2026-10-23 22:00。");
            end = start.plusDays(1);
        }
        return checkedQuery(Long.parseLong(ids.get(0).group(1)),start,end);
    }
    private static Query checkedQuery(long id,LocalDateTime start,LocalDateTime end){
        if(Duration.between(start,end).compareTo(Duration.ofDays(30))>0)
            throw new IllegalArgumentException(TaskTimeText.REPORT_TIME_GUIDANCE);
        return new Query(id,start,end);
    }
    public static Specification specification(Query query) {
        Map<String, Object> conditions = Map.of("video_id", query.videoId(), "start", query.start().toString(), "end", query.end().toString());
        return new Specification("danmaku.report", conditions, Map.of("video_id", "user_input", "start", "server_parsed", "end", "server_parsed"));
    }
}
