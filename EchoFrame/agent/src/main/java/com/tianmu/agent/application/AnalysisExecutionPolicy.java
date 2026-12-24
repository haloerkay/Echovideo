package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import java.util.*;
import static com.tianmu.agent.core.AnalysisContract.Source.*;

/** Application policy shared by discovery, execution admission and delivery. */
public final class AnalysisExecutionPolicy {
    private AnalysisExecutionPolicy() {}
    public static boolean permits(String tool, Specification spec) {
        if(tool.equals("read_video_transcript"))return spec!=null && spec.type().equals("video.transcript");
        if(spec!=null && spec.type().equals("video.transcript"))return Set.of("read_skill","ask_clarification","read_video_transcript").contains(tool);
        if(spec!=null && tool.equals("prepare_creator_interactions"))return false;
        if(spec!=null && spec.type().equals("resource.lookup"))return Set.of("read_skill","read_history","read_result","ask_clarification","search_my_videos","read_report","search_feedback").contains(tool);
        if(spec!=null && spec.type().equals("video.metric"))
            return tool.equals("read_skill") || tool.equals("ask_clarification")
                    || tool.equals("query_video_metrics") && spec.reading().includes(DANMAKU);
        if(spec!=null && spec.type().equals("creator.draft")) {
            var draft=(TaskConditions.Interaction)spec.typed();
            return switch(tool) {
                case "read_skill", "ask_clarification" -> true;
                case "analyze_video_content" -> spec.reading().includes(VIDEO);
                case "prepare_comment_draft" -> draft.kind().equals("COMMENT");
                case "prepare_danmaku_draft" -> draft.kind().equals("DANMAKU");
                case "analyze_feedback", "read_result" -> draft.feedback()!=null && !spec.reading().textSources().isEmpty();
                default -> false;
            };
        }
        if (spec == null || spec.analysis() == null) return true;
        var contract = spec.analysis();
        return switch (tool) {
            case "prepare_feedback_materials", "generate_feedback_report" -> contract.reportRequired() && !contract.textSources().isEmpty() && spec.typed() instanceof TaskConditions.Report;
            case "analyze_comments" -> contract.includes(COMMENT) && spec.typed() instanceof TaskConditions.Report && contract.reportRequired();
            case "analyze_danmaku" -> contract.includes(DANMAKU) && spec.typed() instanceof TaskConditions.Report && contract.reportRequired();
            case "analyze_feedback" -> !contract.textSources().isEmpty() && spec.typed() instanceof TaskConditions.Report
                    && Set.of("audience.report","danmaku.report","comments.analysis").contains(spec.type());
            case "create_feedback_report" -> contract.reportRequired() && !contract.textSources().isEmpty();
            case "prepare_comment_draft", "prepare_danmaku_draft" -> false;
            case "analyze_video_content" -> contract.includes(VIDEO);
            case "query_danmaku" -> contract.includes(DANMAKU) && "danmaku.overview".equals(spec.type());
            case "query_video_metrics" -> false;
            case "create_video_report" -> contract.reportRequired() && contract.sources().equals(Set.of(VIDEO));
            default -> true;
        };
    }
    public static void requireSource(Specification spec, AnalysisContract.Source source) {
        if (spec != null && spec.analysis() != null && !spec.analysis().includes(source))
            throw new AgentException("TASK_CONSTRAINT_VIOLATION", "This source is outside the frozen analysis request");
    }
    public static int maxTurns(Specification spec, int configured, int modelCalls) {
        return spec != null && Set.of("danmaku.report", "audience.report", "comments.analysis").contains(spec.type())
                ? Math.max(configured, Math.min(32, modelCalls - 1)) : configured;
    }
    public static void requireComplete(Specification spec, List<Evidence> evidence) {
        requireComplete(spec,evidence,List.of(),Set.of());
    }
    public static void requireComplete(Specification spec, List<Evidence> evidence,
                                       List<ToolExchange> exchanges, Set<String> registeredArtifacts) {
        if(spec.typed() instanceof TaskConditions.Transcript frozen) {
            if(evidence.size()!=1 || evidence.get(0).transcript()==null || !evidence.get(0).transcript().context().equals(frozen.context()))
                throw new AgentException("INVALID_EVIDENCE","Transcript answer requires one matching audio result");
        }
        if (spec.analysis() == null) { EvidencePresentation.requireKind(spec, evidence); return; }
        var required = spec.analysis();
        var covered = EnumSet.noneOf(AnalysisContract.Source.class);
        boolean videoFallback = false;
        for (Evidence item : evidence) {
            if(item.feedback()!=null){
                FeedbackTaskPolicy.require(spec,item.feedback().request());
                item.feedback().request().sources().forEach(s->covered.add(AnalysisContract.Source.valueOf(s.name())));
                var fallback = item.feedback().videoFallbackReason();
                if (fallback != null) {
                    boolean reportReady = registeredArtifacts.contains(item.id()) && exchanges.stream().anyMatch(exchange ->
                            "generate_feedback_report".equals(exchange.call().name())
                            && "generate_feedback_report".equals(exchange.result().tool())
                            && "READY".equals(exchange.result().data().get("status"))
                            && item.id().equals(exchange.result().evidenceId()) && exchange.result().data().containsKey("url"));
                    if (!reportReady || fallback != FeedbackVisionFallback.reason(spec,exchanges))
                        throw new AgentException("INVALID_EVIDENCE","Vision fallback requires a matching host receipt and a saved report");
                    videoFallback = true;
                } else if (item.feedback().request().grounding() == FeedbackAnalysis.Grounding.VIDEO_GROUNDED) covered.add(VIDEO);
            }
            if (item.videoContent() != null || item.transcript()!=null) covered.add(VIDEO);
            if (item.comments() != null) covered.add(COMMENT);
            if (item.data() != null) covered.add(DANMAKU);
            if (item.analysis() != null) {
                if (item.analysis().sources() == null) covered.add(DANMAKU);
                else covered.addAll(item.analysis().sources().selectedSources());
            }
        }
        if (!required.sources().containsAll(covered)) throw new AgentException("TASK_CONSTRAINT_VIOLATION", "Answer cites an unselected source");
        if(permits("analyze_feedback",spec) && spec.analysis()!=null && evidence.stream().noneMatch(e->e.feedback()!=null))
            throw new AgentException("INVALID_EVIDENCE","Feedback analysis requires a completed background analysis asset");
        var missing = EnumSet.copyOf(required.sources());
        missing.removeAll(covered);
        if (videoFallback) missing.remove(VIDEO);
        if (!missing.isEmpty()) throw new AgentException("INVALID_EVIDENCE", "Answer lacks a selected analysis source");
    }
    static int requiredRankedCommentCount(Specification spec) {
        if (spec == null || spec.provenance() == null) return 1;
        String raw = spec.provenance().get("comment_ranking_count");
        if (raw == null || raw.isBlank()) return 1;
        try {
            return Math.max(1, Integer.parseInt(raw));
        } catch (NumberFormatException ignored) {
            return 1;
        }
    }

    private static long contiguousRankedOriginalsRead(String id, List<ToolExchange> exchanges) {
        var spans = new ArrayList<long[]>();
        for (var exchange : exchanges) {
            var call = exchange.call();
            var result = exchange.result();
            var args = call.arguments();
            if (!"read_result".equals(call.name()) || !"read_result".equals(result.tool())
                    || !id.equals(result.evidenceId()) || !id.equals(args.get("result_id"))
                    || !"originals".equals(args.get("section")) || args.containsKey("topic_id")
                    || result.data().containsKey("error_code")) continue;
            if (!(args.getOrDefault("offset", 0) instanceof Number offsetNum)) continue;
            long start = offsetNum.longValue();
            if (start < 0 || !(result.data().get("originals") instanceof List<?> originals) || originals.isEmpty()) continue;
            boolean validRows = originals.stream()
                    .allMatch(item -> item instanceof Map<?, ?> row && row.get("text_preview") instanceof String);
            if (!validRows) continue;
            if (result.data().get("next_offset") instanceof Number next && next.longValue() != start + originals.size()) continue;
            spans.add(new long[]{start, start + originals.size()});
        }
        spans.sort(Comparator.comparingLong((long[] s) -> s[0]).thenComparingLong(s -> s[1]));
        long covered = 0;
        for (long[] span : spans) {
            if (span[0] > covered) break;
            covered = Math.max(covered, span[1]);
        }
        return covered;
    }

    /** Replay host-recorded exchanges so continuation recovery preserves read coverage without a second progress store. */
    public static void requireTopicsRead(Specification spec, List<Evidence> evidence, List<ToolExchange> exchanges) {
        if (spec.analysis() == null || spec.analysis().reportRequired()
                || !(spec.typed() instanceof TaskConditions.Report) || !permits("analyze_feedback", spec)) return;
        for (Evidence item : evidence) {
            if (item.feedback() == null) continue;
            // A completed, verified empty snapshot has no semantic topics to read. Non-empty
            // snapshots still require the same contiguous, host-recorded reading coverage.
            if (item.feedback().counts().total() == 0) continue;
            if (com.tianmu.agent.feedback.FeedbackCompression.RANKED_COMMENTS_VERSION.equals(item.feedback().request().rulesVersion())) {
                long requiredCount = Math.min(requiredRankedCommentCount(spec), item.feedback().counts().total());
                if (contiguousRankedOriginalsRead(item.id(), exchanges) < requiredCount)
                    throw new AgentException("INVALID_EVIDENCE",
                            "Read at least " + requiredCount + " ranked comments with read_result section=originals from offset 0 without topic_id before answering");
                continue;
            }
            int next = 0;
            boolean complete = false;
            boolean readTargetedOriginals = false;
            for (ToolExchange exchange : exchanges) {
                var call = exchange.call(); var result = exchange.result();
                if (item.id().equals(result.evidenceId()) && item.id().equals(call.arguments().get("result_id"))
                        && !result.data().containsKey("error_code")) {
                    if ("search_feedback".equals(call.name()) && "search_feedback".equals(result.tool())) {
                        readTargetedOriginals = true;
                    } else if ("read_result".equals(call.name()) && "read_result".equals(result.tool())
                            && "originals".equals(call.arguments().get("section"))) {
                        readTargetedOriginals = true;
                    }
                }
                if (!"read_result".equals(call.name()) || !"read_result".equals(result.tool())
                        || !item.id().equals(call.arguments().get("result_id")) || !item.id().equals(result.evidenceId())
                        || !"topics".equals(call.arguments().get("section"))) continue;
                Object offset = call.arguments().getOrDefault("offset", 0);
                if (!(offset instanceof Number start) || start.longValue() != next
                        || !(result.data().get("topics") instanceof List<?> topics)
                        || !(result.data().get("next_offset") instanceof Number end)
                        || end.longValue() != (long) next + topics.size()) continue;
                next = end.intValue();
                if (Boolean.TRUE.equals(result.data().get("complete"))) { complete = true; break; }
            }
            if (!complete && com.tianmu.agent.feedback.FeedbackCompression.quickChatVersion(item.feedback().request().rulesVersion())
                    && readTargetedOriginals) {
                complete = true;
            }
            if (!complete) throw new AgentException("INVALID_EVIDENCE", "Read all top-level feedback topics with read_result section=topics, starting at offset 0 and following next_offset, before answering");
        }
    }
}
