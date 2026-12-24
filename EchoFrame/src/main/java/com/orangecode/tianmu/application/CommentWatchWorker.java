package com.orangecode.tianmu.application;

import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

@Component
@ConditionalOnProperty(name = "tianmu.comment-watch.enabled", havingValue = "true")
public class CommentWatchWorker {
    private static final Logger log = LoggerFactory.getLogger(CommentWatchWorker.class);
    private final CommentWatch watch;
    private final CommentWatchModel model;
    private final ScheduledExecutorService scheduler = Executors.newScheduledThreadPool(2, job -> {
        var thread = new Thread(job, "comment-watch-worker");
        thread.setDaemon(true);
        return thread;
    });

    public CommentWatchWorker(CommentWatch watch, CommentWatchModel model) {
        this.watch = watch;
        this.model = model;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void start() {
        scheduler.scheduleWithFixedDelay(this::review, 0, 5, TimeUnit.SECONDS);
        scheduler.scheduleWithFixedDelay(this::deliver, 0, 5, TimeUnit.SECONDS);
    }

    void review() {
        try {
            for (long video : watch.dueVideos()) {
                try {
                    var batch = model.enabled() ? watch.reviewBatch(video) : null;
                    if (batch == null) {
                        watch.process(video);
                    } else {
                        var suggestions = model.suggest(batch.video(), batch.items());
                        if (Thread.currentThread().isInterrupted()) return;
                        watch.process(video, batch, suggestions);
                    }
                } catch (RuntimeException e) {
                    log.warn("comment_watch_batch_failed videoId={}", video, e);
                }
            }
        } catch (RuntimeException e) {
            log.warn("comment_watch_review_poll_failed", e);
        }
    }

    private void deliver() {
        try {
            for (var job : watch.dueDeliveries()) {
                try {
                    watch.deliver(job);
                } catch (RuntimeException e) {
                    log.warn("comment_watch_delivery_failed commentId={} attempt={}", job.commentId(), job.attempts() + 1, e);
                    watch.retryLater(job);
                }
            }
        } catch (RuntimeException e) {
            log.warn("comment_watch_delivery_poll_failed", e);
        }
    }

    @PreDestroy
    public void stop() {
        scheduler.shutdownNow();
    }
}
