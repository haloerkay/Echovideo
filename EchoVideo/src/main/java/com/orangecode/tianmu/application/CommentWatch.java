package com.orangecode.tianmu.application;

import cn.hutool.core.util.IdUtil;
import com.orangecode.tianmu.common.ErrorCode;
import com.orangecode.tianmu.constants.SnowflakeConstant;
import com.orangecode.tianmu.exception.BusinessException;
import com.orangecode.tianmu.model.dto.video.CreateCommentRequest;
import com.orangecode.tianmu.model.vo.video.CommentResponse;
import com.orangecode.tianmu.service.CommentService;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Pattern;

@Service
public class CommentWatch {
    private static final int BATCH_SIZE = 32;
    private static final int PAGE_SIZE = 20;
    private static final int MAX_BATCH_MUTATION = 20;
    private static final Duration WINDOW = Duration.ofHours(72);
    private static final Duration GRACE_WINDOW = Duration.ofSeconds(10);
    private static final Set<String> THANKS = Set.of(
        "谢谢", "谢谢分享", "感谢分享", "感谢", "谢谢up", "感谢up",
        "太棒了", "讲得真好", "辛苦了", "thanks", "thank you");
    private static final String THANKS_DRAFT = "谢谢你的支持，很高兴这期视频对你有帮助！";
    private static final Pattern TRAILING_PUNCT = Pattern.compile("[\\p{P}\\p{Z}]+$");
    private static final String MANUAL_PRIORITY_ORDER = """
        CASE
            WHEN (LOWER(COALESCE(c.content,'')) LIKE '%http%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%微信%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%vx%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%v信%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%虚高%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%差评%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%垃圾%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%退%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%骗%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%投诉%'
                OR LOWER(COALESCE(c.content,'')) LIKE '%举报%') THEN 1
            WHEN (COALESCE(c.content,'') LIKE '%?%'
                OR COALESCE(c.content,'') LIKE '%？%'
                OR COALESCE(c.content,'') LIKE '%吗%'
                OR COALESCE(c.content,'') LIKE '%怎么%'
                OR COALESCE(c.content,'') LIKE '%请问%'
                OR COALESCE(c.content,'') LIKE '%为什么%'
                OR COALESCE(c.content,'') LIKE '%哪里%'
                OR COALESCE(c.content,'') LIKE '%求%'
                OR COALESCE(c.content,'') LIKE '%多少%') THEN 2
            WHEN CHAR_LENGTH(COALESCE(c.content,'')) > 600 THEN 3
            ELSE 4
        END ASC, i.comment_id DESC""";

    public record Counts(int failed, int manual, int draft, int history, int pending) {}
    public record GraceBatch(String batchKey, String graceEndsAt, List<String> commentIds, int count) {}
    public record Item(String commentId, String content, String state, String category,
                       String draft, String approvedText, String replyId,
                       String authorNickname, String createdAt,
                       boolean playerReplied, String playerReplyText, String playerReplyAt,
                       int sendAttempts, String failReason, String sendAfter) {}
    public record Page(boolean available, String videoTitle, boolean published, String state,
                       String endsAt, String nextRunAt, List<Item> items, String nextBefore,
                       String activeTab, Counts counts, List<GraceBatch> activeBatches,
                       boolean hasMore, int page) {}
    public record OverviewSummary(int activeVideoCount, int totalPendingCount, int totalFailedCount,
                                  int totalManualCount, int totalDraftCount) {}
    public record WatchedVideoItem(String videoId, String title, String coverUrl, double durationSeconds,
                                   String watchState, String watchEndsAt, int failedCount, int manualCount,
                                   int draftCount, String latestCommentAt) {}
    public record VideoOverview(boolean available, OverviewSummary summary, List<WatchedVideoItem> items) {}
    public record ReplyResult(String replyId, String commentId, String videoId, String content, String createdAt) {}
    public record BatchApproveInput(String commentId, String text) {}
    public record SkippedItem(String commentId, String reason) {}
    public record BatchApproveResult(int queuedCount, List<String> queuedIds, String graceEndsAt,
                                     List<SkippedItem> skippedItems, String batchKey) {
        public BatchApproveResult(int queuedCount, List<String> queuedIds, String graceEndsAt,
                                  List<SkippedItem> skippedItems) {
            this(queuedCount, queuedIds, graceEndsAt, skippedItems, graceEndsAt);
        }
    }
    public record BatchDismissResult(int dismissedCount, List<String> dismissedIds,
                                     String batchKey, String graceEndsAt) {
        public BatchDismissResult(int dismissedCount, List<String> dismissedIds) {
            this(dismissedCount, dismissedIds, null, null);
        }
    }
    public record BatchUndoResult(int revertedCount, int alreadySentCount, int skippedCount) {
        public BatchUndoResult(int revertedCount, int alreadySentCount) {
            this(revertedCount, alreadySentCount, 0);
        }
    }
    public record PendingImpact(int activePendingCount) {}
    public record StopResult(String state, int preservedPendingCount, int activeBatchCount) {}
    public record RetryResult(String commentId, String state, String replyId) {}
    public record AdoptionSummary(int directAdoptedCount, int editedAdoptedCount, int draftDismissedCount,
                                  int denominator, Double directAdoptionRate, Double editedAdoptionRate,
                                  Double dismissedRate, boolean sampleInsufficient) {}
    public record Delivery(long videoId, long commentId, int attempts, LocalDateTime sendAfter) {
        public Delivery(long videoId, long commentId, int attempts) {
            this(videoId, commentId, attempts, null);
        }
    }

    private record Video(long ownerId, String title, String description, int status, boolean deleted) {
        boolean published() { return status == 2 && !deleted; }
    }
    private record Plan(long ownerId, String state, LocalDateTime startedAt, LocalDateTime endsAt, LocalDateTime nextRunAt) {
        boolean active() { return state.equals("ACTIVE"); }
    }
    record VideoContext(String title, String description) {}
    record Pending(long commentId, String content) {}
    record ReviewBatch(LocalDateTime startedAt, LocalDateTime nextRunAt, VideoContext video, List<Pending> items) {}
    enum SuggestionType { REPLY, MANUAL }
    record Suggestion(SuggestionType type, String draft) {}
    private record Approval(String state, String category, String text, Long replyId, int attempts, LocalDateTime sendAfter) {}
    private record RawItem(long commentId, String content, String state, String category,
                           String draft, String approvedText, Long replyId,
                           int sendAttempts, LocalDateTime sendAfter,
                           String authorNickname, LocalDateTime createdAt) {}
    private record OwnerReply(long replyId, String content, LocalDateTime createdAt) {}
    private record ParsedApprove(long commentId, String reply) {}
    private record VideoOverviewRow(long videoId, String title, String coverUrl, double duration,
                                    String watchState, LocalDateTime watchEndsAt) {}
    private record VideoItemAgg(int failed, int manual, int draft, long latestPendingId, LocalDateTime latestAt) {}

    private static final class InvalidatedCommentException extends BusinessException {
        InvalidatedCommentException(String message) {
            super(ErrorCode.OPERATION_ERROR, message);
        }
    }

    private final JdbcTemplate db;
    private final CommentWatchInbox inbox;
    private final CommentService comments;
    private final ConcurrentHashMap<Long, LocalDateTime> lastAllocatedGraceEnd = new ConcurrentHashMap<>();

    public CommentWatch(JdbcTemplate db, CommentWatchInbox inbox, CommentService comments) {
        this.db = db;
        this.inbox = inbox;
        this.comments = comments;
    }

    public Page view(long actor, long videoId, Long before) {
        return view(actor, videoId, before, null, null, null, null);
    }

    public Page view(long actor, long videoId, Long before, String tab, Integer page,
                     Boolean hidePlayerReplied, String historyFilter) {
        Video video = requireOwner(videoId, actor, false);
        Plan plan = inbox.enabled() ? plan(videoId) : null;
        if (plan == null || plan.ownerId() != actor) {
            return new Page(inbox.enabled(), video.title(), video.published(), "NONE", null, null,
                List.of(), null, "manual", new Counts(0, 0, 0, 0, 0), List.of(), false, 1);
        }

        Counts counts = countsForVideo(videoId);
        List<GraceBatch> activeBatches = activeBatchesForVideo(videoId);
        String activeTab = resolveTab(tab, counts);

        List<RawItem> rawRows;
        int pageNum = 1;
        if (tab == null && page == null) {
            rawRows = db.query("""
                SELECT i.comment_id,c.content,i.state,i.category,i.draft,i.approved_text,i.reply_id,
                       i.send_attempts,i.send_after,u.nickname,c.create_time
                FROM comment_watch_item i
                LEFT JOIN comment c ON c.comment_id=i.comment_id AND c.video_id=i.video_id
                LEFT JOIN `user` u ON u.user_id=c.user_id
                WHERE i.video_id=? AND i.comment_id<? ORDER BY i.comment_id DESC LIMIT ?
                """, (r, n) -> mapRawItem(r), videoId, before == null ? Long.MAX_VALUE : before, PAGE_SIZE + 1);
        } else {
            pageNum = page == null ? 1 : page;
            if (pageNum < 1 || pageNum > 10000) throw new BusinessException(ErrorCode.PARAMS_ERROR);
            int offset = (pageNum - 1) * PAGE_SIZE;
            rawRows = queryTabItems(videoId, video.ownerId(), activeTab, Boolean.TRUE.equals(hidePlayerReplied), historyFilter, offset);
        }

        boolean hasMore = rawRows.size() > PAGE_SIZE;
        List<RawItem> slice = rawRows.subList(0, Math.min(PAGE_SIZE, rawRows.size()));
        List<Item> items = enrichItems(videoId, video.ownerId(), slice);
        String next = hasMore ? items.get(PAGE_SIZE - 1).commentId() : null;
        return new Page(true, video.title(), video.published(), plan.state(),
            formatUtc(plan.endsAt()),
            plan.active() ? formatUtc(plan.nextRunAt()) : null,
            items, next, activeTab, counts, activeBatches, hasMore, pageNum);
    }

    public VideoOverview overview(long actor) {
        if (!inbox.enabled()) {
            return new VideoOverview(false, new OverviewSummary(0, 0, 0, 0, 0), List.of());
        }
        List<VideoOverviewRow> videos = db.query("""
            SELECT v.video_id,v.title,v.cover_url,v.duration,p.state,p.ends_at
            FROM video v
            JOIN comment_watch_plan p ON p.video_id=v.video_id AND p.owner_id=v.user_id
            WHERE v.user_id=? AND v.is_delete=0 AND v.status=2
              AND (p.state='ACTIVE'
                   OR (p.state IN ('ENDED','PAUSED','STOPPED')
                       AND EXISTS (SELECT 1 FROM comment_watch_item wi WHERE wi.video_id=v.video_id AND wi.state IN ('REVIEW','FAILED'))))
            """, (r, n) -> new VideoOverviewRow(
            r.getLong("video_id"),
            r.getString("title"),
            r.getString("cover_url"),
            r.getObject("duration") == null ? 0.0 : ((Number) r.getObject("duration")).doubleValue(),
            r.getString("state"),
            r.getObject("ends_at", LocalDateTime.class)), actor);

        if (videos.isEmpty()) {
            return new VideoOverview(true, new OverviewSummary(0, 0, 0, 0, 0), List.of());
        }

        List<Long> videoIds = videos.stream().map(VideoOverviewRow::videoId).toList();
        Map<Long, VideoItemAgg> aggMap = new HashMap<>();
        String inClause = placeholders(videoIds.size());
        db.query("""
            SELECT i.video_id,
                   SUM(CASE WHEN i.state='FAILED' THEN 1 ELSE 0 END) AS failed_count,
                   SUM(CASE WHEN i.state='REVIEW' AND i.category='MANUAL' THEN 1 ELSE 0 END) AS manual_count,
                   SUM(CASE WHEN i.state='REVIEW' AND i.category IN ('SUGGESTED','THANKS') THEN 1 ELSE 0 END) AS draft_count,
                   MAX(CASE WHEN i.state IN ('REVIEW','FAILED') THEN i.comment_id ELSE NULL END) AS latest_pending_id,
                   MAX(CASE WHEN i.state IN ('REVIEW','FAILED') THEN c.create_time ELSE NULL END) AS latest_pending_at,
                   MAX(c.create_time) AS latest_any_at
            FROM comment_watch_item i
            LEFT JOIN comment c ON c.comment_id=i.comment_id AND c.video_id=i.video_id
            WHERE i.video_id IN (""" + inClause + ") GROUP BY i.video_id",
            rs -> {
                LocalDateTime pendingAt = rs.getObject("latest_pending_at", LocalDateTime.class);
                LocalDateTime anyAt = rs.getObject("latest_any_at", LocalDateTime.class);
                Long latestPendingId = rs.getObject("latest_pending_id", Long.class);
                aggMap.put(rs.getLong("video_id"), new VideoItemAgg(
                    rs.getInt("failed_count"),
                    rs.getInt("manual_count"),
                    rs.getInt("draft_count"),
                    latestPendingId == null ? 0L : latestPendingId,
                    pendingAt != null ? pendingAt : anyAt));
            },
            videoIds.toArray());

        record SortEntry(WatchedVideoItem item, int rank, long latestPendingId, long videoId) {}
        List<SortEntry> entries = new ArrayList<>(videos.size());
        int activeVideoCount = 0;
        int totalFailed = 0;
        int totalManual = 0;
        int totalDraft = 0;
        for (VideoOverviewRow v : videos) {
            VideoItemAgg agg = aggMap.getOrDefault(v.videoId(), new VideoItemAgg(0, 0, 0, 0L, null));
            if ("ACTIVE".equals(v.watchState())) activeVideoCount++;
            totalFailed += agg.failed();
            totalManual += agg.manual();
            totalDraft += agg.draft();
            WatchedVideoItem item = new WatchedVideoItem(
                Long.toString(v.videoId()),
                v.title(),
                v.coverUrl(),
                v.duration(),
                v.watchState(),
                formatUtc(v.watchEndsAt()),
                agg.failed(),
                agg.manual(),
                agg.draft(),
                formatUtc(agg.latestAt()));
            entries.add(new SortEntry(item, priorityRank(agg.failed(), agg.manual(), agg.draft()), agg.latestPendingId(), v.videoId()));
        }
        entries.sort(Comparator.comparingInt(SortEntry::rank)
            .thenComparing(Comparator.comparingLong(SortEntry::latestPendingId).reversed())
            .thenComparing(Comparator.comparingLong(SortEntry::videoId).reversed()));

        List<WatchedVideoItem> sorted = entries.stream().map(SortEntry::item).toList();
        OverviewSummary summary = new OverviewSummary(
            activeVideoCount, totalFailed + totalManual + totalDraft, totalFailed, totalManual, totalDraft);
        return new VideoOverview(true, summary, sorted);
    }

    @Transactional
    public ReplyResult replyToComment(long actor, long commentId, long videoId, String content) {
        String trimmed = validateReplyText(content);
        Video video = requireOwner(videoId, actor, true);
        if (!video.published()) throw operation("只有公开稿件可以回复评论");
        var parent = db.queryForList("SELECT comment_id FROM comment WHERE video_id=? AND comment_id=?", Long.class, videoId, commentId);
        if (parent.isEmpty()) throw new BusinessException(ErrorCode.PARENT_COMMENT_NOT_EXISTS);

        long replyId = nextId();
        var request = new CreateCommentRequest();
        request.setVideoId(videoId);
        request.setParentCommentId(commentId);
        request.setUserId(actor);
        request.setContent(trimmed);
        CommentResponse resp = comments.createAuthorComment(request, replyId);
        String createdAt = (resp != null && resp.getCreateTime() != null)
            ? resp.getCreateTime().toInstant().toString()
            : formatUtc(now());
        return new ReplyResult(Long.toString(replyId), Long.toString(commentId), Long.toString(videoId), trimmed, createdAt);
    }

    @Transactional
    public void setEnabled(long actor, long videoId, boolean enabled) {
        requireFeature();
        Video video = requireOwner(videoId, actor, true);
        Plan current = plan(videoId);
        if (current != null && current.ownerId() != actor) throw missing();
        if (!enabled) {
            inbox.stop(videoId);
            return;
        }
        if (!video.published()) throw operation("只有公开稿件可以开启评论值守");
        LocalDateTime now = now();
        if (current != null && current.active() && now.isBefore(current.endsAt())) return;
        LocalDateTime end = now.plus(WINDOW);
        LocalDateTime firstRun = now.plusMinutes(5);
        if (current == null) {
            db.update("""
                INSERT INTO comment_watch_plan(video_id,owner_id,state,started_at,ends_at,next_run_at)
                VALUES (?,?,'ACTIVE',?,?,?)
                """, videoId, actor, now, end, firstRun);
        } else {
            db.update("""
                UPDATE comment_watch_plan SET state='ACTIVE',started_at=?,ends_at=?,next_run_at=? WHERE video_id=?
                """, now, end, firstRun, videoId);
        }
    }

    @Transactional
    public void approve(long actor, long videoId, long commentId, String text) {
        requireFeature();
        Video video = requireOwner(videoId, actor, true);
        Plan plan = plan(videoId);
        if (plan == null || plan.ownerId() != actor) throw missing();
        String reply = validateReplyText(text);
        Approval item = approval(videoId, commentId);
        if (item == null) throw missing();
        if (Set.of("APPROVED", "FAILED", "SENT").contains(item.state())) {
            if (!reply.equals(item.text())) throw operation("已确认的回复正文不能修改");
            if (!item.state().equals("FAILED")) return;
        } else if (!item.state().equals("REVIEW")) {
            throw operation("这条评论当前无法确认");
        }
        if (!video.published() || plan.state().equals("STOPPED")) throw operation("这条评论当前无法发送");
        long replyId = item.replyId() != null ? item.replyId() : nextId();
        LocalDateTime sendAt = now();
        if (item.sendAfter() != null && sendAt.equals(item.sendAfter().truncatedTo(ChronoUnit.MILLIS))) {
            sendAt = sendAt.minus(1, ChronoUnit.MILLIS);
        }
        db.update("""
            UPDATE comment_watch_item SET state='APPROVED',approved_text=?,reply_id=?,send_attempts=0,
                send_after=? WHERE video_id=? AND comment_id=?
            """, reply, replyId, sendAt, videoId, commentId);
    }

    @Transactional
    public void dismiss(long actor, long videoId, long commentId) {
        requireFeature();
        requireOwner(videoId, actor, true);
        Plan plan = plan(videoId);
        if (plan == null || plan.ownerId() != actor) throw missing();
        if (db.update("""
            UPDATE comment_watch_item SET state='DISMISSED',send_after=NULL
            WHERE video_id=? AND comment_id=? AND state IN ('REVIEW','FAILED')
            """, videoId, commentId) == 0) throw operation("这条评论当前无法忽略");
    }

    @Transactional
    public BatchApproveResult batchApprove(long actor, long videoId, List<BatchApproveInput> items) {
        requireFeature();
        if (items == null || items.isEmpty() || items.size() > MAX_BATCH_MUTATION) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "批量发送每次须选择 1 至 20 条评论");
        }
        List<ParsedApprove> parsed = new ArrayList<>(items.size());
        Set<Long> seen = new LinkedHashSet<>();
        for (BatchApproveInput input : items) {
            if (input == null) throw new BusinessException(ErrorCode.PARAMS_ERROR);
            long cid = parseId(input.commentId());
            if (!seen.add(cid)) throw new BusinessException(ErrorCode.PARAMS_ERROR, "包含重复的评论 ID");
            parsed.add(new ParsedApprove(cid, validateReplyText(input.text())));
        }

        Video video = requireOwner(videoId, actor, true);
        Plan plan = plan(videoId);
        if (plan == null || plan.ownerId() != actor) throw missing();
        if (!video.published() || plan.state().equals("STOPPED")) throw operation("当前无法批量发送回复");

        LocalDateTime graceEnd = null;
        List<String> queuedIds = new ArrayList<>();
        List<SkippedItem> skippedItems = new ArrayList<>();
        for (ParsedApprove entry : parsed) {
            Approval item = approval(videoId, entry.commentId());
            if (item == null) throw missing();
            if ("MANUAL".equals(item.category())) {
                throw operation("需人工处理评论不支持批量发送");
            }
            if (!commentExists(videoId, entry.commentId())) {
                inbox.commentDeleted(videoId, entry.commentId());
                skippedItems.add(new SkippedItem(Long.toString(entry.commentId()), "DELETED"));
                continue;
            }
            if (ownerReplied(videoId, entry.commentId(), video.ownerId())) {
                inbox.commentDeleted(videoId, entry.commentId());
                skippedItems.add(new SkippedItem(Long.toString(entry.commentId()), "PLAYER_REPLIED"));
                continue;
            }
            if (!"REVIEW".equals(item.state()) || !Set.of("SUGGESTED", "THANKS").contains(item.category())) {
                throw operation("包含当前无法批量确认的评论");
            }
            if (graceEnd == null) {
                graceEnd = allocateUniqueGraceEnd(videoId, now());
            }
            long replyId = item.replyId() != null ? item.replyId() : nextId();
            db.update("""
                UPDATE comment_watch_item SET state='APPROVED',approved_text=?,reply_id=?,send_attempts=0,
                    send_after=? WHERE video_id=? AND comment_id=?
                """, entry.reply(), replyId, graceEnd, videoId, entry.commentId());
            queuedIds.add(Long.toString(entry.commentId()));
        }

        String graceToken = queuedIds.isEmpty() ? null : formatUtc(graceEnd);
        return new BatchApproveResult(
            queuedIds.size(),
            List.copyOf(queuedIds),
            graceToken,
            List.copyOf(skippedItems),
            graceToken);
    }

    @Transactional
    public BatchDismissResult batchDismiss(long actor, long videoId, List<String> commentIds) {
        requireFeature();
        List<Long> ids = parseBatchIds(commentIds);
        requireOwner(videoId, actor, true);
        Plan plan = plan(videoId);
        if (plan == null || plan.ownerId() != actor) throw missing();

        LocalDateTime dismissGraceEnd = allocateUniqueGraceEnd(videoId, now());
        List<String> dismissedIds = new ArrayList<>();
        for (long commentId : ids) {
            int updated = db.update("""
                UPDATE comment_watch_item SET state='DISMISSED',send_after=?
                WHERE video_id=? AND comment_id=? AND state IN ('REVIEW','FAILED')
                """, dismissGraceEnd, videoId, commentId);
            if (updated > 0) {
                dismissedIds.add(Long.toString(commentId));
            }
        }
        String graceToken = dismissedIds.isEmpty() ? null : formatUtc(dismissGraceEnd);
        return new BatchDismissResult(dismissedIds.size(), List.copyOf(dismissedIds), graceToken, graceToken);
    }

    @Transactional
    public BatchUndoResult batchUndo(long actor, long videoId, List<String> commentIds, String opType, String batchKey) {
        requireFeature();
        List<Long> ids = parseBatchIds(commentIds);
        String op = opType == null ? "" : opType.strip().toLowerCase(Locale.ROOT);
        if (!op.equals("approve") && !op.equals("dismiss")) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "不支持的撤销类型");
        }
        LocalDateTime expectedGraceEnd = parseRequiredBatchKey(batchKey);
        requireOwner(videoId, actor, true);
        Plan plan = plan(videoId);
        if (plan == null || plan.ownerId() != actor) throw missing();
        if (plan.state().equals("STOPPED")) throw operation("值守已停止，无法撤销");

        LocalDateTime now = now();
        boolean expired = !expectedGraceEnd.isAfter(now);
        int reverted = 0;
        int alreadySent = 0;
        int skipped = 0;
        for (long commentId : ids) {
            Approval item = approval(videoId, commentId);
            if (item == null) {
                skipped++;
                continue;
            }
            if (op.equals("approve")) {
                if ("SENT".equals(item.state())) {
                    alreadySent++;
                    continue;
                }
                if (expired || !"APPROVED".equals(item.state()) || item.attempts() != 0
                        || item.sendAfter() == null
                        || !item.sendAfter().truncatedTo(ChronoUnit.MILLIS).equals(expectedGraceEnd)
                        || !item.sendAfter().isAfter(now)) {
                    skipped++;
                    continue;
                }
                int updated = db.update("""
                    UPDATE comment_watch_item SET state='REVIEW',send_after=NULL,send_attempts=0
                    WHERE video_id=? AND comment_id=? AND state='APPROVED' AND send_attempts=0
                      AND send_after=? AND send_after>?
                    """, videoId, commentId, expectedGraceEnd, now);
                if (updated > 0) {
                    reverted++;
                    rememberGraceEnd(videoId, expectedGraceEnd);
                } else {
                    Approval latest = approval(videoId, commentId);
                    if (latest != null && "SENT".equals(latest.state())) {
                        alreadySent++;
                    } else {
                        skipped++;
                    }
                }
            } else {
                if (expired || !"DISMISSED".equals(item.state())
                        || item.sendAfter() == null
                        || !item.sendAfter().truncatedTo(ChronoUnit.MILLIS).equals(expectedGraceEnd)
                        || !item.sendAfter().isAfter(now)) {
                    skipped++;
                    continue;
                }
                String restoredState = item.attempts() >= 3 ? "FAILED" : "REVIEW";
                int updated = db.update("""
                    UPDATE comment_watch_item SET state=?,send_after=NULL
                    WHERE video_id=? AND comment_id=? AND state='DISMISSED'
                      AND send_after=? AND send_after>?
                    """, restoredState, videoId, commentId, expectedGraceEnd, now);
                if (updated > 0) {
                    reverted++;
                    rememberGraceEnd(videoId, expectedGraceEnd);
                } else {
                    skipped++;
                }
            }
        }
        return new BatchUndoResult(reverted, alreadySent, skipped);
    }

    public PendingImpact pendingImpact(long actor, long videoId) {
        requireOwner(videoId, actor, false);
        if (!inbox.enabled()) return new PendingImpact(0);
        Plan plan = plan(videoId);
        if (plan == null || plan.ownerId() != actor) return new PendingImpact(0);
        Integer count = db.queryForObject("""
            SELECT COUNT(*) FROM comment_watch_item
            WHERE video_id=? AND state IN ('PENDING','REVIEW','APPROVED','FAILED')
            """, Integer.class, videoId);
        return new PendingImpact(count == null ? 0 : count);
    }

    @Transactional
    public StopResult stopWatch(long actor, long videoId) {
        requireFeature();
        requireOwner(videoId, actor, true);
        Plan plan = plan(videoId);
        if (plan == null || plan.ownerId() != actor) throw missing();
        if (plan.state().equals("STOPPED")) throw operation("值守已停止");
        if (plan.state().equals("ENDED")) throw operation("当前值守已结束");

        inbox.pause(videoId);
        Integer preserved = db.queryForObject("""
            SELECT COUNT(*) FROM comment_watch_item
            WHERE video_id=? AND state IN ('REVIEW','FAILED')
            """, Integer.class, videoId);
        Integer batches = db.queryForObject("""
            SELECT COUNT(DISTINCT send_after) FROM comment_watch_item
            WHERE video_id=? AND state='APPROVED' AND send_attempts=0 AND send_after>?
            """, Integer.class, videoId, now());
        return new StopResult("PAUSED", preserved == null ? 0 : preserved, batches == null ? 0 : batches);
    }

    @Transactional(noRollbackFor = InvalidatedCommentException.class)
    public RetryResult retry(long actor, long videoId, long commentId, String text) {
        requireFeature();
        Video video = requireOwner(videoId, actor, true);
        Plan plan = plan(videoId);
        if (plan == null || plan.ownerId() != actor) throw missing();
        if (!video.published() || plan.state().equals("STOPPED")) throw operation("这条评论当前无法发送");
        String reply = validateReplyText(text);

        Approval item = approval(videoId, commentId);
        if (item == null) throw missing();
        if (!"FAILED".equals(item.state())) throw operation("只有发送失败的评论支持重试");

        if (!commentExists(videoId, commentId)) {
            inbox.commentDeleted(videoId, commentId);
            throw new InvalidatedCommentException("原评论已删除，无法重新发送");
        }
        if (ownerReplied(videoId, commentId, video.ownerId())) {
            inbox.commentDeleted(videoId, commentId);
            throw new InvalidatedCommentException("该评论已在播放页回复，无需重新发送");
        }

        long replyId = item.replyId() != null ? item.replyId() : nextId();
        db.update("""
            UPDATE comment_watch_item SET state='APPROVED',approved_text=?,reply_id=?,send_attempts=0,
                send_after=? WHERE video_id=? AND comment_id=?
            """, reply, replyId, now(), videoId, commentId);
        return new RetryResult(Long.toString(commentId), "APPROVED", Long.toString(replyId));
    }

    public AdoptionSummary adoptionSummary(long actor, Long videoId, String range) {
        if (!inbox.enabled()) {
            return new AdoptionSummary(0, 0, 0, 0, null, null, null, true);
        }
        if (videoId != null) {
            requireOwner(videoId, actor, false);
        }
        String normalizedRange = (range == null || range.isBlank()) ? "7d" : range.strip().toLowerCase(Locale.ROOT);
        LocalDateTime cutoff = switch (normalizedRange) {
            case "7d" -> now().minusDays(7);
            case "30d" -> now().minusDays(30);
            case "all" -> null;
            default -> throw new BusinessException(ErrorCode.PARAMS_ERROR);
        };

        StringBuilder sql = new StringBuilder("""
            SELECT i.state,i.draft,i.approved_text
            FROM comment_watch_item i
            JOIN comment_watch_plan p ON p.video_id=i.video_id
            LEFT JOIN comment c ON c.comment_id=i.comment_id AND c.video_id=i.video_id
            WHERE p.owner_id=? AND i.draft IS NOT NULL AND i.state IN ('SENT','APPROVED','DISMISSED')""");
        List<Object> args = new ArrayList<>();
        args.add(actor);
        if (videoId != null) {
            sql.append(" AND i.video_id=?");
            args.add(videoId);
        }
        if (cutoff != null) {
            sql.append(" AND COALESCE(c.create_time,p.started_at)>=?");
            args.add(cutoff);
        }

        int[] counters = new int[3]; // 0=direct, 1=edited, 2=dismissed
        db.query(sql.toString(), rs -> {
            String state = rs.getString("state");
            if ("DISMISSED".equals(state)) {
                counters[2]++;
            } else {
                String draft = rs.getString("draft");
                String approved = rs.getString("approved_text");
                String d = draft == null ? "" : draft.strip();
                String a = approved == null ? "" : approved.strip();
                if (d.equals(a)) {
                    counters[0]++;
                } else {
                    counters[1]++;
                }
            }
        }, args.toArray());

        int direct = counters[0];
        int edited = counters[1];
        int dismissed = counters[2];
        int denominator = direct + edited + dismissed;
        if (denominator < 5) {
            return new AdoptionSummary(direct, edited, dismissed, denominator, null, null, null, true);
        }
        return new AdoptionSummary(
            direct,
            edited,
            dismissed,
            denominator,
            roundOneDecimal(direct * 100.0 / denominator),
            roundOneDecimal(edited * 100.0 / denominator),
            roundOneDecimal(dismissed * 100.0 / denominator),
            false);
    }

    public List<Long> dueVideos() {
        return db.queryForList("""
            SELECT video_id FROM comment_watch_plan WHERE state='ACTIVE' AND next_run_at<=?
            ORDER BY next_run_at,video_id LIMIT 8
            """, Long.class, now());
    }

    ReviewBatch reviewBatch(long videoId) {
        Plan plan = plan(videoId);
        if (plan == null || !plan.active() || now().isBefore(plan.nextRunAt())) return null;
        Video video = video(videoId, "");
        if (video == null || !video.published() || video.ownerId() != plan.ownerId()) return null;
        return new ReviewBatch(plan.startedAt(), plan.nextRunAt(), new VideoContext(video.title(), video.description()), pending(videoId, BATCH_SIZE));
    }

    @Transactional
    public void process(long videoId) {
        process(videoId, null, Map.of());
    }

    @Transactional
    public void process(long videoId, ReviewBatch reviewed, Map<Long, Suggestion> suggestions) {
        Video video = video(videoId, " FOR UPDATE SKIP LOCKED");
        if (video == null) return;
        Plan plan = plan(videoId);
        if (plan == null || !plan.active()) return;
        if (!video.published() || video.ownerId() != plan.ownerId()) {
            inbox.stop(videoId);
            return;
        }
        LocalDateTime now = now();
        if (now.isBefore(plan.nextRunAt())) return;
        if (reviewed != null && (!reviewed.startedAt().equals(plan.startedAt())
                || !reviewed.nextRunAt().equals(plan.nextRunAt()))) return;
        List<Pending> batch = pending(videoId, BATCH_SIZE + 1);
        Map<Long, String> reviewedContent = new HashMap<>();
        if (reviewed != null) {
            for (Pending item : reviewed.items()) reviewedContent.put(item.commentId(), item.content());
        }
        boolean remaining = batch.size() > BATCH_SIZE;
        List<Object[]> updates = new ArrayList<>();
        for (Pending item : batch.subList(0, Math.min(batch.size(), BATCH_SIZE))) {
            if (item.content() == null) {
                inbox.commentDeleted(videoId, item.commentId());
                continue;
            }
            if (reviewed != null && !Objects.equals(item.content(), reviewedContent.get(item.commentId()))) {
                remaining = true;
                continue;
            }
            Suggestion suggestion = suggestions.get(item.commentId());
            String category;
            String draft;
            if (suggestion != null) {
                category = suggestion.type() == SuggestionType.REPLY ? "SUGGESTED" : "MANUAL";
                draft = suggestion.draft();
            } else {
                String normalized = TRAILING_PUNCT.matcher(item.content().strip().toLowerCase(Locale.ROOT)).replaceAll("");
                boolean thanks = THANKS.contains(normalized);
                category = thanks ? "THANKS" : "MANUAL";
                draft = thanks ? THANKS_DRAFT : null;
            }
            updates.add(new Object[]{category, draft, item.commentId()});
        }
        if (!updates.isEmpty()) {
            db.batchUpdate("UPDATE comment_watch_item SET state='REVIEW',category=?,draft=? WHERE comment_id=?", updates);
        }
        if (remaining) {
            // Leave this video due but let earlier videos make progress too.
            db.update("UPDATE comment_watch_plan SET next_run_at=? WHERE video_id=?", now, videoId);
        } else if (!now.isBefore(plan.endsAt())) {
            db.update("UPDATE comment_watch_plan SET state='ENDED' WHERE video_id=?", videoId);
        } else {
            Duration elapsed = Duration.between(plan.startedAt(), now);
            long minutes = elapsed.toHours() < 2 ? 5 : elapsed.toHours() < 24 ? 30 : 120;
            LocalDateTime next = now.plusMinutes(minutes);
            db.update("UPDATE comment_watch_plan SET next_run_at=? WHERE video_id=?",
                next.isBefore(plan.endsAt()) ? next : plan.endsAt(), videoId);
        }
    }

    private List<Pending> pending(long videoId, int limit) {
        return db.query("""
            SELECT i.comment_id,c.content FROM comment_watch_item i
            LEFT JOIN comment c ON c.comment_id=i.comment_id AND c.video_id=i.video_id
            WHERE i.video_id=? AND i.state='PENDING' ORDER BY i.comment_id LIMIT ?
            """, (r, n) -> new Pending(r.getLong(1), r.getString(2)), videoId, limit);
    }

    public List<Delivery> dueDeliveries() {
        return db.query("""
            SELECT video_id,comment_id,send_attempts,send_after FROM comment_watch_item
            WHERE state='APPROVED' AND send_after<=? ORDER BY send_after,comment_id LIMIT 16
            """, (r, n) -> new Delivery(r.getLong(1), r.getLong(2), r.getInt(3), r.getObject(4, LocalDateTime.class)), now());
    }

    @Transactional
    public void deliver(Delivery delivery) {
        long videoId = delivery.videoId(), commentId = delivery.commentId();
        Video video = video(videoId, " FOR UPDATE SKIP LOCKED");
        if (video == null) return;
        Approval item = approval(videoId, commentId);
        LocalDateTime now = now();
        if (item == null || !item.state().equals("APPROVED") || item.attempts() != delivery.attempts()
                || item.sendAfter() == null || item.sendAfter().isAfter(now)) return;
        if (delivery.sendAfter() != null
                && !item.sendAfter().truncatedTo(ChronoUnit.MILLIS).equals(delivery.sendAfter().truncatedTo(ChronoUnit.MILLIS))) {
            return;
        }
        Plan plan = plan(videoId);
        if (!video.published() || plan == null || plan.ownerId() != video.ownerId() || plan.state().equals("STOPPED")) {
            inbox.commentDeleted(videoId, commentId);
            return;
        }
        var parent = db.queryForList("SELECT user_id FROM comment WHERE video_id=? AND comment_id=?", Long.class, videoId, commentId);
        if (parent.isEmpty() || parent.get(0) == video.ownerId()
                || ownerReplied(videoId, commentId, video.ownerId())) {
            inbox.commentDeleted(videoId, commentId);
            return;
        }
        var request = new CreateCommentRequest();
        request.setVideoId(videoId);
        request.setParentCommentId(commentId);
        request.setUserId(video.ownerId());
        request.setContent(item.text());
        comments.createAuthorComment(request, item.replyId());
        db.update("UPDATE comment_watch_item SET state='SENT' WHERE comment_id=?", commentId);
    }

    public void retryLater(Delivery job) {
        int attempts = job.attempts() + 1;
        LocalDateTime now = now();
        if (job.sendAfter() != null) {
            db.update("""
                UPDATE comment_watch_item SET state=?,send_attempts=?,send_after=?
                WHERE video_id=? AND comment_id=? AND state='APPROVED' AND send_attempts=?
                  AND send_after=? AND send_after<=?
                """, attempts >= 3 ? "FAILED" : "APPROVED", attempts,
                now.plusSeconds(15L * attempts), job.videoId(), job.commentId(), job.attempts(),
                job.sendAfter().truncatedTo(ChronoUnit.MILLIS), now);
            return;
        }
        db.update("""
            UPDATE comment_watch_item SET state=?,send_attempts=?,send_after=?
            WHERE video_id=? AND comment_id=? AND state='APPROVED' AND send_attempts=? AND send_after<=?
            """, attempts >= 3 ? "FAILED" : "APPROVED", attempts,
            now.plusSeconds(15L * attempts), job.videoId(), job.commentId(), job.attempts(), now);
    }

    private Counts countsForVideo(long videoId) {
        return db.query("""
            SELECT
                COALESCE(SUM(CASE WHEN state='FAILED' THEN 1 ELSE 0 END), 0) AS failed_cnt,
                COALESCE(SUM(CASE WHEN state='REVIEW' AND category='MANUAL' THEN 1 ELSE 0 END), 0) AS manual_cnt,
                COALESCE(SUM(CASE WHEN state='REVIEW' AND category IN ('SUGGESTED','THANKS') THEN 1 ELSE 0 END), 0) AS draft_cnt,
                COALESCE(SUM(CASE WHEN state IN ('SENT','DISMISSED','INVALID','APPROVED') THEN 1 ELSE 0 END), 0) AS history_cnt,
                COALESCE(SUM(CASE WHEN state='PENDING' THEN 1 ELSE 0 END), 0) AS pending_cnt
            FROM comment_watch_item WHERE video_id=?
            """, (r, n) -> new Counts(
            r.getInt("failed_cnt"),
            r.getInt("manual_cnt"),
            r.getInt("draft_cnt"),
            r.getInt("history_cnt"),
            r.getInt("pending_cnt")), videoId).stream().findFirst().orElse(new Counts(0, 0, 0, 0, 0));
    }

    private List<GraceBatch> activeBatchesForVideo(long videoId) {
        Map<String, List<String>> grouped = new LinkedHashMap<>();
        db.query("""
            SELECT comment_id,send_after FROM comment_watch_item
            WHERE video_id=? AND state='APPROVED' AND send_attempts=0 AND send_after>?
            ORDER BY send_after ASC, comment_id ASC
            """, rs -> {
            LocalDateTime sendAfter = rs.getObject("send_after", LocalDateTime.class);
            if (sendAfter == null) return;
            String key = formatUtc(sendAfter);
            grouped.computeIfAbsent(key, k -> new ArrayList<>()).add(Long.toString(rs.getLong("comment_id")));
        }, videoId, now());
        List<GraceBatch> result = new ArrayList<>(grouped.size());
        for (var entry : grouped.entrySet()) {
            List<String> ids = List.copyOf(entry.getValue());
            result.add(new GraceBatch(entry.getKey(), entry.getKey(), ids, ids.size()));
        }
        return List.copyOf(result);
    }

    private List<RawItem> queryTabItems(long videoId, long ownerId, String activeTab, boolean hidePlayerReplied,
                                        String historyFilter, int offset) {
        StringBuilder sql = new StringBuilder("""
            SELECT i.comment_id,c.content,i.state,i.category,i.draft,i.approved_text,i.reply_id,
                   i.send_attempts,i.send_after,u.nickname,c.create_time
            FROM comment_watch_item i
            LEFT JOIN comment c ON c.comment_id=i.comment_id AND c.video_id=i.video_id
            LEFT JOIN `user` u ON u.user_id=c.user_id
            WHERE i.video_id=?""");
        List<Object> args = new ArrayList<>();
        args.add(videoId);

        switch (activeTab) {
            case "failed" -> sql.append(" AND i.state='FAILED' ORDER BY i.comment_id DESC");
            case "manual" -> {
                sql.append(" AND i.state='REVIEW' AND i.category='MANUAL'");
                if (hidePlayerReplied) {
                    sql.append(" AND NOT EXISTS (SELECT 1 FROM comment r WHERE r.video_id=i.video_id AND r.parent_comment_id=i.comment_id AND r.user_id=?)");
                    args.add(ownerId);
                }
                sql.append(" ORDER BY ").append(MANUAL_PRIORITY_ORDER);
            }
            case "draft" -> sql.append(" AND i.state='REVIEW' AND i.category IN ('SUGGESTED','THANKS') ORDER BY i.comment_id DESC");
            case "history" -> {
                String hf = (historyFilter == null || historyFilter.isBlank()) ? "all" : historyFilter.strip().toLowerCase(Locale.ROOT);
                switch (hf) {
                    case "all" -> sql.append(" AND i.state IN ('SENT','DISMISSED','INVALID','APPROVED')");
                    case "pending_send" -> sql.append(" AND i.state='APPROVED'");
                    case "sent" -> sql.append(" AND i.state='SENT'");
                    case "dismissed" -> sql.append(" AND i.state='DISMISSED'");
                    case "invalid" -> sql.append(" AND i.state='INVALID'");
                    default -> throw new BusinessException(ErrorCode.PARAMS_ERROR);
                }
                sql.append(" ORDER BY i.comment_id DESC");
            }
            default -> throw new BusinessException(ErrorCode.PARAMS_ERROR);
        }
        sql.append(" LIMIT ? OFFSET ?");
        args.add(PAGE_SIZE + 1);
        args.add(offset);
        return db.query(sql.toString(), (r, n) -> mapRawItem(r), args.toArray());
    }

    private List<Item> enrichItems(long videoId, long ownerId, List<RawItem> slice) {
        if (slice.isEmpty()) return List.of();
        List<Long> commentIds = slice.stream().map(RawItem::commentId).distinct().toList();
        Map<Long, List<OwnerReply>> repliesByParent = new HashMap<>();
        String inClause = placeholders(commentIds.size());
        List<Object> args = new ArrayList<>();
        args.add(videoId);
        args.add(ownerId);
        args.addAll(commentIds);
        db.query("""
            SELECT comment_id,parent_comment_id,content,create_time
            FROM comment
            WHERE video_id=? AND user_id=? AND parent_comment_id IN (""" + inClause + ") ORDER BY create_time DESC,comment_id DESC",
            rs -> {
                long parentId = rs.getLong("parent_comment_id");
                repliesByParent.computeIfAbsent(parentId, k -> new ArrayList<>())
                    .add(new OwnerReply(rs.getLong("comment_id"), rs.getString("content"),
                        rs.getObject("create_time", LocalDateTime.class)));
            },
            args.toArray());

        List<Item> result = new ArrayList<>(slice.size());
        for (RawItem raw : slice) {
            OwnerReply playerReply = null;
            List<OwnerReply> candidates = repliesByParent.get(raw.commentId());
            if (candidates != null) {
                for (OwnerReply candidate : candidates) {
                    if (raw.replyId() == null || candidate.replyId() != raw.replyId()) {
                        playerReply = candidate;
                        break;
                    }
                }
            }
            String failReason = null;
            if ("FAILED".equals(raw.state())) {
                failReason = raw.sendAttempts() >= 3
                    ? "接口超时或平台异常，已按 15/30/45 秒自动重试 3/3 次"
                    : "发送失败，可修改后重试";
            }
            result.add(new Item(
                Long.toString(raw.commentId()),
                raw.content(),
                raw.state(),
                raw.category(),
                raw.draft(),
                raw.approvedText(),
                raw.replyId() == null ? null : Long.toString(raw.replyId()),
                raw.authorNickname(),
                formatUtc(raw.createdAt()),
                playerReply != null,
                playerReply == null ? null : playerReply.content(),
                playerReply == null ? null : formatUtc(playerReply.createdAt()),
                raw.sendAttempts(),
                failReason,
                "APPROVED".equals(raw.state()) ? formatUtc(raw.sendAfter()) : null));
        }
        return List.copyOf(result);
    }

    private static RawItem mapRawItem(java.sql.ResultSet r) throws java.sql.SQLException {
        return new RawItem(
            r.getLong("comment_id"),
            r.getString("content"),
            r.getString("state"),
            r.getString("category"),
            r.getString("draft"),
            r.getString("approved_text"),
            r.getObject("reply_id", Long.class),
            r.getInt("send_attempts"),
            r.getObject("send_after", LocalDateTime.class),
            r.getString("nickname"),
            r.getObject("create_time", LocalDateTime.class));
    }

    private static String resolveTab(String tab, Counts counts) {
        if (tab == null || tab.isBlank() || tab.strip().equalsIgnoreCase("auto")) {
            if (counts.failed() > 0) return "failed";
            if (counts.manual() > 0) return "manual";
            if (counts.draft() > 0) return "draft";
            return "manual";
        }
        String normalized = tab.strip().toLowerCase(Locale.ROOT);
        if (!Set.of("failed", "manual", "draft", "history").contains(normalized)) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR);
        }
        return normalized;
    }

    private static int priorityRank(int failed, int manual, int draft) {
        if (failed > 0) return 0;
        if (manual > 0) return 1;
        if (draft > 0) return 2;
        return 3;
    }

    private boolean commentExists(long videoId, long commentId) {
        return !db.queryForList("SELECT comment_id FROM comment WHERE video_id=? AND comment_id=?", Long.class, videoId, commentId).isEmpty();
    }

    private boolean ownerReplied(long videoId, long commentId, long ownerId) {
        return !db.queryForList("SELECT comment_id FROM comment WHERE video_id=? AND parent_comment_id=? AND user_id=? LIMIT 1",
            Long.class, videoId, commentId, ownerId).isEmpty();
    }

    private Approval approval(long videoId, long commentId) {
        return db.query("""
            SELECT state,category,approved_text,reply_id,send_attempts,send_after FROM comment_watch_item WHERE video_id=? AND comment_id=? FOR UPDATE
            """, (r, n) -> new Approval(r.getString(1), r.getString(2), r.getString(3), r.getObject(4, Long.class),
                r.getInt(5), r.getObject(6, LocalDateTime.class)),
            videoId, commentId).stream().findFirst().orElse(null);
    }

    private LocalDateTime allocateUniqueGraceEnd(long videoId, LocalDateTime baseNow) {
        LocalDateTime candidate = baseNow.truncatedTo(ChronoUnit.MILLIS).plus(GRACE_WINDOW);
        LocalDateTime dbMax = db.queryForObject("""
            SELECT MAX(send_after) FROM comment_watch_item
            WHERE video_id=? AND send_after IS NOT NULL
              AND ((state='APPROVED' AND send_attempts=0) OR state='DISMISSED')
            """, LocalDateTime.class, videoId);
        if (dbMax != null) {
            LocalDateTime dbMaxMs = dbMax.truncatedTo(ChronoUnit.MILLIS);
            if (!candidate.isAfter(dbMaxMs)) {
                candidate = dbMaxMs.plus(1, ChronoUnit.MILLIS);
            }
        }
        LocalDateTime memMax = lastAllocatedGraceEnd.get(videoId);
        if (memMax != null) {
            LocalDateTime memMaxMs = memMax.truncatedTo(ChronoUnit.MILLIS);
            if (!candidate.isAfter(memMaxMs)) {
                candidate = memMaxMs.plus(1, ChronoUnit.MILLIS);
            }
        }
        lastAllocatedGraceEnd.merge(videoId, candidate, (a, b) -> a.isAfter(b) ? a : b);
        return candidate;
    }

    private void rememberGraceEnd(long videoId, LocalDateTime ts) {
        if (ts == null) return;
        LocalDateTime truncated = ts.truncatedTo(ChronoUnit.MILLIS);
        lastAllocatedGraceEnd.merge(videoId, truncated, (a, b) -> a.isAfter(b) ? a : b);
    }

    private static LocalDateTime parseRequiredBatchKey(String raw) {
        if (raw == null || raw.isBlank()) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "缺少有效的撤销批次版本");
        }
        try {
            return LocalDateTime.ofInstant(Instant.parse(raw.strip()), ZoneOffset.UTC).truncatedTo(ChronoUnit.MILLIS);
        } catch (RuntimeException e) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "缺少有效的撤销批次版本");
        }
    }

    private Plan plan(long videoId) {
        return db.query("SELECT owner_id,state,started_at,ends_at,next_run_at FROM comment_watch_plan WHERE video_id=?",
            (r, n) -> new Plan(r.getLong(1), r.getString(2), r.getObject(3, LocalDateTime.class),
                r.getObject(4, LocalDateTime.class), r.getObject(5, LocalDateTime.class)), videoId).stream().findFirst().orElse(null);
    }

    private Video video(long videoId, String lockClause) {
        return db.query("SELECT user_id,title,description,status,is_delete FROM video WHERE video_id=?" + lockClause,
            (r, n) -> new Video(r.getLong(1), r.getString(2), r.getString(3), r.getInt(4), r.getInt(5) != 0),
            videoId).stream().findFirst().orElse(null);
    }

    private Video requireOwner(long videoId, long actor, boolean lock) {
        Video video = video(videoId, lock ? " FOR UPDATE" : "");
        if (video == null || video.deleted() || video.ownerId() != actor) throw missing();
        return video;
    }

    private static String validateReplyText(String text) {
        String reply = text == null ? "" : text.strip();
        if (reply.isBlank() || reply.length() > 500) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "回复须填写 1 至 500 个字符");
        }
        return reply;
    }

    private static long parseId(String raw) {
        if (raw == null || raw.isBlank()) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        try {
            return Long.parseLong(raw.strip());
        } catch (NumberFormatException e) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR);
        }
    }

    private static List<Long> parseBatchIds(List<String> commentIds) {
        if (commentIds == null || commentIds.isEmpty() || commentIds.size() > MAX_BATCH_MUTATION) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "批量操作每次须选择 1 至 20 条评论");
        }
        Set<Long> unique = new LinkedHashSet<>();
        for (String raw : commentIds) {
            unique.add(parseId(raw));
        }
        return List.copyOf(unique);
    }

    private static String placeholders(int count) {
        return String.join(",", Collections.nCopies(count, "?"));
    }

    private static long nextId() {
        return IdUtil.getSnowflake(SnowflakeConstant.WORKER_ID, SnowflakeConstant.DATA_CENTER_ID).nextId();
    }

    private static double roundOneDecimal(double value) {
        return Math.round(value * 10.0) / 10.0;
    }

    private static String formatUtc(LocalDateTime dt) {
        return dt == null ? null : dt.toInstant(ZoneOffset.UTC).toString();
    }

    private static LocalDateTime now() {
        return LocalDateTime.now(ZoneOffset.UTC).truncatedTo(ChronoUnit.MILLIS);
    }

    private void requireFeature() {
        if (!inbox.enabled()) throw operation("评论值守尚未启用");
    }

    private static BusinessException missing() { return new BusinessException(ErrorCode.NOT_FOUND_ERROR); }
    private static BusinessException operation(String message) { return new BusinessException(ErrorCode.OPERATION_ERROR, message); }
}
