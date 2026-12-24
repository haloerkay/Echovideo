package com.tianmu.agent.feedback;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.DanmakuTypes;
import com.tianmu.agent.core.FeedbackAnalysis.Source;
import com.tianmu.agent.core.FeedbackAnalysis.Unit;
import com.tianmu.agent.core.VideoContent;
import com.tianmu.agent.runtime.store.ReportStore;
import com.tianmu.agent.video.VideoReportImages;

import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.function.Consumer;
import java.util.regex.Pattern;

import static com.tianmu.agent.feedback.FeedbackReportJson.Original;
import static com.tianmu.agent.feedback.FeedbackReportJson.TopicView;
import static com.tianmu.agent.feedback.FeedbackReportSearch.utf8;

final class FeedbackReportHtml {
    private static final Pattern FRAME = Pattern.compile("[A-Za-z0-9+/=]+");
    private static final Pattern SAMPLE_NOTE = Pattern.compile("(?:样本|留言|反馈|评论|弹幕).{0,12}(?:较少|偏少|很少|极少|不多|不足)");
    private static final Pattern DRAFT_CONTEXT = Pattern.compile("^针对[「【“](.{1,40}?)[」】”][：:]?\\s*(.+)$", Pattern.DOTALL);
    private static final Pattern QUESTION = Pattern.compile("怎么|如何|为什么|能否|是否|请问|多少|[？?]");
    private static final String STYLE = FeedbackReportSecurity.resource("report.css");
    private static final String PACKED_STYLE = FeedbackReportSearch.packStyle(STYLE);
    private static final String END = "</script><script>" + FeedbackReportSecurity.SCRIPT + "</script></body></html>";
    private static final String ICON_START = "<svg aria-hidden='true' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'>";
    private static final String BRAND = ICON_START + "<path d='M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z'/></svg>";
    private static final String RANK = ICON_START + "<path d='M8 6h13M8 12h13M8 18h13M3 6h1m-1 6h1m-1 6h1'/></svg>";
    private static final String COPY = ICON_START + "<rect x='8' y='8' width='12' height='12' rx='2'/><path d='M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2'/></svg>";
    private static final String LIKE = ICON_START + "<path d='M7 10v10H3V10zm0 0 4-7c2 0 3 2 2 5h5a2 2 0 0 1 2 2l-2 8a2 2 0 0 1-2 2H7'/></svg>";
    private static final List<String> AVATAR_COLORS = List.of("#4A6B5D", "#8E6B3E", "#6B5B7B", "#4B6584", "#5B7052");

    private FeedbackReportHtml() {}

    static byte[] render(FeedbackReportJson report, Consumer<Consumer<Original>> originals) {
        var search=new FeedbackReportSearch(report);
        originals.accept(search);
        return render(report,search);
    }

    static byte[] renderSnapshot(FeedbackReportJson report,Consumer<Consumer<Unit>> originals) {
        var search=new FeedbackReportSearch(report);
        originals.accept(search::acceptUnit);
        return render(report,search);
    }

    private static byte[] render(FeedbackReportJson report,FeedbackReportSearch search) {
        long eligible = report.eligibleCount();
        if (eligible == 0) throw new AgentException("RESULT_NOT_FOUND", "Empty feedback has no report page");
        boolean brief = eligible < 10;
        if (!brief && report.topics().isEmpty()) throw new AgentException("REPORT_NO_TOPICS", "No confirmed topic");
        var page=page(report,brief,false,false);
        String payload=search.payload(remaining(page),null,brief,false);
        if(payload==null){
            page=page(report,brief,true,false);
            payload=search.payload(remaining(page),PACKED_STYLE,brief,true);
        }
        if(payload==null){
            // Only compact report thumbnails when the fixed content itself needs space.
            page=page(report,brief,true,true);
            payload=search.payload(remaining(page),PACKED_STYLE,brief,true);
        }
        if(payload==null)throw new AgentException("ARTIFACT_TOO_LARGE","报告正文和配图超出单页上限");
        return finish(page,payload);
    }

    private static int remaining(StringBuilder page) {
        return ReportStore.MAX_REPORT_BYTES - 512 - utf8(page.toString()) - utf8(END);
    }

    private static byte[] finish(StringBuilder page, String payload) {
        if (utf8(payload) > remaining(page)) throw new AgentException("ARTIFACT_TOO_LARGE", "Feedback report exceeds 256 KiB");
        return page.append(payload).append(END).toString().getBytes(StandardCharsets.UTF_8);
    }

    private static StringBuilder page(FeedbackReportJson report, boolean brief, boolean packStyle, boolean compactImages) {
        String title = Objects.toString(report.scope().get("video_title"), "").strip();
        if (title.isEmpty()) title = "这条视频，观众怎么说";
        String reportFocus = Objects.toString(report.scope().get("report_focus"), "").strip();
        boolean scattered = brief && report.topics().isEmpty();
        var page = new StringBuilder("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>")
                .append("<meta http-equiv='Content-Security-Policy' content=\"").append(FeedbackReportSecurity.documentPolicy())
                .append("\"><meta http-equiv='Content-Security-Policy' content=\"").append(FeedbackReportSecurity.INLINE_ONLY)
                .append("\"><meta name='viewport' content='width=device-width,initial-scale=1'><title>")
                .append(reportFocus.isEmpty() ? "观众反馈报告" : "专题反馈报告").append(" | ")
                .append(escape(title)).append("</title><style id='report-style'>").append(packStyle?"":STYLE)
                .append("</style></head><body data-report-layout='editorial-v3'");
        if (brief) page.append(" data-report-edition='brief'");
        page.append(">");
        topBar(page, brief, scattered, reportFocus);
        page.append("<main class='doc-main' id='top'>");
        masthead(page, report, title, reportFocus);
        if (!scattered) {
            overview(page, report, brief);
            focus(page, report, brief, compactImages);
            followUp(page, report.topics(), brief, isPinnedCopyRequest(report.scope().get("report_focus")));
        }
        if (brief) drawer(page, report, scattered);
        else explorer(page, report);
        boundary(page, report);
        return page.append("</main><script type='application/json' id='report-search'>");
    }

    private static void topBar(StringBuilder page, boolean brief, boolean scattered, String reportFocus) {
        String barLabel = !reportFocus.isEmpty() ? "专题反馈报告" : (brief ? "观众反馈速览" : "观众反馈报告");
        page.append("<header class='top-bar'><div class='top-bar-inner'><a class='brand-label' href='#top'>")
                .append(BRAND).append(" EchoFrame ").append(barLabel)
                .append("</a><nav class='switch-group' aria-label='报告章节'>");
        if (!scattered) page.append("<a class='switch-btn is-active' href='#overview'>整体概览</a>");
        page.append("<a class='switch-btn' href='#originals'>").append(brief ? "原始留言" : "观众原话")
                .append("</a></nav></div></header>");
    }

    private static void masthead(StringBuilder page, FeedbackReportJson report, String title, String reportFocus) {
        page.append("<header class='hero-header'><h1 class='hero-title'>").append(escape(title))
                .append("</h1><div class='hero-byline'>");
        if (!reportFocus.isEmpty()) {
            page.append("<span class='byline-note'>专题聚焦：").append(escape(reportFocus)).append("</span>");
        }
        String creator = Objects.toString(report.scope().get("video_creator_nickname"), "");
        if (!creator.isBlank()) page.append("<span>").append(escape(creator)).append("</span>");
        if (report.scope().get("video_duration_ms") instanceof Number duration && duration.longValue() > 0) {
            long seconds = duration.longValue() / 1000;
            page.append("<span>片长 ").append(seconds / 60).append(" 分 ").append(seconds % 60).append(" 秒</span>");
        }
        page.append("<span>").append(escape(range(report))).append("</span>");
        String records=sourceCounts(report,false," / ");
        if(!records.isEmpty()){
            page.append("<span>");
            if(reads(report,Source.COMMENT) && reads(report,Source.DANMAKU))
                page.append(formatCount(rawCount(report,Source.COMMENT)+rawCount(report,Source.DANMAKU))).append(" 条留言 · ");
            page.append(records).append("</span>");
        }
        if(report.method().containsKey("raw_unique_audience"))page.append("<span>")
                .append(formatCount(count(report,"raw_unique_audience"))).append(" 位观众留言</span>");
        if (report.videoDetails() == null) {
            String disclosure = FeedbackChatSummary.visionFallbackDisclosure(report);
            page.append("<span class='byline-note'>").append(escape(disclosure.isEmpty()
                    ? "按本次要求未读取视频画面，未附视频截图" : disclosure)).append("</span>");
        }
        page.append("</div></header>");
    }

    private static boolean reads(FeedbackReportJson report, Source source) {
        if(report.scope().get("sources") instanceof List<?> sources)return sources.contains(source.name());
        return rawCount(report,source)>0;
    }

    private static long rawCount(FeedbackReportJson report, Source source) {
        String suffix=source==Source.COMMENT?"comments":"danmaku";
        String raw="raw_"+suffix;
        return report.method().containsKey(raw)?count(report,raw):count(report,"eligible_"+suffix);
    }

    private static String sourceCounts(FeedbackReportJson report,boolean eligible,String separator){
        var sources=new ArrayList<String>();
        for(var source:List.of(Source.COMMENT,Source.DANMAKU))if(reads(report,source)){
            boolean comments=source==Source.COMMENT;
            long total=eligible?count(report,comments?"eligible_comments":"eligible_danmaku"):rawCount(report,source);
            sources.add(formatCount(total)+" 条"+(eligible?"有效":"")+(comments?"评论":"弹幕"));
        }
        return String.join(separator,sources);
    }

    private static String range(FeedbackReportJson report) {
        try {
            var from = LocalDateTime.parse(Objects.toString(report.scope().get("start"), ""));
            var until = LocalDateTime.parse(Objects.toString(report.scope().get("end"), ""));
            if (until.toLocalTime().equals(java.time.LocalTime.MIDNIGHT)) until = until.minusNanos(1);
            return from.getYear() == 1970 ? "截至 " + until.toLocalDate() : from.toLocalDate() + " 至 " + until.toLocalDate();
        } catch (DateTimeParseException invalid) {
            return "按本次保存的反馈范围统计";
        }
    }

    private static long count(FeedbackReportJson report, String key) {
        return report.method().get(key) instanceof Number n ? n.longValue() : 0;
    }

    private static String formatCount(long value) {
        return String.format(Locale.ROOT, "%,d", value);
    }

    private static void heading(StringBuilder page, String id, String title) {
        page.append("<section class='doc-section' id='").append(id).append("'><div class='sec-header-row'><h2 class='sec-title'>")
                .append(title).append("</h2></div>");
    }

    private static void overview(StringBuilder page, FeedbackReportJson report, boolean brief) {
        heading(page, "overview", brief ? "一、整体判断" : "一、整体概览");
        var points = report.overallSummary().stream().filter(FeedbackReportHtml::hasText).toList();
        if (points.isEmpty()) points = List.of(hasText(report.summary()) ? report.summary() : "本次暂无整体概览。");
        page.append("<ul class='verdict-list'>");
        for (String point : points) {
            var parts = FeedbackReportWriting.summaryParts(point);
            page.append("<li>");
            if (parts == null) page.append(escape(point));
            else page.append("<strong>").append(escape(parts[0])).append("：</strong>").append(escape(parts[1]));
            page.append("</li>");
        }
        page.append("</ul>");
        if (brief && points.stream().noneMatch(point -> SAMPLE_NOTE.matcher(point).find())) {
            page.append("<p class='muted'>本次有效留言较少，判断仅供这段时间参考。</p>");
        }
        if (!brief) {
            page.append("<h3 class='radar-title'>讨论最集中的 ").append(report.topics().size())
                    .append(" 个焦点</h3><div class='radar-list'>");
            for (int i = 0; i < report.topics().size(); i++) {
                var topic = report.topics().get(i);
                page.append("<a class='radar-row' href='#topic-").append(i + 1)
                        .append("'><span class='radar-num'>").append(number(i + 1)).append("</span>");
                tone(page, topic.tone());
                page.append("<span class='radar-headline'>").append(escape(topic.title()))
                        .append("</span><span class='radar-share'>").append(escape(distribution(report, topic)))
                        .append("</span><span class='radar-go'>看详情 ↓</span></a>");
            }
            page.append("</div>");
        }
        page.append("</section>");
    }

    private static void tone(StringBuilder page, String value) {
        String label = FeedbackReportWriting.toneLabel(value);
        String style = switch (label) {
            case "吐槽" -> "is-crit";
            case "买账" -> "is-good";
            default -> "is-ask";
        };
        page.append("<span class='tone-mark ").append(style).append("'><i class='tone-dot' aria-hidden='true'></i>")
                .append(escape(value.isBlank() ? "观众讨论" : value)).append("</span>");
    }

    private static String distribution(FeedbackReportJson report, TopicView topic) {
        var times = topic.representatives().stream().filter(rep -> rep.source() == Source.DANMAKU)
                .map(FeedbackCompression.Representative::playbackMs).filter(Objects::nonNull).sorted().toList();
        if (!times.isEmpty() && topic.danmakuCount() >= topic.commentCount()) {
            long first = times.get(0), last = times.get(times.size() - 1);
            long end = report.scope().get("video_duration_ms") instanceof Number n ? n.longValue() : 0;
            if (end <= 0 && report.videoDetails() != null && report.videoDetails().startMs() == 0) end = report.videoDetails().endMs();
            if (last - first > Math.max(120_000, end / 5)) return "弹幕分布于多处";
            boolean ending = end > 0 && first >= end * 0.8;
            String period = playbackTime(first);
            if (last - first >= 1000) period += "—" + playbackTime(last);
            return (ending ? "片尾 " : "") + period + (topic.danmakuCount() == 1 ? " 有弹幕" : ending ? " 弹幕密集" : " 弹幕集中");
        }
        if (topic.commentCount() > 0) {
            var comments = topic.representatives().stream().filter(rep -> rep.source() == Source.COMMENT).toList();
            long questions = comments.stream().filter(rep -> QUESTION.matcher(rep.text()).find()).count();
            boolean question = questions > 0 && questions * 2 >= comments.size();
            if (topic.commentCount() == 1) return question ? "评论区有人追问" : "来自评论区";
            return question ? "评论区集中追问" : "评论区集中讨论";
        }
        return "来自弹幕";
    }

    private static void focus(StringBuilder page, FeedbackReportJson report, boolean brief, boolean compactImages) {
        heading(page, "focus", brief ? "二、重点拆解" : "二、核心焦点拆解");
        page.append("<div class='clusters-list'>");
        for (int i = 0; i < report.topics().size(); i++) {
            var topic = report.topics().get(i);
            var frame = topic.picture();
            if (compactImages && validFrame(frame)) {
                var smaller=VideoReportImages.compactFrame(frame);
                if(validFrame(smaller))frame=smaller;
            }
            boolean pictured = validFrame(frame);
            boolean comparisonUnderPicture = pictured && comparisonMatchesPicture(topic.videoComparison(), frame);
            page.append("<article id='topic-").append(i + 1)
                    .append("' class='cluster-item' tabindex='-1'><div class='cluster-grid")
                    .append(pictured ? "" : " no-picture").append("'><div class='cluster-head'><div class='cluster-top-meta'><span class='cluster-num'>")
                    .append(number(i + 1)).append("</span>");
            tone(page, topic.tone());
            page.append("<span class='cluster-share'>").append(escape(distribution(report, topic)))
                    .append("</span></div><h3 class='cluster-headline'>").append(escape(topic.title()))
                    .append("</h3></div><div class='cluster-text-col'><p class='cluster-summary'>")
                    .append(escape(topic.observation())).append("</p>");
            if (!comparisonUnderPicture) videoComparison(page, topic.videoComparison());
            var representatives = topic.representatives();
            int visible = Math.min(2, representatives.size());
            evidence(page, representatives.subList(0, visible));
            if (visible < representatives.size()) {
                page.append("<details class='quote-fold'><summary>展开其余 ").append(representatives.size() - visible)
                        .append(" 条真实原话</summary><div class='fold-body'>");
                evidence(page, representatives.subList(visible, representatives.size()));
                page.append("</div></details>");
            }
            page.append("</div>");
            if (pictured) {
                page.append("<aside class='cluster-media-col'>");
                picture(page, frame, topic);
                if (comparisonUnderPicture) videoComparison(page, topic.videoComparison());
                page.append("</aside>");
            }
            page.append("</div></article>");
        }
        page.append("</div></section>");
    }

    static boolean comparisonMatchesPicture(String comparison, VideoContent.Frame frame) {
        if (!hasText(comparison) || frame == null) return false;
        var cited = FeedbackReportJson.comparisonTimestampSeconds(comparison);
        return cited.isEmpty() || cited.contains(frame.atMs() / 1000L);
    }

    private static void videoComparison(StringBuilder page, String comparison) {
        if (!hasText(comparison)) return;
        page.append("<div class='video-compare'><span class='video-compare-tag'>片中对照</span><p>")
                .append(escape(comparison.strip())).append("</p></div>");
    }

    private static boolean validFrame(VideoContent.Frame frame) {
        return frame != null && frame.jpegBase64() != null && frame.jpegBase64().length() <= 24_000
                && FRAME.matcher(frame.jpegBase64()).matches();
    }

    private static void picture(StringBuilder page, VideoContent.Frame frame, FeedbackReportJson.TopicView topic) {
        page.append("<figure class='cluster-figure'><img width='640' height='360' alt='视频 ")
                .append(frame.atMs() / 1000.0).append(" 秒处的画面' src='data:image/jpeg;base64,")
                .append(frame.jpegBase64()).append("'><figcaption><strong class='ts-tag'>")
                .append(playbackTime(frame.atMs())).append("</strong>");
        String caption = hasText(topic.pictureCaption()) ? topic.pictureCaption().strip() : "";
        if (caption.isEmpty()) {
            String topicLabel = clipTitle(topic.title(), 18);
            caption = hasText(topicLabel) ? "观众热议「" + topicLabel + "」时的视频画面" : "对应时刻的视频画面";
        }
        page.append(escape(caption)).append("</figcaption></figure>");
    }

    private static String clipTitle(String text, int limit) {
        if (!hasText(text)) return "";
        String clean = text.strip();
        if (clean.codePointCount(0, clean.length()) <= limit) return clean;
        return clean.substring(0, clean.offsetByCodePoints(0, limit - 1)).stripTrailing() + "…";
    }

    private static void evidence(StringBuilder page, List<FeedbackCompression.Representative> reps) {
        if (reps.isEmpty()) return;
        page.append("<div class='evidence-stream'>");
        var danmaku = reps.stream().filter(rep -> rep.source() == Source.DANMAKU).toList();
        if (!danmaku.isEmpty()) {
            page.append("<div class='dm-track' aria-label='视频弹幕原话'>");
            for (var rep : danmaku) {
                page.append("<div class='dm-pill'><span class='dm-time'>▶ ")
                        .append(rep.playbackMs() == null ? "弹幕" : playbackTime(rep.playbackMs()))
                        .append("</span><span class='dm-text'>").append(escape(rep.text()))
                        .append("</span></div>");
            }
            page.append("</div>");
        }
        var comments = reps.stream().filter(rep -> rep.source() == Source.COMMENT).toList();
        if (!comments.isEmpty()) {
            page.append("<div class='cm-list' aria-label='评论区原话'>");
            for (var rep : comments) comment(page, rep);
            page.append("</div>");
        }
        page.append("</div>");
    }

    private static void comment(StringBuilder page, FeedbackCompression.Representative rep) {
        String name = rep.authorNickname().isBlank() ? "观众" : rep.authorNickname();
        String first = name.substring(0, name.offsetByCodePoints(0, 1));
        int color = Math.floorMod(name.codePointAt(0), AVATAR_COLORS.size());
        page.append("<div class='cm-row'><span class='cm-avatar' aria-hidden='true' style='--av-bg:")
                .append(AVATAR_COLORS.get(color)).append("'>").append(escape(first)).append("</span>")
                .append("<div class='cm-content'><div class='cm-head'><span class='cm-author'>")
                .append(escape(name)).append("</span>");
        if (rep.reply()) page.append("<span class='cm-reply-tag'>回复评论</span>");
        if (rep.createdAt() != null) page.append("<time class='cm-date' datetime='").append(rep.createdAt()).append("'>")
                .append(rep.createdAt().atZone(DanmakuTypes.ZONE).toLocalDate()).append("</time>");
        page.append("</div><blockquote class='cm-body'>").append(escape(rep.text())).append("</blockquote>");
        if (rep.likes() != null && rep.likes() > 0 || rep.excerpt()) {
            page.append("<div class='cm-foot'>");
            if (rep.likes() != null && rep.likes() > 0) page.append("<span class='cm-like'>").append(LIKE)
                    .append(rep.likes()).append(" 赞</span>");
            if (rep.excerpt()) page.append("<span class='cm-reply-tag'>原话节选</span>");
            page.append("</div>");
        }
        if (!rep.replies().isEmpty()) {
            page.append("<details class='comment-context'><summary>展开 ").append(rep.replies().size()).append(" 条回复</summary><ul>");
            for (var reply : rep.replies()) {
                page.append("<li>").append(escape(reply.text()));
                if (reply.likes() != null && reply.likes() > 0) page.append(" <span class='cm-like'>").append(LIKE)
                        .append(reply.likes()).append(" 赞</span>");
                page.append("</li>");
            }
            page.append("</ul></details>");
        }
        if (hasText(rep.context())) {
            page.append("<details class='comment-context'><summary>查看上文</summary><p>")
                    .append(escape(FeedbackReportDocument.replyContext(rep.context()))).append("</p></details>");
        }
        page.append("</div></div>");
    }

    static boolean isPinnedCopyRequest(Object reportFocus) {
        String focus = Objects.toString(reportFocus, "");
        return focus.matches("(?s).*(?:置顶|避坑说明|置顶文案|公告文案).*");
    }

    static String stripDraftPrefix(String text) {
        if (text == null) return "";
        var match = DRAFT_CONTEXT.matcher(text.strip());
        return match.matches() ? match.group(2).strip() : text.strip();
    }

    private static void followUp(StringBuilder page, List<TopicView> topics, boolean brief, boolean pinnedCopy) {
        int draftCount = brief && !pinnedCopy ? 0 : (int) topics.stream().map(TopicView::replyDraft).filter(FeedbackReportHtml::hasText).count();
        int adviceCount = (int) topics.stream().map(TopicView::recommendation).filter(FeedbackReportHtml::hasText).count();
        boolean drafts = draftCount > 0;
        boolean advice = adviceCount > 0;
        String sectionTitle = pinnedCopy
                ? (drafts && advice ? "三、评论区置顶文案与下期备忘" : drafts ? "三、评论区置顶文案" : "三、下期视频参考")
                : brief ? "三、下期备忘"
                : drafts && advice ? "三、顺手可做与下期备忘"
                : drafts ? "三、评论区顺手回复"
                : advice ? "三、下期视频参考"
                : "三、顺手可做与下期备忘";
        heading(page, "creation", sectionTitle);
        if (drafts || advice) {
            boolean hideHead = brief && !pinnedCopy || !(drafts && advice);
            boolean stacked = drafts && advice && Math.abs(draftCount - adviceCount) >= 3;
            String gridClass = !drafts || !advice ? "action-grid is-single"
                    : stacked ? "action-grid is-stacked" : "action-grid";
            page.append("<div class='").append(gridClass).append("'>");
            if (drafts) actionColumn(page, topics, true, hideHead, pinnedCopy);
            if (advice) actionColumn(page, topics, false, hideHead, pinnedCopy);
            page.append("</div>");
        } else {
            page.append("<p class='muted'>").append(brief ? "这期有效留言不多，暂无需要专门调整的事项。" : "这期留言以玩梗、闲聊和看法交流为主，暂无需要专门回复或调整的事项。")
                    .append("</p>");
        }
        page.append("</section>");
    }

    private static void actionColumn(StringBuilder page, List<TopicView> topics, boolean drafts, boolean brief, boolean pinnedCopy) {
        String style = drafts ? "is-reply" : "is-next";
        page.append("<div class='action-col ").append(style).append("'>");
        if (!brief) page.append("<h3 class='action-col-head ").append(style).append("'>")
                .append(drafts ? (pinnedCopy ? "评论区置顶文案（可直接复制）" : "评论区顺手回复草稿") : "下期视频参考").append("</h3>");
        for (int i = 0; i < topics.size(); i++) {
            var topic = topics.get(i);
            String text = drafts ? topic.replyDraft() : topic.recommendation();
            if (!hasText(text)) continue;
            int index = i + 1;
            String hint = drafts ? "" : topic.title();
            if (drafts) {
                var match = DRAFT_CONTEXT.matcher(text);
                if (pinnedCopy) {
                    hint = "对应「" + topic.title() + "」";
                    if (match.matches()) text = match.group(2);
                } else if (match.matches()) {
                    hint = "针对「" + match.group(1) + "」";
                    text = match.group(2);
                } else {
                    hint = "针对「" + topic.title() + "」";
                }
            }
            String id = (drafts ? "draft-" : "advice-") + index;
            page.append("<div class='action-entry'><div class='action-entry-meta'>")
                    .append("<a class='action-ref-btn' href='#topic-").append(index)
                    .append("'>来源焦点 ").append(number(index)).append(" ↑</a>");
            if (hasText(hint)) page.append("<span class='action-hint'>").append(escape(hint)).append("</span>");
            page.append("</div><p class='").append(drafts ? "action-draft" : "action-next-text").append("' id='")
                    .append(id).append("'>").append(escape(text)).append("</p>");
            if (drafts) page.append("<button class='btn-outline copy-btn' type='button' data-copy='").append(id)
                    .append("' hidden>").append(COPY).append("<span aria-live='polite'>")
                    .append(pinnedCopy ? "复制置顶文案" : "复制草稿").append("</span></button>");
            page.append("</div>");
        }
        page.append("</div>");
    }

    private static void drawer(StringBuilder page, FeedbackReportJson report, boolean scattered) {
        page.append("<section class='doc-section' id='originals'>");
        if (scattered) page.append("<p class='muted'>有效留言较少且较分散，暂未形成集中话题。</p>");
        page.append("<details class='raw-drawer'");
        if (scattered) page.append(" open");
        long total=0;
        for(var source:Source.values())if(reads(report,source))total+=rawCount(report,source);
        page.append("><summary>查看全部 ").append(formatCount(total)).append(" 条原始留言</summary><div class='raw-drawer-panel'>");
        page.append("<p class='search-coverage muted' hidden></p>");
        searchInput(page);
        filters(page,report);
        page.append("<div class='kw-results result-list' tabindex='0' aria-label='原始留言'></div></div></details></section>");
    }

    private static void filters(StringBuilder page,FeedbackReportJson report) {
        page.append("<div class='seg-group' role='group' aria-label='筛选来源'>")
                .append("<button type='button' class='seg-btn is-active' data-filter='ALL' aria-pressed='true'>全部 <span></span></button>");
        if(reads(report,Source.COMMENT))page.append("<button type='button' class='seg-btn' data-filter='COMMENT' aria-pressed='false'>只看评论 <span></span></button>");
        if(reads(report,Source.DANMAKU))page.append("<button type='button' class='seg-btn' data-filter='DANMAKU' aria-pressed='false'>只看弹幕 <span></span></button>");
        page.append("</div>");
    }

    private static void searchInput(StringBuilder page){
        page.append("<input type='search' class='original-query' aria-label='搜索原话' placeholder='搜索原话'>");
    }

    private static void explorer(StringBuilder page, FeedbackReportJson report) {
        boolean timeline = report.playback() != null && report.playback().plotted() > 0;
        page.append("""
                <section class='doc-section' id='originals'>
                  <div class='sec-header-row'>
                    <h2 class='sec-title'>四、翻看观众原话</h2>
                    <div class='view-tablist' role='tablist' aria-label='自助查看方式'>
                      <button type='button' class='view-tab' role='tab' id='tab-cloud' aria-controls='words' aria-selected='true'>热词云</button>""");
        if (timeline) page.append("""
                      <button type='button' class='view-tab' role='tab' id='tab-timeline' aria-controls='timeline' aria-selected='false' tabindex='-1'>弹幕时间轴</button>""");
        page.append("""
                    </div>
                  </div>
                  <div role='tabpanel' id='words' aria-labelledby='tab-cloud' tabindex='0'>
                    <div class='wc-toolbar-top'>
                      <button type='button' class='btn-outline' id='toggle-rank' aria-pressed='false' hidden>""")
                .append(RANK).append("""
                        <span>切到词频排行</span>
                      </button>
                    </div>
                    <div class='wc-stage' id='wc-canvas'>
                      <svg class='wc-svg word-cloud' id='wc-svg' aria-label='观众热词云' role='group'></svg>
                      <div class='wc-tooltip' id='wc-tooltip' hidden></div>
                    </div>
                    <div id='wc-rank' class='rank-list-inner' hidden></div>
                    <p class='search-coverage muted' hidden></p>
                    <div class='kw-idle-strip' id='kw-idle'>
                      <button type='button' class='btn-outline' id='show-all' aria-controls='kw-feed' aria-expanded='false' hidden></button>
                    </div>
                    <div class='kw-feed-box' id='kw-feed' hidden>
                      <div class='kw-toolbar'>""");
        searchInput(page);
        filters(page,report);
        page.append("""
                        <div class='kw-status-right'>
                          <span id='kw-info' role='status'></span>
                          <button type='button' class='btn-outline' id='collapse-feed'>收起原话列表</button>
                        </div>
                      </div>
                      <div class='kw-results result-list' tabindex='0' aria-label='观众原话'></div>
                    </div>
                  </div>""");
        if (timeline) page.append("""
                  <div role='tabpanel' id='timeline' class='tl-inner' aria-labelledby='tab-timeline' tabindex='0' hidden>
                    <div class='tl-meta-line'></div>
                    <div class='tl-chart-wrap' tabindex='0' aria-label='弹幕热度分布图'></div>
                    <div class='tl-pills-row'></div>
                    <div id='peak-detail' hidden></div>
                  </div>""");
        page.append("</section>");
    }

    private static void boundary(StringBuilder page, FeedbackReportJson report) {
        page.append("<footer class='boundary-footer'><strong>统计范围与边界说明</strong><p>")
                .append(escape(range(report))).append("（北京时间）");
        String records=sourceCounts(report,true,"、");
        if(!records.isEmpty())page.append("内，分析纳入 ").append(records);
        var unread = new ArrayList<String>();
        if (report.scope().get("sources") instanceof List<?>) {
            if (!reads(report, Source.COMMENT)) unread.add("评论");
            if (!reads(report, Source.DANMAKU)) unread.add("弹幕");
        }
        String disclosure = FeedbackChatSummary.visionFallbackDisclosure(report);
        if (report.videoDetails() == null && disclosure.isEmpty()) unread.add("视频画面");
        if (!unread.isEmpty()) {
            page.append("。本次未读取");
            if (unread.size() == 1) page.append(unread.get(0));
            else page.append(String.join("、", unread.subList(0, unread.size()-1)))
                    .append("与").append(unread.get(unread.size()-1));
        }
        if(report.videoDetails()!=null && !report.videoDetails().sampledAtMs().isEmpty()){
            page.append("。参考 ").append(report.videoDetails().sampledAtMs().size()).append(" 帧视频画面");
        }
        page.append("。");
        if (!disclosure.isEmpty()) page.append(escape(disclosure));
        page.append("报告反映这段时间的留言与已确认讨论，未覆盖后台播放量及观众留存。</p></footer>");
    }

    private static String number(int value) {
        return String.format(Locale.ROOT, "%02d", value);
    }

    private static String playbackTime(long millis) {
        long seconds = millis / 1000;
        return String.format(Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60);
    }

    private static boolean hasText(String value) {
        return value != null && !value.isBlank();
    }

    private static String escape(String value) {
        return Objects.toString(value, "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace("\"", "&quot;").replace("'", "&#39;");
    }
}
