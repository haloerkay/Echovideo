package com.tianmu.agent.application;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.DanmakuTarget;
import com.tianmu.agent.preparation.TaskTimeText;
import com.tianmu.agent.preparation.VideoDiscovery;
import java.util.regex.Pattern;

/** Explicit resumption for the first supported capability, without inferring new privileges. */
public final class ClarificationInputs {
    private ClarificationInputs() {}
    public static String combine(String original, String reply) {
        return combine(original, reply, null);
    }
    public static String combine(String original, String reply, java.time.LocalDate originBusinessDate) {
        return combine(original,reply,originBusinessDate,originBusinessDate==null?null:originBusinessDate.atStartOfDay(com.tianmu.agent.core.DanmakuTypes.ZONE).toInstant());
    }
    public static String combine(String original,String reply,java.time.LocalDate originBusinessDate,java.time.Instant acceptedAt) {
        if (isReport(original)) {
            boolean publicationSearch=originBusinessDate!=null && VideoDiscovery.request(original,originBusinessDate).isPresent();
            return combineReport(publicationSearch?VideoDiscovery.analysisText(original):original,reply,originBusinessDate,acceptedAt);
        }
        if(originBusinessDate!=null && com.tianmu.agent.preparation.VideoDiscovery.request(original,originBusinessDate).isPresent()
                && com.tianmu.agent.preparation.VideoDiscovery.requiresSelection(original))
            return com.tianmu.agent.preparation.VideoDiscovery.analysisText(original)+"\n用户补充："+reply;
        if (com.tianmu.agent.core.ConversationTopics.general(original)) return original + "\n用户补充：" + reply;
        if (isFeedbackAnalysis(original)) return combineFeedback(original, reply, originBusinessDate, acceptedAt);
        if (original.contains("报告") || original.contains("复盘")) return combineFeedback(original, reply, originBusinessDate, acceptedAt);
        if (!original.contains("弹幕")) return original + "\n用户补充：" + reply;
        reply = normalizedTime(reply);
        String video = one(DanmakuTarget.ID_PATTERN, reply, 1);
        if (video == null) video = one(DanmakuTarget.ID_PATTERN, original, 1);
        boolean replyHasTime = TaskTimeText.hasTime(reply);
        String time = replyHasTime ? reply : normalizedTime(original);
        time = DanmakuTarget.matcher(time).replaceAll("");
        // A missing video is still a clarification, but must not erase time qualifiers either.
        if (video == null) return "查询 " + time + "的弹幕数";
        validateTime("视频" + video + " " + time, originBusinessDate);
        String date = one("\\d{4}-\\d{2}-\\d{2}", time, 0);
        if (date == null && time.contains("昨天")) date = !replyHasTime && originBusinessDate != null ? originBusinessDate.minusDays(1).toString() : "昨天";
        if (date == null) return "查询视频" + video + " " + time + "的弹幕数";
        return "查询" + (video == null ? "" : "视频" + video) + (date == null ? "" : " " + date) + "的弹幕数";
    }
    public static java.util.Map<String, Object> confirmed(String query, java.time.LocalDate date) {
        return confirmed(query,date,date.atStartOfDay(com.tianmu.agent.core.DanmakuTypes.ZONE).toInstant());
    }
    public static java.util.Map<String, Object> confirmed(String query, java.time.LocalDate date, java.time.Instant acceptedAt) {
        if (isReport(query)) {
            try { return com.tianmu.agent.preparation.DanmakuReportTask.specification(com.tianmu.agent.preparation.DanmakuReportTask.parse(query, date, acceptedAt.atZone(com.tianmu.agent.core.DanmakuTypes.ZONE))).conditions(); }
            catch (RuntimeException ignored) { return java.util.Map.of(); }
        }
        java.util.Map<String, Object> fields = new java.util.LinkedHashMap<>();
        String time;
        try { time = com.tianmu.agent.preparation.TaskTimeText.normalize(query); }
        catch (IllegalArgumentException | java.time.DateTimeException invalid) { time = ""; }
        String video = unambiguous(DanmakuTarget.ID_PATTERN, query, 1), explicitDate = unambiguous("\\d{4}-\\d{2}-\\d{2}", time, 0);
        if (video != null) fields.put("video_id", video);
        if (explicitDate != null) {
            try { fields.put("date", java.time.LocalDate.parse(explicitDate).toString()); }
            catch (java.time.DateTimeException ignored) { /* Invalid dates remain missing conditions. */ }
        }
        else if (time.contains("昨天")) fields.put("date", date.minusDays(1).toString());
        if (query.contains("弹幕")) fields.put("metric", "bullet_count");
        return java.util.Map.copyOf(fields);
    }
    public static boolean isReport(String text) {
        return com.tianmu.agent.preparation.DanmakuReportTask.requested(text) || com.tianmu.agent.preparation.AudienceReportTask.requested(text);
    }
    public static boolean isFeedbackAnalysis(String text) {
        return text != null && !text.isBlank() && (isReport(text)
                || !com.tianmu.agent.core.ConversationTopics.general(text)
                        && !text.matches("(?s).*(?:弹幕数|多少条弹幕|几条弹幕).*")
                        && text.matches("(?s).*(?:评论|反馈|留言|观众|片子|画面|原片|镜头|吐槽|夸啥|夸什么|杠什么|吵啥|吵什么|聊啥|聊什么|说啥|说什么|议论|骂啥|骂什么|热议|关心啥|关心什么|关注啥|关注什么|讲啥|讲什么|翻车|反响|讨论|看法|评价|排雷|避坑|较真|梳理|捋明白|总结|复盘|简报|专题).*"));
    }
    public static boolean isVideoClarification(com.tianmu.agent.core.AgentTypes.Snapshot snapshot) {
        if (snapshot == null) return false;
        if (snapshot.preparation() != null && snapshot.preparation().specification() != null
                && "resource.lookup".equals(snapshot.preparation().specification().type())
                && Boolean.TRUE.equals(snapshot.preparation().specification().conditions().get("selection_required"))) {
            return true;
        }
        String text = snapshot.clarification();
        if (text == null || text.isBlank()) return false;
        return text.contains("找到了多条视频")
                || text.contains("尚未找到可确定的目标视频")
                || text.contains("请先选择视频")
                || text.contains("要为哪个视频")
                || text.contains("请明确一个")
                || text.contains("指定要分析哪条视频");
    }
    public static boolean isBoundaryClarification(com.tianmu.agent.core.AgentTypes.Snapshot snapshot) {
        if (snapshot == null) return false;
        String text = snapshot.clarification();
        if (text == null || text.isBlank()) return false;
        return text.contains("当前无法把两条作品放进同一份报告对比")
                || text.contains("拍摄教学需要另行处理")
                || text.contains("无法据此判断转化")
                || text.contains("目前无法查询视频播放量和点赞数");
    }
    private static String combineFeedback(String original, String reply, java.time.LocalDate date, java.time.Instant acceptedAt) {
        if (date != null && TaskTimeText.hasTime(reply)) reply = TaskTimeText.normalize(reply, date);
        String video = one(DanmakuTarget.ID_PATTERN, reply, 1);
        if (video == null) video = one(DanmakuTarget.ID_PATTERN, original, 1);
        boolean replacement = TaskTimeText.hasTime(reply);
        String base = replacement ? TaskTimeText.withoutTime(original) : original;
        if (!replacement && base.contains("昨天") && date != null) base = base.replace("昨天", date.minusDays(1).toString());
        base = DanmakuTarget.matcher(base).replaceAll("").replaceAll("[（(]\\s*[）)]", "").strip();
        String cleanReply = DanmakuTarget.matcher(reply).replaceAll("").replaceAll("[（(]\\s*[）)]", "").strip();
        String prefix = video == null ? "" : "视频" + video + " ";
        if (cleanReply.isEmpty()) return (prefix + base).strip();
        return prefix + base + "\n用户补充：" + cleanReply;
    }
    public static java.util.Optional<String> reportTitle(String original, String reply) {
        if(!isReport(original) || DanmakuTarget.matcher(original).find() || DanmakuTarget.matcher(reply).find())
            return java.util.Optional.empty();
        return VideoDiscovery.clarificationTitle(reply);
    }
    public static String combineSelection(String original,String reply,java.time.LocalDate date,java.time.Instant at,
            ResourceSelection.Choice choice){
        String revised=reply.replaceFirst("(?:从|自)\\s*(?:发视频|发布|投稿)(?:的)?那天", "从"+choice.publicationDate());
        return combine("视频"+choice.videoId()+" "+VideoDiscovery.analysisText(DanmakuTarget.matcher(original).replaceAll("")),
                DanmakuTarget.matcher(revised).replaceAll(""),date,at);
    }
    private static String combineReport(String original, String reply, java.time.LocalDate date,java.time.Instant acceptedAt) {
        if (acceptedAt!=null && TaskTimeText.currentWeek(original) && !TaskTimeText.hasTime(reply)) {
            var end=acceptedAt.atZone(com.tianmu.agent.core.DanmakuTypes.ZONE).toLocalDateTime().withNano(0);
            var start=end.toLocalDate().with(java.time.DayOfWeek.MONDAY).atStartOfDay();
            original=TaskTimeText.withoutTime(original)+" 从"+start+"到"+end;
        }
        if(date!=null && TaskTimeText.hasTime(reply))reply=TaskTimeText.normalize(reply,date);
        String video = one(DanmakuTarget.ID_PATTERN, reply, 1);
        if (video == null) video = one(DanmakuTarget.ID_PATTERN, original, 1);
        boolean replacement=TaskTimeText.hasTime(reply);
        String base=replacement?TaskTimeText.withoutTime(original)
                : date!=null && TaskTimeText.hasTime(original)?TaskTimeText.normalize(original,date):original;
        if(!replacement && base.contains("昨天") && date!=null)base=base.replace("昨天",date.minusDays(1).toString());
        var recent=TaskTimeText.recentDays(base);
        if(!replacement && acceptedAt!=null && recent.isPresent()) {
            var end=acceptedAt.atZone(com.tianmu.agent.core.DanmakuTypes.ZONE).toLocalDateTime().withNano(0);
            if (TaskTimeText.completeSevenDays(base)) end=end.toLocalDate().atStartOfDay();
            base=TaskTimeText.withoutTime(base)+" 从"+end.minusDays(recent.getAsInt())+"到"+end;
        }
        String target=video==null?reportTitle(original,reply).map(title->"《"+title+"》 ").orElse(""):"视频"+video+" ";
        String combined=target+DanmakuTarget.matcher(base).replaceAll("").replaceAll("[（(]\\s*[）)]", "")+"\n用户补充："+DanmakuTarget.matcher(reply).replaceAll("").replaceAll("[（(]\\s*[）)]", "");
        try { if(video!=null)com.tianmu.agent.preparation.DanmakuReportTask.parse(combined, date == null ? java.time.LocalDate.now(com.tianmu.agent.core.DanmakuTypes.ZONE) : date); }
        catch (RuntimeException e) {
            if(!TaskTimeText.VAGUE_REPORT_TIME_GUIDANCE.equals(e.getMessage()))
                throw new AgentException("INVALID_REQUEST", "请确认视频和报告时间范围。");
        }
        return combined;
    }
    private static String normalizedTime(String text) {
        try { return com.tianmu.agent.preparation.TaskTimeText.normalize(text); }
        catch (IllegalArgumentException | java.time.DateTimeException invalid) {
            throw new AgentException("INVALID_REQUEST", "请提供有效的完整日期或起止时间，无法识别的时间不能按全量查询。");
        }
    }
    private static void validateTime(String text, java.time.LocalDate date) {
        try { com.tianmu.agent.preparation.DanmakuReportTask.parse(text, date == null ? java.time.LocalDate.now(com.tianmu.agent.core.DanmakuTypes.ZONE) : date); }
        catch (RuntimeException invalid) {
            throw new AgentException("INVALID_REQUEST", "请提供一个有效日期或完整起止时间，不能省略时间限定条件。");
        }
    }
    private static String unambiguous(String expression, String text, int group) {
        var matches = Pattern.compile(expression, Pattern.CASE_INSENSITIVE).matcher(text).results().toList();
        return matches.size() == 1 ? matches.get(0).group(group) : null;
    }
    private static String one(String expression, String text, int group) {
        var matches = Pattern.compile(expression, Pattern.CASE_INSENSITIVE).matcher(text).results().toList();
        if (matches.size() > 1) throw new AgentException("INVALID_REQUEST", "Provide exactly one video and date");
        return matches.isEmpty() ? null : matches.get(0).group(group);
    }
}
