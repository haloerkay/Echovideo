package com.orangecode.tianmu.application;

import com.orangecode.tianmu.common.ErrorCode;
import com.orangecode.tianmu.exception.BusinessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.*;

@Service
public class CreatorWorkspace {
    private final JdbcTemplate db;
    private final StringRedisTemplate redis;
    private final CommentWatchInbox watchInbox;
    public CreatorWorkspace(JdbcTemplate db, StringRedisTemplate redis, CommentWatchInbox watchInbox) {
        this.db=db; this.redis=redis; this.watchInbox=watchInbox;
    }
    public record Page<T>(List<T> items, boolean hasMore) {}
    public record VideoItem(String videoId, String title, String description, int status, String coverUrl,
                            String updatedAt, String watchState, String watchEndsAt,
                            int watchPendingCount, int watchUrgentCount) {}
    public record FeedbackItem(String itemId, String videoId, String title, String content, String nickname,
                               String createdAt, Double positionSeconds, String authorReplyText,
                               String watchState, String watchItemState, String watchCategory) {}
    public record Edit(String title,String description,String expectedTitle,String expectedDescription) {}
    private record RawVideo(long videoId, String title, String description, int status, String coverUrl, String updatedAt) {}
    private record WatchPlanMeta(String state, String endsAt) {}
    private record WatchCounts(int pending, int urgent) {}
    private record RawFeedback(long itemId, long videoId, int videoStatus, String title, String content,
                               String nickname, String createdAt, Double positionSeconds) {}
    private record WatchItemMeta(String state, String category) {}
    private static BusinessException missing() { return new BusinessException(ErrorCode.NOT_FOUND_ERROR); }
    private static int offset(int page) {
        if (page<1 || page>10000) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        return (page-1)*20;
    }
    private static String placeholders(int count) {
        return String.join(",", Collections.nCopies(count, "?"));
    }
    private static String escapeLike(String raw) {
        return "%" + raw.strip().toLowerCase(Locale.ROOT)
            .replace("!", "!!")
            .replace("%", "!%")
            .replace("_", "!_") + "%";
    }
    private static String formatUtc(LocalDateTime dt) {
        return dt == null ? null : dt.toInstant(ZoneOffset.UTC).toString();
    }
    private Map<String,Object> owned(long actor,long video) {
        var rows=db.queryForList("SELECT * FROM video WHERE video_id=? AND user_id=? AND is_delete=0 FOR UPDATE",video,actor);
        if(rows.isEmpty()) throw missing();
        return rows.get(0);
    }
    public Page<VideoItem> videos(long actor,int page) {
        return videos(actor, page, null);
    }
    public Page<VideoItem> videos(long actor, int page, Integer status) {
        if (status != null && status != 0 && status != 1 && status != 2) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR);
        }
        int off = offset(page);
        List<RawVideo> raw;
        if (status == null) {
            raw = db.query(
                "SELECT video_id,title,description,status,cover_url,update_time FROM video WHERE user_id=? AND is_delete=0 ORDER BY create_time DESC,video_id DESC LIMIT 21 OFFSET ?",
                (r, n) -> new RawVideo(r.getLong("video_id"), r.getString("title"), r.getString("description"),
                    r.getInt("status"), r.getString("cover_url"), r.getString("update_time")),
                actor, off);
        } else {
            raw = db.query(
                "SELECT video_id,title,description,status,cover_url,update_time FROM video WHERE user_id=? AND is_delete=0 AND status=? ORDER BY create_time DESC,video_id DESC LIMIT 21 OFFSET ?",
                (r, n) -> new RawVideo(r.getLong("video_id"), r.getString("title"), r.getString("description"),
                    r.getInt("status"), r.getString("cover_url"), r.getString("update_time")),
                actor, status, off);
        }
        boolean hasMore = raw.size() > 20;
        List<RawVideo> slice = raw.subList(0, Math.min(20, raw.size()));
        Map<Long, WatchPlanMeta> planMap = new HashMap<>();
        Map<Long, WatchCounts> countMap = new HashMap<>();
        if (watchInbox.enabled()) {
            List<Long> publishedIds = slice.stream()
                .filter(v -> v.status() == 2)
                .map(RawVideo::videoId)
                .distinct()
                .toList();
            if (!publishedIds.isEmpty()) {
                String inClause = placeholders(publishedIds.size());
                List<Object> planArgs = new ArrayList<>();
                planArgs.add(actor);
                planArgs.addAll(publishedIds);
                db.query(
                    "SELECT video_id,state,ends_at FROM comment_watch_plan WHERE owner_id=? AND video_id IN (" + inClause + ")",
                    rs -> {
                        planMap.put(rs.getLong("video_id"),
                            new WatchPlanMeta(rs.getString("state"), formatUtc(rs.getObject("ends_at", LocalDateTime.class))));
                    },
                    planArgs.toArray());
                db.query(
                    "SELECT video_id, COUNT(*) AS pending_count, " +
                    "SUM(CASE WHEN state='FAILED' OR (state='REVIEW' AND category='MANUAL') THEN 1 ELSE 0 END) AS urgent_count " +
                    "FROM comment_watch_item WHERE video_id IN (" + inClause + ") AND state IN ('REVIEW','FAILED') GROUP BY video_id",
                    rs -> {
                        countMap.put(rs.getLong("video_id"),
                            new WatchCounts(rs.getInt("pending_count"), rs.getInt("urgent_count")));
                    },
                    publishedIds.toArray());
            }
        }
        List<VideoItem> items = new ArrayList<>(slice.size());
        for (RawVideo v : slice) {
            if (v.status() != 2 || !watchInbox.enabled()) {
                items.add(new VideoItem(Long.toString(v.videoId()), v.title(), v.description(), v.status(),
                    v.coverUrl(), v.updatedAt(), "NONE", null, 0, 0));
            } else {
                WatchPlanMeta plan = planMap.get(v.videoId());
                WatchCounts counts = countMap.getOrDefault(v.videoId(), new WatchCounts(0, 0));
                String watchState = plan == null ? "NONE" : plan.state();
                String watchEndsAt = plan == null ? null : plan.endsAt();
                int pending = plan == null ? 0 : counts.pending();
                int urgent = plan == null ? 0 : counts.urgent();
                items.add(new VideoItem(Long.toString(v.videoId()), v.title(), v.description(), v.status(),
                    v.coverUrl(), v.updatedAt(), watchState, watchEndsAt, pending, urgent));
            }
        }
        return new Page<>(List.copyOf(items), hasMore);
    }
    @Transactional
    public void edit(long actor,long video,Edit input) {
        if(input==null || input.title()==null || input.title().isBlank() || input.title().length()>255 || input.description()==null || input.description().length()>4096)
            throw new BusinessException(ErrorCode.PARAMS_ERROR);
        var old=owned(actor,video);
        if(!Objects.equals(old.get("title"),input.expectedTitle()) || !Objects.equals(Objects.toString(old.get("description"),""),input.expectedDescription()))
            throw new BusinessException(ErrorCode.OPERATION_ERROR,"稿件已更新，请刷新后编辑");
        db.update("UPDATE video SET title=?,description=?,status=CASE WHEN status=2 THEN 1 ELSE status END,update_time=GREATEST(CURRENT_TIMESTAMP(3),TIMESTAMPADD(MICROSECOND,1000,update_time)) WHERE video_id=?",input.title().trim(),input.description(),video);
        if (((Number) old.get("status")).intValue() == 2) watchInbox.stop(video);
        invalidate(video);
    }
    @Transactional
    public void status(long actor,long video,int expected,int target) {
        var old=owned(actor,video);
        int current=((Number)old.get("status")).intValue();
        if(current!=expected || !(current==2 && target==0 || current==0 && target==1))
            throw new BusinessException(ErrorCode.OPERATION_ERROR,"稿件状态已变化，请刷新后重试");
        db.update("UPDATE video SET status=?,update_time=GREATEST(CURRENT_TIMESTAMP(3),TIMESTAMPADD(MICROSECOND,1000,update_time)) WHERE video_id=?",target,video);
        if (current == 2) watchInbox.stop(video);
        invalidate(video);
    }
    @Transactional
    public void deleteVideo(long actor,long video) {
        owned(actor,video);
        db.update("UPDATE video SET is_delete=1,update_time=GREATEST(CURRENT_TIMESTAMP(3),TIMESTAMPADD(MICROSECOND,1000,update_time)) WHERE video_id=?",video);
        watchInbox.stop(video);
        if(db.update("UPDATE user_stats SET video_count=video_count-1 WHERE user_id=? AND video_count>0",actor)!=1)
            throw new BusinessException(ErrorCode.OPERATION_ERROR,"投稿统计异常，请联系管理员");
        invalidate(video);
    }
    private static String table(String source) {
        return switch(source) { case "COMMENT" -> "comment"; case "DANMAKU" -> "bullet"; default -> throw new BusinessException(ErrorCode.PARAMS_ERROR); };
    }
    public Page<FeedbackItem> feedback(long actor,String source,int page) {
        return feedback(actor, source, page, null, null, null);
    }
    public Page<FeedbackItem> feedback(long actor, String source, int page, Long videoId, String replyStatus, String keyword) {
        String table = table(source);
        String id = source.equals("COMMENT") ? "comment_id" : "bullet_id";
        String position = source.equals("COMMENT") ? "NULL" : "f.playback_time";
        int off = offset(page);
        StringBuilder sql = new StringBuilder(
            "SELECT f." + id + " item_id,f.video_id,v.status video_status,v.title,f.content,u.nickname,f.create_time," + position + " position_seconds " +
            "FROM " + table + " f JOIN video v ON v.video_id=f.video_id LEFT JOIN `user` u ON u.user_id=f.user_id " +
            "WHERE v.user_id=? AND v.is_delete=0");
        List<Object> args = new ArrayList<>();
        args.add(actor);

        if (source.equals("COMMENT")) {
            String statusFilter = (replyStatus == null || replyStatus.isBlank()) ? "all" : replyStatus.strip().toLowerCase(Locale.ROOT);
            if (!Set.of("all", "unreplied", "replied", "draft").contains(statusFilter)) {
                throw new BusinessException(ErrorCode.PARAMS_ERROR);
            }
            if ("draft".equals(statusFilter) && !watchInbox.enabled()) {
                return new Page<>(List.of(), false);
            }
            // Hide the creator's own nested replies (they appear as authorReplyText under the parent comment).
            sql.append(" AND NOT (f.user_id = v.user_id AND COALESCE(f.parent_comment_id, 0) <> 0)");
            switch (statusFilter) {
                case "replied" -> sql.append(
                    " AND EXISTS (SELECT 1 FROM comment r WHERE r.video_id=f.video_id AND r.parent_comment_id=f.comment_id AND r.user_id=v.user_id)");
                case "unreplied" -> sql.append(
                    " AND NOT EXISTS (SELECT 1 FROM comment r WHERE r.video_id=f.video_id AND r.parent_comment_id=f.comment_id AND r.user_id=v.user_id)");
                case "draft" -> sql.append(
                    " AND EXISTS (SELECT 1 FROM comment_watch_item wi WHERE wi.video_id=f.video_id AND wi.comment_id=f.comment_id AND wi.state='REVIEW' AND wi.category IN ('SUGGESTED','THANKS'))");
                default -> {}
            }
        }
        if (videoId != null) {
            sql.append(" AND f.video_id=?");
            args.add(videoId);
        }
        if (keyword != null && !keyword.isBlank()) {
            String like = escapeLike(keyword);
            sql.append(" AND (LOWER(f.content) LIKE ? ESCAPE '!' OR LOWER(COALESCE(u.nickname,'')) LIKE ? ESCAPE '!')");
            args.add(like);
            args.add(like);
        }
        sql.append(" ORDER BY f.create_time DESC,f.").append(id).append(" DESC LIMIT 21 OFFSET ?");
        args.add(off);

        List<RawFeedback> raw = db.query(sql.toString(),
            (r, n) -> new RawFeedback(r.getLong("item_id"), r.getLong("video_id"), r.getInt("video_status"),
                r.getString("title"), r.getString("content"), r.getString("nickname"),
                r.getString("create_time"), (Double) r.getObject("position_seconds")),
            args.toArray());
        boolean hasMore = raw.size() > 20;
        List<RawFeedback> slice = raw.subList(0, Math.min(20, raw.size()));

        if (!source.equals("COMMENT") || slice.isEmpty()) {
            List<FeedbackItem> items = slice.stream()
                .map(r -> new FeedbackItem(Long.toString(r.itemId()), Long.toString(r.videoId()), r.title(),
                    r.content(), r.nickname(), r.createdAt(), r.positionSeconds(), null, null, null, null))
                .toList();
            return new Page<>(items, hasMore);
        }

        List<Long> commentIds = slice.stream().map(RawFeedback::itemId).distinct().toList();
        Map<Long, String> authorReplies = new HashMap<>();
        String commentIn = placeholders(commentIds.size());
        List<Object> replyArgs = new ArrayList<>();
        replyArgs.add(actor);
        replyArgs.addAll(commentIds);
        db.query(
            "SELECT parent_comment_id,content FROM comment WHERE user_id=? AND parent_comment_id IN (" + commentIn + ") ORDER BY create_time DESC,comment_id DESC",
            rs -> {
                authorReplies.putIfAbsent(rs.getLong("parent_comment_id"), rs.getString("content"));
            },
            replyArgs.toArray());

        Map<Long, String> watchPlanStates = new HashMap<>();
        Map<Long, WatchItemMeta> watchItems = new HashMap<>();
        if (watchInbox.enabled()) {
            List<Long> videoIds = slice.stream().map(RawFeedback::videoId).distinct().toList();
            String videoIn = placeholders(videoIds.size());
            List<Object> planArgs = new ArrayList<>();
            planArgs.add(actor);
            planArgs.addAll(videoIds);
            db.query(
                "SELECT video_id,state FROM comment_watch_plan WHERE owner_id=? AND video_id IN (" + videoIn + ")",
                rs -> {
                    watchPlanStates.put(rs.getLong("video_id"), rs.getString("state"));
                },
                planArgs.toArray());
            db.query(
                "SELECT comment_id,state,category FROM comment_watch_item WHERE comment_id IN (" + commentIn + ")",
                rs -> {
                    watchItems.put(rs.getLong("comment_id"), new WatchItemMeta(rs.getString("state"), rs.getString("category")));
                },
                commentIds.toArray());
        }

        List<FeedbackItem> items = new ArrayList<>(slice.size());
        for (RawFeedback r : slice) {
            String watchState = (!watchInbox.enabled() || r.videoStatus() != 2)
                ? "NONE"
                : watchPlanStates.getOrDefault(r.videoId(), "NONE");
            WatchItemMeta meta = watchInbox.enabled() ? watchItems.get(r.itemId()) : null;
            items.add(new FeedbackItem(
                Long.toString(r.itemId()),
                Long.toString(r.videoId()),
                r.title(),
                r.content(),
                r.nickname(),
                r.createdAt(),
                r.positionSeconds(),
                authorReplies.get(r.itemId()),
                watchState,
                meta == null ? null : meta.state(),
                meta == null ? null : meta.category()
            ));
        }
        return new Page<>(List.copyOf(items), hasMore);
    }
    @Transactional
    public void deleteFeedback(long actor,String source,long item,Long requestedVideo) {
        String table=table(source), key=source.equals("COMMENT")?"comment_id":"bullet_id";
        var rows=db.queryForList("SELECT video_id FROM "+table+" WHERE "+key+"=?",item);
        if(rows.isEmpty()) throw missing();
        long video=((Number)rows.get(0).get("video_id")).longValue();
        if(requestedVideo!=null && requestedVideo!=video) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        var videos=db.queryForList("SELECT user_id FROM video WHERE video_id=? AND is_delete=0 FOR UPDATE",video);
        if(videos.isEmpty()) throw missing();
        var current=db.queryForList("SELECT * FROM "+table+" WHERE "+key+"=? AND video_id=? FOR UPDATE",item,video);
        if(current.isEmpty()) throw missing();
        if(((Number)videos.get(0).get("user_id")).longValue()!=actor && ((Number)current.get(0).get("user_id")).longValue()!=actor)
            throw new BusinessException(ErrorCode.NO_AUTH_ERROR);
        if(source.equals("DANMAKU")) {
            var original=current.get(0);
            long sender=((Number)original.get("user_id")).longValue();
            String hash=DeletedBullets.fingerprint(video,sender,(String)original.get("content"),(String)original.get("color"),((Number)original.get("playback_time")).doubleValue());
            db.update("INSERT INTO deleted_bullet(bullet_id,video_id,user_id,payload_hash) VALUES(?,?,?,?)",item,video,sender,hash);
        }
        Set<Long> ids=new LinkedHashSet<>();
        var pending=new ArrayDeque<Long>(); pending.add(item);
        while(!pending.isEmpty()) {
            long id=pending.remove();
            if(!ids.add(id)) continue;
            if(ids.size()>10000) throw new BusinessException(ErrorCode.OPERATION_ERROR,"回复数量过多，请联系管理员处理");
            if(source.equals("COMMENT")) pending.addAll(db.queryForList("SELECT comment_id FROM comment WHERE video_id=? AND parent_comment_id=? FOR UPDATE",Long.class,video,id));
        }
        for(long id:ids) {
            if (source.equals("COMMENT")) watchInbox.commentDeleted(video, id);
            db.update("DELETE FROM feedback_reaction WHERE source=? AND item_id=?",source,id);
            db.update("DELETE FROM "+table+" WHERE "+key+"=? AND video_id=?",id,video);
        }
        String count=source.equals("COMMENT")?"comment_count":"bullet_count";
        var remaining = new java.util.concurrent.atomic.AtomicLong();
        db.query("SELECT "+key+" FROM "+table+" WHERE video_id=? FOR UPDATE",
                (org.springframework.jdbc.core.RowCallbackHandler) row -> remaining.incrementAndGet(), video);
        if(db.update("UPDATE video_stats SET "+count+"=?"+(source.equals("DANMAKU")?",bullet_revision=bullet_revision+1":"")+" WHERE video_id=?",remaining.get(),video)!=1)
            throw new BusinessException(ErrorCode.SYSTEM_ERROR);
        db.update("UPDATE video SET update_time=GREATEST(CURRENT_TIMESTAMP(3),TIMESTAMPADD(MICROSECOND,1000,update_time)) WHERE video_id=?",video);
        invalidate(video);
    }
    private void invalidate(long video) {
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override public void afterCommit() {
                try { redis.delete("videoDetails:"+video); }
                catch(RuntimeException failure) { org.slf4j.LoggerFactory.getLogger(CreatorWorkspace.class).warn("creator_cache_invalidation_failed video={}",video); }
            }
        });
    }
}
