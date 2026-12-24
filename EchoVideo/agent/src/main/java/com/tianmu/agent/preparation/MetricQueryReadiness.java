package com.tianmu.agent.preparation;

import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.DanmakuTarget;
import org.springframework.stereotype.Component;
import java.time.*;
import java.util.*;
import java.util.regex.Pattern;

@Component
@org.springframework.core.annotation.Order(0)
public class MetricQueryReadiness implements QueryReadinessPolicy {
    @Override public Readiness assess(Input input) {
        var question=validate(input);
        String text=input.targetedQuery();
        if(!text.contains("弹幕") || AudienceReportTask.requested(text) || DanmakuReportTask.requested(text)
                || com.tianmu.agent.core.ConversationTopics.general(text))
            return new Readiness(State.NOT_APPLICABLE,"NOT_METRIC",question);
        if(question.isPresent())return new Readiness(State.BLOCKED,"INVALID_METRIC_BOUNDS",question);
        return new Readiness(State.APPLIES_READY,"METRIC_CHECKED",question);
    }
    public Optional<Clarification> validate(Input input) {
        String query = input.targetedQuery();
        if (VideoContentTask.videoDespiteAbsentFeedback(query) || AudienceReportTask.requested(query)
                || DanmakuReportTask.requested(query) || com.tianmu.agent.core.ConversationTopics.general(query)) return Optional.empty();
        if (!query.contains("弹幕")) return Optional.empty();
        if (Pattern.compile("(?:不用管|不要管|不管|不要看|不用看|不看|别看|别读|不读|不用读|不要读|排除|去掉).{0,8}弹幕|弹幕.{0,4}(?:不用管|不要看|不用看|别看|别读|不用读)").matcher(query).find())
            return Optional.empty();
        final String text;
        try {
            text=TaskTimeText.normalize(query);
            DanmakuReportTask.parse(text,input.businessDate(),input.requestedAt().atZone(ZoneId.of("Asia/Shanghai"))).checkTime(input.requestedAt());
        } catch(RuntimeException invalid) { return ask("请明确一个视频及有效日期或完整起止时间，无法识别的时间不能按全量查询。"); }
        if(!Pattern.compile("\\d{4}-\\d{2}-\\d{2}").matcher(text).find() && !text.contains("昨天")
                || text.matches("(?s).*\\d{4}-\\d{2}-\\d{2}[ T]\\d{2}:\\d{2}.*")) {
            return Optional.empty();
        }
        if (DanmakuTarget.matcher(input.targetedQuery()).results().count() != 1) return ask("请明确一个要查询的videoId，可写成视频ID或直播间ID。");
        var dateValues = Pattern.compile("\\d{4}-\\d{2}-\\d{2}").matcher(text).results().map(m -> m.group()).toList();
        if (dateValues.size() > 1 || !dateValues.isEmpty() && text.contains("昨天"))
            return ask("请一次明确一个查询日期，不要同时指定多个日期或相对日期。");
        LocalDate date;
        try {
            if (!dateValues.isEmpty()) date = LocalDate.parse(dateValues.get(0));
            else if (text.contains("昨天")) date = input.businessDate().minusDays(1);
            else return ask("请指定一个 YYYY-MM-DD 格式的日期，或使用“昨天”。");
        } catch (DateTimeException e) { return ask("日期无效，请提供 YYYY-MM-DD 格式的日期。"); }
        if (!date.isBefore(input.businessDate()) || date.isBefore(input.businessDate().minusDays(30)))
            return ask("请选择最近30天内已结束的自然日期。");
        return Optional.empty();
    }
    private Optional<Clarification> ask(String question) { return Optional.of(new Clarification(true, question)); }
}
