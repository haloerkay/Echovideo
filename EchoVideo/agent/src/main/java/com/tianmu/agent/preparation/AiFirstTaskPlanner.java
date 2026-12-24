package com.tianmu.agent.preparation;

import com.tianmu.agent.application.PreparationContextResolver.PlannerContext;
import com.tianmu.agent.application.ResourceSelection;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AnalysisContract.Source;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.query.VideoPagePort;
import java.time.*;
import java.time.temporal.TemporalAdjusters;
import java.util.*;
import java.util.function.LongFunction;
import java.util.regex.Pattern;

/** Converts an untrusted plan into an executable specification using authorized host facts. */
final class AiFirstTaskPlanner {
    private static final Set<String> ANALYSIS = Set.of("audience-report", "comment-analysis", "danmaku-analysis",
            "video-content", "video-metrics");
    private static final Set<String> DRAFTS = Set.of("smart-comment", "smart-danmaku");
    private static final String DATE = "(?:\\d{4}[-年/])?\\d{1,2}(?:[-月./])\\d{1,2}(?:日|号)?";
    private static final Pattern ONE_SIDED = Pattern.compile("(?:从|自)\\s*" + DATE
            + "(?:[ T]+\\d{1,2}:\\d{2}(?::\\d{2})?)?\\s*(?:开始|起|以来)?(?=[，。；！？,;!?]|$)");
    private static final Pattern END = Pattern.compile("(?:到|至)(?:今|现在|目前|当下|截稿|发稿|"
            + DATE + ")|(?:为止|截至|截止到?)");
    private static final Pattern MONTH_DAY_SPAN = Pattern.compile(
            "(?<![\\d年])([1-9][0-9]?)月([1-9][0-9]?)(?:日|号)?\\s*(?:到|至|～|~|—|-)\\s*"
            + "([1-9][0-9]?)月([1-9][0-9]?)(?:日|号)?(?![0-9])");
    private static final Pattern SPECIFIED_YEAR = Pattern.compile("(?:去年|前年|上年|明年|后年|\\d{4}\\s*(?:年|[-./]))");
    private static final Pattern TOP_COMMENT = Pattern.compile(
            "(?:点?赞(?:数|量)?(?:最多|最高)|最高赞|最多赞|最赞)(?:的)?(?:那|这|第)?(?:一|1)?(?:条|评论|热评|留言|原话)");
    private static final String RANKED_COUNT_TOKEN = "(?<![0-9〇零一二两三四五六七八九十])([1-9]|1[0-9]|20|[一二两三四五六七八九]|十[一二三四五六七八九]?|二十)(?![0-9〇零一二两三四五六七八九十])";
    private static final String RANKED_CUE = "(?:热评|点?赞(?:数|量)?(?:最多|最高)|获赞(?:最多|最高)|最高赞|最多赞|最赞|高赞|最热|热门)";
    private static final String RANKED_COUNT_PREFIX = RANKED_CUE + "(?:的\\s*)?"
            + "(?:(?:评论|热评)?\\s*[,，、:]?\\s*(?:请\\s*)?(?:列出|展示|给我|显示)?\\s*前\\s*)?";
    private static final String RANKED_COUNT_SUFFIX = "\\s*(?:条|则|句)(?!\\s*(?:回复|弹幕))";
    private static final Pattern TOP_N_RANKED_COMMENT = Pattern.compile(
            RANKED_COUNT_PREFIX + RANKED_COUNT_TOKEN + RANKED_COUNT_SUFFIX
            + "|(?:前\\s*)?" + RANKED_COUNT_TOKEN + "\\s*(?:条|则|句)\\s*(?:的\\s*)?" + RANKED_CUE);
    private static final Pattern OUT_OF_RANGE_RANKED_COUNT = Pattern.compile(
            RANKED_COUNT_PREFIX + "(?:[0-9]+|[一二两三四五六七八九十百千万]+)" + RANKED_COUNT_SUFFIX
            + "|(?:前\\s*)?(?:[0-9]+|[一二两三四五六七八九十百千万]+)\\s*(?:条|则|句)\\s*(?:的\\s*)?" + RANKED_CUE);
    private static final Pattern BROAD_FEEDBACK = Pattern.compile(
            "不要|不用|别看|不看|排除|忽略|除了|除开|整体|全量|总体|所有|全部|趋势|分布|归纳|汇总|分类|总结|主要观点|主要讨论|主要话题");
    private static final Pattern DAY_WORD = Pattern.compile("昨天|昨日|前天|明天|后天|(?:上周|上礼拜)[一二三四五六日天]");
    private static final Pattern OTHER_CALENDAR_DATES = Pattern.compile("今天|今日|上周|上礼拜|上月|上个月|本月|这个月");
    private static final Pattern NUMERIC_DATE = Pattern.compile("(?<!\\d)(\\d{4})[-/.](\\d{1,2})[-/.](\\d{1,2})(?!\\d)");
    private static final Pattern PUBLICATION_DATE = Pattern.compile(
            "(?:昨天|上周|" + DATE + ")\\s*(?=(?:发布的|投稿的|上传的|发的))");
    private static final Pattern THROUGH_NOW = Pattern.compile(
            "(\\d{4}-\\d{2}-\\d{2})(?:[ T](\\d{2}:\\d{2}(?::\\d{2})?))?\\s*(?:(?:到|至)\\s*(?:现在|目前|如今|今)|至今|以来)");
    private static final Pattern CLOCK_TIME = Pattern.compile("\\d{1,2}:\\d{2}|\\d{1,2}点");
    private static final Pattern MARKED_PLAYBACK_CLOCK = Pattern.compile(
            "(?:播放(?:区间|范围|位置)?|片段|画面)\\s*(?:从|在)?\\s*"
                    + "\\d{1,3}:\\d{2}\\s*(?:到|至|~|～|—|-)\\s*\\d{1,3}:\\d{2}(?![\\d:])");
    private static final Pattern SOURCE_CHANGE = Pattern.compile(
            "评论|弹幕|(?:只|仅|单)(?:看|读|分析|读取|要)|不(?:看|读|用|要|需要)|别看|排除|换成");
    private final TaskMeaning meaning;

    AiFirstTaskPlanner(TaskMeaning meaning) {
        this.meaning = meaning;
    }

    record Outcome(IntentRecognition recognition, Specification specification, String clarification, String reason) {}
    private record Target(long id, String provenance, Long durationMs, Instant publishedAt) {
        static Target fromPage(long id, String provenance, VideoPagePort.Page page) {
            if (page == null || !Long.toString(id).equals(page.videoId()))
                return new Target(id, provenance, null, null);
            return new Target(id, provenance, page.durationMs(), page.publishedAt());
        }
    }

    static List<Long> explicitVideoIds(String query) {
        return DanmakuTarget.matcher(query).results().map(match -> {
            try {
                long id = Long.parseLong(match.group(1));
                if (id > 0) return id;
            } catch (NumberFormatException ignored) {
                // Out-of-range numeric text cannot identify a video.
            }
            throw new AgentException("INVALID_REQUEST", "Invalid explicit video ID");
        }).distinct().toList();
    }

    Outcome resolve(Input input, PreparationPlan plan, PlannerContext context, Long explicit,
                    LongFunction<VideoPagePort.Page> pageLookup) {
        var recognition = IntentCandidateCatalog.validate(input,
                new IntentRecognition(Intent.UNKNOWN, plan.primary(), plan.related(), input.intentCandidates()));
        var candidates = context.candidates().items();
        var matched = plan.matchedVideoIds();
        var available = new HashMap<Long, VideoSearchPort.Candidate>();
        for (var candidate : candidates) available.put(Long.parseLong(candidate.videoId()), candidate);
        if (matched.size() == 1 && !available.containsKey(matched.get(0))) {
            var trusted = target(input, context, explicit, List.of(), available, plan.continuePriorFocus());
            if (trusted != null && trusted.id() == matched.get(0)) matched = List.of();
        }
        if (!available.keySet().containsAll(matched))
            return clarify(recognition, "没能确认是哪条视频，请提供视频号或完整片名。", "INVALID_VIDEO_MATCH");

        String primary = plan.primary();
        boolean analysis = ANALYSIS.contains(primary);
        boolean draft = DRAFTS.contains(primary);
        var prior = input.memory().focus();
        String priorRef = prior == null ? null : prior.referenceVideoId();
        boolean validPrior = priorRef != null && priorRef.matches("[1-9][0-9]{0,18}");
        boolean continuingPrior = explicit == null && plan.continuePriorFocus() && validPrior
                && (matched.isEmpty() || matched.equals(List.of(Long.valueOf(priorRef))));
        var unique = explicit == null && !continuingPrior && context.filteredCandidates() && (analysis || draft)
                ? VideoDiscovery.groundedUnique(input.query(), input.businessDate(), context.candidates())
                : Optional.<Long>empty();
        if (!continuingPrior && (analysis || draft)) {
            if (unique.isPresent()) matched = List.of(unique.get());
            if (explicit == null && unique.isEmpty() && context.filteredCandidates() && (context.candidates().hasMore() || candidates.size() > 1)) {
                String question = candidates.isEmpty() ? "找到了不止一条可能的视频，请补充完整片名或视频号。"
                        : ResourceSelection.candidateQuestion(candidates, context.candidates().hasMore());
                return clarify(recognition, question, "AMBIGUOUS_TARGET");
            }
            if (explicit == null && matched.size() > 1)
                return clarify(recognition, ResourceSelection.candidateQuestion(matched.stream().map(available::get).toList(), false),
                        "AMBIGUOUS_TARGET");
            if (explicit == null && unique.isEmpty() && !context.matchingPage()) {
                var suggested = matched.isEmpty() ? null : available.get(matched.get(0));
                if (context.filteredCandidates() && candidates.size()==1) suggested=candidates.get(0);
                boolean unconfirmed = suggested != null && !VideoDiscovery.confirmedTitle(
                        input.query(),input.businessDate(),suggested.title());
                if (unconfirmed || !context.filteredCandidates() && VideoDiscovery.shortLatinTitle(input.query()).isPresent()) {
                    String question = ResourceSelection.unconfirmedTitleQuestion(candidates, suggested, context.candidates().hasMore());
                    return clarify(recognition, question, "INVALID_VIDEO_MATCH");
                }
            }
        }

        var target = target(input, context, explicit, matched, available, plan.continuePriorFocus());
        boolean resolvedExplicitVideo = explicit != null && target != null && (analysis || draft)
                && (plan.issue() == ClarificationIssue.AMBIGUOUS_TARGET || plan.issue() == ClarificationIssue.MISSING_FIELDS)
                && (plan.missingFields().isEmpty() || plan.missingFields().equals(List.of("video_id")));
        if (plan.needsClarification() && !resolvedExplicitVideo
                && !(unique.isPresent() && plan.issue()==ClarificationIssue.AMBIGUOUS_TARGET
                && plan.missingFields().isEmpty()) && !(target != null && plan.issue() == ClarificationIssue.MISSING_FIELDS
                && plan.missingFields().equals(List.of("video_id")) && (analysis || draft)))
            return clarify(recognition, plan.clarificationQuestion(), plan.issue().name());
        if ("unknown".equals(primary))
            return clarify(recognition, "你想让我查什么，或帮你完成哪项工作？", "UNKNOWN_GOAL");
        if ("report-query".equals(primary) || "video-discovery".equals(primary)) {
            var fields = new LinkedHashMap<String, Object>();
            fields.put("selection_required", false);
            fields.put("report_reference_required", "report-query".equals(primary));
            boolean historicalQuotes = "report-query".equals(primary) && ResourceSelection.requestsQuotes(input.query());
            fields.put("historical_quotes_requested", historicalQuotes);
            if (historicalQuotes) {
                Long likes = ResourceSelection.exactHistoricalLikes(input.query());
                if (likes != null) fields.put("historical_quote_likes", likes);
                else {
                    Integer top = ResourceSelection.topLikedHistoricalQuotes(input.query());
                    if (top != null) fields.put("historical_quote_top_liked", top);
                }
            }
            if (target != null) fields.put("video_id", target.id());
            return ready(recognition, new Specification("resource.lookup", fields, Map.of()));
        }
        if (!analysis && !draft) return ready(recognition, new Specification("unclassified", Map.of(), Map.of()));

        if (target == null) {
            String question = candidates.isEmpty() ? "你想分析哪条视频？请告诉我视频号或片名。"
                    : "尚未找到可确定的目标视频。请搜索作品、浏览全部视频或提供视频号。";
            return clarify(recognition, question, "MISSING_VIDEO");
        }
        if (draft) return draft(input, recognition, target);
        if (plan.sources().isEmpty())
            return clarify(recognition, "你想看评论、弹幕还是视频画面？", "MISSING_SOURCES");
        long id = target.id();
        boolean report = plan.deliveryMode() == DeliveryMode.REPORT;
        var inheritedSources = refreshSources(input, plan, id);
        Set<Source> sources;
        try {
            sources = AnalysisSourceSelection.confirmPlannedSources(input.query(), inheritedSources, report);
        } catch (AgentException invalid) {
            if (!"AMBIGUOUS_ANALYSIS_SOURCES".equals(invalid.code())) throw invalid;
            return clarify(recognition, invalid.getMessage(), invalid.code());
        }
        boolean text = sources.contains(Source.COMMENT) || sources.contains(Source.DANMAKU);
        if (text && !input.scope().videoIds().contains(id))
            throw new AgentException("FORBIDDEN", "Feedback access requires author permission for the selected video");

        PlanPlaybackRange playback;
        try {
            playback = sources.contains(Source.VIDEO) ? playback(input, plan, target, report, pageLookup) : null;
        } catch (IllegalArgumentException invalid) {
            return clarify(recognition, "请给出片长内的播放起止位置，单次最多看 120 秒。", "INVALID_PLAYBACK_RANGE");
        }

        boolean screenTextOnly = "video-content".equals(primary) && sources.equals(Set.of(Source.VIDEO))
                && !report && playback != null && plan.screenTextOnly();
        var reading = new AnalysisContract(sources, report,
                playback == null ? null : playback.startMs(), playback == null ? null : playback.endMs(),
                plan.forceReanalysis(), plan.reportFocus(), sources.contains(Source.VIDEO) && plan.forceVideoRefresh(), screenTextOnly);
        var provenance = new LinkedHashMap<String, String>();
        provenance.put("video_id", target.provenance());
        provenance.put("sources", !sources.equals(inheritedSources) ? "reading_scope_policy"
                : sources.equals(plan.sources()) ? "ai_planner" : "prior_focus_refresh");
        if (report) provenance.put("report_template", "skill_default");
        if (!text) {
            var fields = new LinkedHashMap<String, Object>();
            fields.put("video_id", id);
            if (playback != null) {
                fields.put("start_ms", playback.startMs());
                fields.put("end_ms", playback.endMs());
            }
            return ready(recognition, new Specification("video.content", fields, provenance, reading));
        }
        DanmakuTypes.Query dates;
        try {
            dates = feedbackRange(input, plan.timeRange(), target, playback != null, pageLookup);
        } catch (AgentException invalid) {
            if (!"DATE_OUT_OF_RANGE".equals(invalid.code())) throw invalid;
            return clarify(recognition, TaskTimeText.REPORT_TIME_GUIDANCE, "INVALID_TIME_RANGE");
        } catch (IllegalArgumentException | DateTimeException invalid) {
            return clarify(recognition, "请确认你要统计反馈的开始和结束时间，例如昨天或过去 7 天。", "INVALID_TIME_RANGE");
        }
        if ("video-metrics".equals(primary) && reading.sources().equals(Set.of(Source.DANMAKU))
                && !report && dates.start().equals(dates.start().toLocalDate().atStartOfDay())
                && dates.end().equals(dates.start().plusDays(1))) {
            return ready(recognition, new Specification("video.metric",
                    Map.of("video_id", id, "date", dates.start().toLocalDate().toString(), "metric", "bullet_count"),
                    provenance, reading));
        }
        String type = report || reading.sources().size() > 1 ? "audience.report"
                : reading.includes(Source.COMMENT) ? "comments.analysis" : "danmaku.overview";
        // Only the creator's words can request a ranking. A model-generated focus is insufficient.
        if (type.equals("comments.analysis")) {
            requestedRankedCommentCount(input.query()).ifPresent(count -> {
                provenance.put("comment_ranking", "user_input");
                if (count > 1) provenance.put("comment_ranking_count", Integer.toString(count));
            });
        }
        provenance.put("start", dates.allTime() ? "skill_default" : "ai_planner");
        provenance.put("end", dates.allTime() ? "request_time" : "ai_planner");
        return ready(recognition, new Specification(type, DanmakuReportTask.specification(dates).conditions(), provenance, reading));
    }

    private static Target target(Input input, PlannerContext context, Long explicit, List<Long> matched,
                                 Map<Long, VideoSearchPort.Candidate> available, boolean continuePrior) {
        var page = input.memory().environment();
        var prior = input.memory().focus();
        Long pageId = page == null ? null : Long.valueOf(page.videoId());
        if (explicit != null)
            return Target.fromPage(explicit, "user_input", context.pageMetadata());
        if (matched.size() == 1) {
            long id = matched.get(0);
            var candidate = available.get(id);
            return new Target(id, "owned_candidate", candidate.durationMs(), candidate.publishedAt());
        }
        if (continuePrior && prior != null && prior.referenceVideoId() != null) {
            long id = Long.parseLong(prior.referenceVideoId());
            if (!input.scope().readableVideoIds().contains(id))
                throw new AgentException("FORBIDDEN", "Previously discussed video is outside the authenticated scope");
            return Target.fromPage(id, "prior_focus", context.pageMetadata());
        }
        return pageId != null && context.matchingPage() ? Target.fromPage(pageId, "page_context", context.pageMetadata()) : null;
    }

    private Outcome draft(Input input, IntentRecognition recognition, Target target) {
        if (!input.scope().videoIds().contains(target.id()))
            throw new AgentException("FORBIDDEN", "Draft generation requires author permission");
        var targetPage = new RequestContext(Long.toString(target.id()));
        try {
            var spec = meaning.resolve(input.query(), input.businessDate(), input.requestedAt(), targetPage);
            if ("creator.draft".equals(spec.type()) && Objects.equals(target.id(), spec.conditions().get("video_id")))
                return ready(recognition, spec);
        } catch (AgentException invalid) {
            if (!"AMBIGUOUS_ANALYSIS_SOURCES".equals(invalid.code())) throw invalid;
            return clarify(recognition, invalid.getMessage(), "DRAFT_DETAILS_REQUIRED");
        }
        return clarify(recognition, "你想为这个视频起草评论，还是起草一条带播放位置的弹幕？", "DRAFT_DETAILS_REQUIRED");
    }

    private static Set<Source> refreshSources(Input input, PreparationPlan plan, long id) {
        var prior = input.memory().focus();
        if (!plan.continuePriorFocus() || !plan.forceReanalysis() || plan.deliveryMode() != DeliveryMode.REPORT
                || prior == null || !Long.toString(id).equals(prior.referenceVideoId())
                || prior.task() == null || prior.task().reading() == null) return plan.sources();
        String query = AnalysisSourceSelection.stripMixedSecondaryClauses(input.query());
        if (!(query.contains("留言") || query.contains("反馈")) || SOURCE_CHANGE.matcher(query).find()) return plan.sources();
        var inherited = EnumSet.copyOf(plan.sources());
        inherited.addAll(prior.task().reading().textSources());
        return inherited;
    }

    private static DanmakuTypes.Query feedbackRange(Input input, PlanTimeRange candidate, Target target,
                                                    boolean hasPlayback, LongFunction<VideoPagePort.Page> pageLookup) {
        long id = target.id();
        String text = TaskTimeText.withoutQuotedText(input.query());
        text = PUBLICATION_DATE.matcher(text).replaceAll(" ");
        if (hasPlayback) text = MARKED_PLAYBACK_CLOCK.matcher(text).replaceAll(" ");
        text = TaskTimeText.stripNegatedTimeClauses(AnalysisSourceSelection.stripMixedSecondaryClauses(text));
        if (ONE_SIDED.matcher(text).find() && !END.matcher(text).find())
            throw new IllegalArgumentException("Missing end of feedback interval");
        var now = input.requestedAt().atZone(DanmakuTypes.ZONE).toLocalDateTime().withNano(0);
        var days = TaskTimeText.publicationDays(text);
        var requested = requestedFeedbackRange(TaskTimeText.withoutPublicationDays(text),
                input.businessDate(), now, id, hasPlayback);
        if (days.isPresent()) {
            Instant published = target.publishedAt();
            if (published == null && target.durationMs() == null) {
                try {
                    published = Target.fromPage(id, target.provenance(), pageLookup.apply(id)).publishedAt();
                } catch (AgentException unavailable) {
                    if (!Set.of("BUSINESS_TIMEOUT", "BUSINESS_UNAVAILABLE").contains(unavailable.code())) throw unavailable;
                }
            }
            if (published == null || TaskTimeText.hasAllTime(text))
                throw new IllegalArgumentException("Missing publication time or conflicting time scope");
            var start = published.atZone(DanmakuTypes.ZONE).toLocalDateTime().withNano(0);
            var anchored = new DanmakuTypes.Query(id, start, start.plusDays(days.getAsInt()));
            anchored.checkTime(input.requestedAt());
            if (requested != null && !requested.equals(anchored))
                throw new IllegalArgumentException("Conflicting publication and calendar ranges");
            requested = anchored;
        }
        if (requested == null && !TaskTimeText.hasAllTime(text) && TaskTimeText.hasVaguePublicationWindow(text))
            throw new IllegalArgumentException("Missing bounds for publication-relative feedback interval");
        boolean explicit = candidate != null && candidate.mode() == TimeMode.EXPLICIT;
        if (requested != null && !explicit)
            throw new IllegalArgumentException("Planner omitted the requested feedback interval");
        var start = explicit ? LocalDateTime.parse(candidate.start()) : DanmakuTypes.ALL_TIME_START;
        var end = explicit ? LocalDateTime.parse(candidate.end()) : now;
        if (explicit && start.equals(DanmakuTypes.ALL_TIME_START))
            throw new IllegalArgumentException("All time requires its dedicated mode");
        if (explicit && (end.toLocalTime().equals(LocalTime.of(23, 59, 59)) || end.toLocalTime().equals(LocalTime.of(23, 59)))
                && (!CLOCK_TIME.matcher(text).find()
                    || requested != null && requested.end().equals(end.toLocalDate().plusDays(1).atStartOfDay()))) {
            var nextDayStart = end.toLocalDate().plusDays(1).atStartOfDay();
            if (!nextDayStart.isAfter(now)) end = nextDayStart;
        }
        if (explicit && requested != null && !CLOCK_TIME.matcher(text).find()
                && start.equals(requested.start())
                && end.toLocalTime().equals(LocalTime.MIDNIGHT) && end.isAfter(start)
                && end.toLocalDate().plusDays(1).atStartOfDay().equals(requested.end())
                && !requested.end().isAfter(now)) {
            end = requested.end();
        }
        var query = new DanmakuTypes.Query(id, start, end);
        try {
            query.checkTime(input.requestedAt());
        } catch (AgentException invalid) {
            if (!explicit || !"DATE_OUT_OF_RANGE".equals(invalid.code())) throw invalid;
            var anchored = reanchorYearlessDates(text, input.businessDate(), query);
            if (anchored == null) throw invalid;
            anchored.checkTime(input.requestedAt());
            query = anchored;
        }
        if (requested != null && !requested.equals(query))
            throw new IllegalArgumentException("Planner feedback interval conflicts with the requested interval");
        return query;
    }

    private static DanmakuTypes.Query requestedFeedbackRange(String text, LocalDate date, LocalDateTime now,
                                                             long id, boolean hasPlayback) {
        // The calendar parser must see only the host-confirmed target, never an ID embedded in the text.
        String query = DanmakuTarget.matcher(text).replaceAll(" ");
        query = NUMERIC_DATE.matcher(query).replaceAll(match -> LocalDate.of(Integer.parseInt(match.group(1)),
                Integer.parseInt(match.group(2)), Integer.parseInt(match.group(3))).toString());
        query = DAY_WORD.matcher(query).replaceAll(match -> switch (match.group()) {
            case "昨天", "昨日" -> date.minusDays(1).toString();
            case "前天" -> date.minusDays(2).toString();
            case "明天" -> date.plusDays(1).toString();
            case "后天" -> date.plusDays(2).toString();
            default -> {
                char weekday = match.group().charAt(match.group().length() - 1);
                int dayIndex = "一二三四五六日天".indexOf(weekday);
                yield date.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY))
                        .minusWeeks(1).plusDays(Math.min(dayIndex, 6)).toString();
            }
        });
        query = TaskTimeText.replaceCurrentWeekDays(query, date);
        var calendar = OTHER_CALENDAR_DATES.matcher(query).results().toList();
        if (calendar.size() == 1 && !TaskTimeText.hasFeedbackDate(query) && (!CLOCK_TIME.matcher(query).find() || hasPlayback)
                && !TaskTimeText.hasAllTime(query)) {
            return switch (calendar.get(0).group()) {
                case "今天", "今日" -> new DanmakuTypes.Query(id, date.atStartOfDay(), now);
                case "上周", "上礼拜" -> {
                    var monday = date.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY)).atStartOfDay();
                    yield new DanmakuTypes.Query(id, monday.minusWeeks(1), monday);
                }
                case "本月", "这个月" -> new DanmakuTypes.Query(id, date.withDayOfMonth(1).atStartOfDay(), now);
                default -> {
                    var first = date.withDayOfMonth(1).atStartOfDay();
                    yield new DanmakuTypes.Query(id, first.minusMonths(1), first);
                }
            };
        }
        var throughNow = THROUGH_NOW.matcher(query).results().toList();
        if (throughNow.size() == 1 && !TaskTimeText.hasFeedbackDate(THROUGH_NOW.matcher(query).replaceAll(" "))
                && calendar.isEmpty() && !TaskTimeText.hasAllTime(query)) {
            var interval = throughNow.get(0);
            var start = LocalDate.parse(interval.group(1)).atTime(
                    interval.group(2) == null ? LocalTime.MIDNIGHT : LocalTime.parse(interval.group(2)));
            return new DanmakuTypes.Query(id, start, now);
        }
        if (!calendar.isEmpty() || TaskTimeText.hasFeedbackDate(query)
                || TaskTimeText.hasUnparsedWeekExpression(query)
                || !hasPlayback && CLOCK_TIME.matcher(query).find()) {
            var parsed = DanmakuReportTask.parse("视频" + id + " " + query, date, now.atZone(DanmakuTypes.ZONE));
            if (!parsed.allTime()) return parsed;
            throw new IllegalArgumentException("Could not resolve the requested feedback interval");
        }
        return null;
    }

    private static DanmakuTypes.Query reanchorYearlessDates(String query, LocalDate date, DanmakuTypes.Query proposed) {
        if (SPECIFIED_YEAR.matcher(query).find()
                || !proposed.start().toLocalTime().equals(LocalTime.MIDNIGHT)
                || !proposed.end().toLocalTime().equals(LocalTime.MIDNIGHT)) return null;
        var ranges = MONTH_DAY_SPAN.matcher(query).results().limit(2).toList();
        if (ranges.size() != 1) return null;
        var dates = ranges.get(0);
        var last = LocalDate.of(date.getYear(), Integer.parseInt(dates.group(3)), Integer.parseInt(dates.group(4)));
        if (last.isAfter(date)) last = last.minusYears(1);
        var first = LocalDate.of(last.getYear(), Integer.parseInt(dates.group(1)), Integer.parseInt(dates.group(2)));
        if (first.isAfter(last)) first = first.minusYears(1);
        var limit = last.plusDays(1);
        if (!MonthDay.from(first).equals(MonthDay.from(proposed.start()))
                || !MonthDay.from(limit).equals(MonthDay.from(proposed.end()))
                || first.getYear() - proposed.start().getYear() != limit.getYear() - proposed.end().getYear()) return null;
        return new DanmakuTypes.Query(proposed.videoId(), first.atStartOfDay(), limit.atStartOfDay());
    }

    private static PlanPlaybackRange playback(Input input, PreparationPlan plan, Target target, boolean report,
                                               LongFunction<VideoPagePort.Page> pageLookup) {
        String position = input.query().replaceAll(
                "(?<![第到至从前后\\d-])\\d{1,4}\\s*秒(?:钟)?(?:长)?的?(?=短?片子|短片|视频)", "");
        var raw = VideoContentTask.playbackBounds(position, target.id(), report);
        if (!position.equals(input.query()) && raw.isEmpty() && !VideoContentTask.currentSegmentRequested(position)
                && !position.matches("(?s).*\\d+\\s*(?:分|秒|[:：]).*")) return null;
        var bounds = plan.playbackRange();
        if (raw.isPresent()) {
            var range = raw.get();
            bounds = new PlanPlaybackRange(range.startMs(), range.endMs());
        }
        var page = input.memory().environment();
        if (bounds == null && VideoContentTask.currentSegmentRequested(input.query())) {
            if (page == null || !page.videoId().equals(Long.toString(target.id())) || page.playbackMs() == null
                    || page.playbackMs() < 1) throw new IllegalArgumentException("Missing current playback position");
            bounds = new PlanPlaybackRange(Math.max(0L, page.playbackMs() - 30_000L), page.playbackMs());
        }
        if (bounds == null) return null;
        Long duration = target.durationMs();
        if (duration == null) {
            var metadata = pageLookup.apply(target.id());
            if (metadata != null) duration = metadata.durationMs();
        }
        if (bounds.startMs() < 0 || bounds.endMs() <= bounds.startMs() || bounds.endMs() - bounds.startMs() > 120_000
                || duration != null && duration > 0 && bounds.endMs() > duration)
            throw new IllegalArgumentException("Invalid playback bounds");
        return bounds;
    }

    static OptionalInt requestedRankedCommentCount(String rawQuery) {
        if (rawQuery == null || rawQuery.isBlank()) return OptionalInt.empty();
        String question = java.text.Normalizer.normalize(
                TaskTimeText.withoutQuotedText(rawQuery), java.text.Normalizer.Form.NFKC);
        if (!(question.contains("评论") || question.contains("热评")) || BROAD_FEEDBACK.matcher(question).find()) {
            return OptionalInt.empty();
        }
        var explicit = TOP_N_RANKED_COMMENT.matcher(question);
        int best = 0;
        while (explicit.find()) {
            String token = explicit.group(1) != null ? explicit.group(1) : explicit.group(2);
            best = Math.max(best, parseRankedCount(token));
        }
        if (best > 0) return OptionalInt.of(best);
        if (OUT_OF_RANGE_RANKED_COUNT.matcher(question).find()) return OptionalInt.empty();
        return TOP_COMMENT.matcher(question).find() ? OptionalInt.of(1) : OptionalInt.empty();
    }

    private static int parseRankedCount(String token) {
        if (Character.isDigit(token.charAt(0))) return Integer.parseInt(token);
        if ("两".equals(token)) return 2;
        if ("二十".equals(token)) return 20;
        String digits = "零一二三四五六七八九";
        int ten = token.indexOf('十');
        if (ten < 0) return digits.indexOf(token.charAt(0));
        return 10 + (ten == token.length() - 1 ? 0 : digits.indexOf(token.charAt(ten + 1)));
    }

    private static Outcome ready(IntentRecognition recognition, Specification task) {
        return new Outcome(recognition, task, null, "NONE");
    }

    private static Outcome clarify(IntentRecognition recognition, String question, String reason) {
        return new Outcome(recognition, null, question, reason);
    }
}
