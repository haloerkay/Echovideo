package com.orangecode.tianmu.application;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;
import java.time.ZoneOffset;

@Component
public class CommentWatchInbox {
    private final JdbcTemplate db;
    private final boolean enabled;

    public CommentWatchInbox(JdbcTemplate db, @Value("${tianmu.comment-watch.enabled:false}") boolean enabled) {
        this.db = db;
        this.enabled = enabled;
    }

    public boolean enabled() {
        return enabled;
    }

    // Call from the comment transaction, while the video row is locked.
    public void capture(long video, long comment, long sender) {
        if (!enabled) return;
        db.update("""
            INSERT INTO comment_watch_item(comment_id,video_id)
            SELECT ?,video_id FROM comment_watch_plan
            WHERE video_id=? AND owner_id<>? AND state='ACTIVE' AND ends_at>?
            """, comment, video, sender, LocalDateTime.now(ZoneOffset.UTC));
    }

    // Stop and invalidate pending work under the same video lock used by reply publication.
    public void stop(long video) {
        if (!enabled) return;
        db.update("UPDATE comment_watch_plan SET state='STOPPED' WHERE video_id=?", video);
        db.update("""
            UPDATE comment_watch_item SET state='INVALID'
            WHERE video_id=? AND state IN ('PENDING','REVIEW','APPROVED','FAILED')
            """, video);
    }

    // Pause active watch without invalidating existing pending, reviewed, or queued items.
    public void pause(long video) {
        if (!enabled) return;
        db.update("UPDATE comment_watch_plan SET state='PAUSED' WHERE video_id=? AND state='ACTIVE'", video);
    }

    public void commentDeleted(long video, long comment) {
        if (!enabled) return;
        db.update("""
            UPDATE comment_watch_item SET state='INVALID'
            WHERE video_id=? AND comment_id=? AND state IN ('PENDING','REVIEW','APPROVED','FAILED')
            """, video, comment);
    }
}
