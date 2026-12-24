package com.tianmu.agent.feedback;

import com.tianmu.agent.core.AgentTypes.Answer;
import com.tianmu.agent.core.FeedbackAnalysis.Counts;
import com.tianmu.agent.core.FeedbackAnalysis.Source;
import com.tianmu.agent.core.FeedbackAnalysis.Topic;
import java.util.*;
import java.util.regex.Pattern;
import java.util.stream.Stream;

/** A short answer from accepted topics and their own audience quotes. Playback density alone
 * cannot identify a problem. Prefer explicit viewer feedback over an unrelated popular topic. */
public final class FeedbackChatSummary {
    private FeedbackChatSummary() {}
    private static final String EMPTY_FOLLOW_UP = "你可以换一个时间段再试；如果想直接让我看看视频画面本身找改进点，也可以直接告诉我。";
    public static final String NO_TOPICS = "本次未能成功归纳出重点话题，暂未生成报告，请稍后重试。";
    private static final Set<String> REPORT_TOOLS = Set.of("generate_feedback_report", "create_feedback_report");
    private static final long NEARBY_MS = 15_000;
    private static final Pattern FEEDBACK = Pattern.compile("没[听看]清|[听看]不[懂清]|不明白|看不见|太[快慢小大]|没声音|建议|希望|分不清|为什么|怎么|什么|吗[呀呢啊？?]?$|[?？]");
    private static final Pattern ISSUE_TOPIC = Pattern.compile("看不清|听不清|不清晰|过快|过慢|争议|分歧|纠正|改进|困惑|故障");
    private record Quote(String text, Source source, Long time) {}
    private record Finding(String title, String advice, List<Quote> quotes) {}
    private record Example(Finding finding, Quote first, Quote next, int distinctTexts) {
        boolean actionableTopic() { return ISSUE_TOPIC.matcher(finding.title()).find(); }
        boolean supported() { return next != null && (signals() > 0 || actionableTopic()); }
        int signals() {
            return (FEEDBACK.matcher(first.text()).find() ? 1 : 0)
                    + (next != null && FEEDBACK.matcher(next.text()).find() ? 1 : 0);
        }
    }

    public static Map<String,Object> emptyCounts(Counts raw) {
        return Map.of("eligible", 0, "raw", raw.total(), "author", raw.authorComments() + raw.authorDanmaku(),
                "audience_comments", raw.comments() - raw.authorComments(), "audience_danmaku", raw.danmaku() - raw.authorDanmaku());
    }

    public static Optional<String> emptyMessage(Map<?,?> summary) {
        if (!(summary.get("eligible") instanceof Number eligible) || eligible.longValue() != 0
                || !(summary.get("raw") instanceof Number raw) || !(summary.get("author") instanceof Number author)
                || !(summary.get("audience_comments") instanceof Number comment) || !(summary.get("audience_danmaku") instanceof Number danmaku))
            return Optional.empty();
        long total = raw.longValue(), own = author.longValue(), comments = comment.longValue(), danmakus = danmaku.longValue();
        if (total < 0 || own < 0 || own > total || comments < 0 || comments > total - own
                || danmakus < 0 || total - own - comments != danmakus) return Optional.empty();
        String message;
        if (total == 0) message = "这段时间没有新增评论或弹幕，暂未生成观众反馈报告。";
        else if (total == own) message = "这段时间查到 " + total + " 条记录，但全部是创作者本人发言，暂无其他观众的评论或弹幕，因此暂未生成观众反馈报告。";
        else message = "这段时间查到观众评论 " + comments + " 条、弹幕 " + danmakus
                + " 条。这些留言都是纯表情、纯艾特、灌水词、空白或过短互动，暂无可提炼观点的实质内容，因此暂未生成观众反馈报告。";
        return Optional.of(message + EMPTY_FOLLOW_UP);
    }

    public static com.tianmu.agent.core.AgentTypes.ToolResult emptyReceipt(String tool, String evidenceId, Counts counts) {
        var summary = emptyCounts(counts);
        return new com.tianmu.agent.core.AgentTypes.ToolResult(tool, Map.of(
                "status","NO_FEEDBACK","evidence_id",evidenceId,"summary",summary,
                "chat_summary",emptyMessage(summary).orElseThrow()), evidenceId);
    }

    public static com.tianmu.agent.core.AgentTypes.ToolResult reportReceipt(String tool,String evidenceId,
            com.tianmu.agent.core.DanmakuTypes.ReportRef artifact,FeedbackReportJson report,boolean demo){
        return new com.tianmu.agent.core.AgentTypes.ToolResult(tool,Map.of("status","READY","evidence_id",evidenceId,
                "artifact_id",artifact.artifactId(),"url",artifact.url(),"chat_summary",report.summary(),"demo",demo),evidenceId);
    }

    public static boolean isEmptyReceipt(com.tianmu.agent.core.AgentTypes.ToolResult result) {
        var data = result.data();
        String id = result.evidenceId();
        if (!"NO_FEEDBACK".equals(data.get("status")) || id == null || !id.equals(data.get("evidence_id"))
                || data.containsKey("url") || data.containsKey("json_url") || data.containsKey("artifact_id")) return false;
        if (!(data.get("summary") instanceof Map<?, ?> summary)
                || emptyMessage(summary).filter(text -> text.equals(data.get("chat_summary"))).isEmpty()) return false;
        return REPORT_TOOLS.contains(result.tool()) || "analyze_video_content".equals(result.tool())
                || "prepare_feedback_materials".equals(result.tool()) && id.equals(data.get("materials_id"));
    }

    public static Answer answer(String tool, Map<String,Object> receipt, String evidenceId) {
        if ("NO_FEEDBACK".equals(receipt.get("status"))) return new Answer(
                emptyMessage((Map<?, ?>) receipt.get("summary")).orElseThrow(), List.of(evidenceId));
        String label = tool.equals("generate_feedback_report") ? "查看反馈报告" : "查看 HTML 报告";
        String prefix = Boolean.TRUE.equals(receipt.get("demo")) ? "【模拟数据】" : "";
        String text = prefix + receipt.getOrDefault("chat_summary", "反馈报告已生成并保存。")
                + "\n[" + label + "](" + receipt.get("url") + ")（需登录鉴权）";
        return new Answer(text, List.of(evidenceId));
    }

    static String fromNotes(List<Topic> notes, Map<String,List<FeedbackModels.Group>> leaves, long count) {
        var findings = notes.stream().map(t -> new Finding(t.title(), t.recommendation(), leaves.get(t.id()).stream()
                .filter(g -> !g.author()).map(g -> new Quote(g.text(), g.source(), g.playbackMs())).toList()));
        return summarize(findings, count == 0 ? "本次范围内没有观众反馈。" : "本次没有可引用的观众原话。");
    }

    public static String fromReport(FeedbackReportJson report) {
        var findings = Stream.concat(report.topics().stream(), report.otherTopics().stream())
                .filter(topic -> !topic.interactionNoise())
                .map(t -> new Finding(t.title(), t.recommendation(), t.representatives().stream()
                        .map(r -> new Quote(r.text(), r.source(), r.playbackMs())).toList()));
        String summary = summarize(findings, report.summary());
        if (FeedbackReportHtml.isPinnedCopyRequest(report.scope().get("report_focus"))) {
            var pinned = Stream.concat(report.topics().stream(), report.otherTopics().stream())
                    .filter(topic -> !topic.interactionNoise() && topic.replyDraft() != null && !topic.replyDraft().isBlank())
                    .map(t -> FeedbackReportHtml.stripDraftPrefix(t.replyDraft()))
                    .filter(s -> !s.isBlank())
                    .limit(3)
                    .toList();
            if (!pinned.isEmpty()) {
                var lines = new ArrayList<String>();
                for (int i = 0; i < pinned.size(); i++) lines.add((i + 1) + ". " + literal(pinned.get(i)));
                summary = (summary.isBlank() ? "" : summary + "\n\n") + "可直接复制置顶的文案：\n" + String.join("\n", lines);
            }
        }
        String disclosure = visionFallbackDisclosure(report);
        return disclosure.isEmpty() ? summary : disclosure + "\n\n" + summary;
    }

    static String visionFallbackDisclosure(FeedbackReportJson report) {
        if (Objects.toString(report.scope().get("video_fallback_reason"), "").isBlank()) return "";
        var sources = report.scope().get("sources");
        String used = "评论与弹幕";
        if (List.of("COMMENT").equals(sources)) used = "评论";
        if (List.of("DANMAKU").equals(sources)) used = "弹幕";
        return "因外部看图服务内容审核拦截或暂不可用，本次未读取视频画面，报告仅基于" + used + "生成。";
    }

    private static String summarize(Stream<Finding> findings, String empty) {
        Example timed = null, untimed = null;
        for (var it = findings.iterator(); it.hasNext();) {
            var finding = it.next();
            var window = new ArrayDeque<Quote>();
            var occurrences = new HashMap<String,Integer>();
            // Work within one accepted topic. Repeated copies add no corroboration.
            var quotes = finding.quotes().stream().filter(q -> !q.text().isBlank())
                    .sorted(Comparator.comparing(Quote::time, Comparator.nullsLast(Long::compare))).toList();
            for (var q : quotes) {
                if (q.source() != Source.DANMAKU || q.time() == null) {
                    untimed = prefer(untimed, new Example(finding, q, null, 1));
                    continue;
                }
                while (!window.isEmpty() && q.time() - window.getFirst().time() > NEARBY_MS) {
                    var oldest = window.removeFirst();
                    occurrences.computeIfPresent(oldest.text(), (key, n) -> n == 1 ? null : n - 1);
                }
                window.addLast(q);
                occurrences.merge(q.text(), 1, Integer::sum);
                var first = window.getFirst();
                var example = first.text().equals(q.text()) ? new Example(finding, q, null, 1)
                        : new Example(finding, first, q, occurrences.size());
                timed = prefer(timed, example);
            }
        }
        if (timed == null && untimed == null) return empty;
        var lines = new ArrayList<String>();
        if (timed == null || !timed.supported())
            lines.add("现有引文不足以定位问题集中出现的片段。");
        if (timed != null) lines.add(describe(timed));
        if (untimed != null) lines.add(describe(untimed));
        return String.join("\n\n", lines);
    }

    private static Example prefer(Example best, Example candidate) {
        if (best == null) return candidate;
        if (candidate.actionableTopic() != best.actionableTopic()) return candidate.actionableTopic() ? candidate : best;
        if (candidate.supported() != best.supported()) return candidate.supported() ? candidate : best;
        if (candidate.supported() && candidate.distinctTexts() != best.distinctTexts())
            return candidate.distinctTexts() > best.distinctTexts() ? candidate : best;
        if (candidate.signals() > best.signals()) return candidate;
        return best;
    }

    private static String describe(Example e) {
        var first = e.first();
        String position = first.source() == Source.COMMENT ? "评论（无播放时间）" : "弹幕（无播放时间）";
        if (first.source() == Source.DANMAKU && first.time() != null) {
            position = FeedbackReportRenderer.time(first.time());
            if (e.next() != null && first.time()/1000 != e.next().time()/1000)
                position += "–" + FeedbackReportRenderer.time(e.next().time());
        }
        String evidence = "「" + excerpt(first.text()) + "」";
        if (e.next() != null) evidence += "、「" + excerpt(e.next().text()) + "」";
        String advice = e.finding().advice().strip();
        int end = advice.indexOf('。');
        if (end >= 0) advice = advice.substring(0, end + 1);
        return position + " · " + literal(e.finding().title()) + "。观众原话" + evidence + "。"
                + (advice.isEmpty() ? "" : "下一版可参考报告建议：" + literal(advice));
    }

    private static String excerpt(String text) {
        int length = text.codePointCount(0, text.length());
        return literal(length <= 90 ? text : text.substring(0, text.offsetByCodePoints(0, 90)) + "…");
    }

    private static String literal(String text) {
        return text.replaceAll("\\R", " ").replaceAll("([\\\\`*_{}\\[\\]<>#$|~])", "\\\\$1");
    }
}
