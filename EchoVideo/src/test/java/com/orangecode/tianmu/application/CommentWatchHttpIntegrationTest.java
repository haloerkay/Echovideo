package com.orangecode.tianmu.application;

import com.orangecode.tianmu.config.WebConfig;
import com.orangecode.tianmu.controller.CommentWatchController;
import com.orangecode.tianmu.controller.VideoController;
import com.orangecode.tianmu.exception.GlobalExceptionHandler;
import com.orangecode.tianmu.interceptor.JWTInterceptor;
import com.orangecode.tianmu.service.*;
import com.orangecode.tianmu.service.impl.*;
import com.orangecode.tianmu.utils.JwtUtil;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.mybatis.spring.annotation.MapperScan;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.SpringBootConfiguration;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Base64;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@EnabledIfEnvironmentVariable(named = "COMMENT_WATCH_HTTP_IT", matches = "true")
@SpringBootTest(classes = CommentWatchHttpIntegrationTest.Config.class)
@AutoConfigureMockMvc
class CommentWatchHttpIntegrationTest {
    @SpringBootConfiguration
    @EnableAutoConfiguration(excludeName = {
        "org.apache.rocketmq.spring.autoconfigure.RocketMQAutoConfiguration"
    })
    @MapperScan("com.orangecode.tianmu.mapper")
    @Import({CommentWatch.class, CommentWatchInbox.class, CommentWatchController.class, CommentWatchModel.class,
        CommentServiceImpl.class, VideoStatsServiceImpl.class, UserServiceImpl.class, VideoLookup.class,
        CurrentUser.class, SessionAuthentication.class, JWTInterceptor.class, WebConfig.class,
        VideoController.class, CreatorWorkspace.class, GlobalExceptionHandler.class})
    static class Config {
        @Bean UserStatsService userStats() { return mock(UserStatsService.class); }
        @Bean FollowService follows() { return mock(FollowService.class); }
        @Bean VideoService videos() { return mock(VideoService.class); }
        @Bean LikeService likes() { return mock(LikeService.class); }
        @Bean CoinService coins() { return mock(CoinService.class); }
        @Bean FavoriteService favorites() { return mock(FavoriteService.class); }
        @Bean BulletWindows bullets() { return mock(BulletWindows.class); }
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry properties) {
        properties.add("tianmu.comment-watch.enabled", () -> "true");
        properties.add("tianmu.comment-watch.model.api-key", () -> "");
        properties.add("spring.datasource.url", () -> System.getenv("COMMENT_WATCH_HTTP_JDBC"));
        properties.add("spring.datasource.username", () -> "root");
        properties.add("spring.datasource.password", () -> System.getenv("COMMENT_WATCH_HTTP_PASSWORD"));
        properties.add("spring.data.redis.host", () -> "127.0.0.1");
        properties.add("spring.data.redis.port", () -> System.getenv("COMMENT_WATCH_HTTP_REDIS_PORT"));
        properties.add("spring.sql.init.mode", () -> "never");
        properties.add("mybatis-plus.configuration.map-underscore-to-camel-case", () -> "true");
    }

    @Autowired MockMvc mvc;
    @Autowired JdbcTemplate db;
    @Autowired StringRedisTemplate redis;
    @Autowired CommentWatch watch;
    @Autowired CommentWatchModel model;

    @Test
    void audienceCommentCanBeReviewedAndPublishedOnce() throws Exception {
        String jdbc = System.getenv("COMMENT_WATCH_HTTP_JDBC");
        if (jdbc == null || !jdbc.matches("jdbc:mysql://127\\.0\\.0\\.1:[0-9]+/comment_watch_http_it.*"))
            throw new IllegalStateException("A dedicated localhost comment_watch_http_it database is required");
        new org.springframework.jdbc.datasource.init.ResourceDatabasePopulator(
            new org.springframework.core.io.FileSystemResource("deploy/site/business-schema.sql"),
            new org.springframework.core.io.FileSystemResource("deploy/site/migrations/20261108_feedback_reactions.sql"))
            .execute(java.util.Objects.requireNonNull(db.getDataSource()));
        db.update("INSERT INTO user(user_id,nickname) VALUES(1,'creator'),(2,'viewer')");
        db.update("INSERT INTO video(video_id,user_id,title,status) VALUES(10,1,'test',2)");
        db.update("INSERT INTO video_stats(video_id,comment_count) VALUES(10,0)");
        System.setProperty("tianmu.jwt.secret-base64", Base64.getEncoder().encodeToString(new byte[32]));
        String author = JwtUtil.generate("1"), viewer = JwtUtil.generate("2");
        redis.opsForValue().set("1", author);
        redis.opsForValue().set("2", viewer);
        mvc.perform(put("/creator/videos/10/comment-watch").header("Authorization", author)
                .contentType("application/json").content("{\"enabled\":true}"))
            .andExpect(status().isOk()).andExpect(jsonPath("$.code").value(200));
        mvc.perform(post("/video/create/comment").header("Authorization", viewer)
                .contentType("application/json").content("{\"videoId\":10,\"content\":\"谢谢分享！\"}"))
            .andExpect(status().isOk()).andExpect(jsonPath("$.code").value(200));
        long comment = db.queryForObject("SELECT comment_id FROM comment WHERE user_id=2", Long.class);
        db.update("UPDATE comment_watch_plan SET next_run_at=? WHERE video_id=10", LocalDateTime.now(ZoneOffset.UTC).minusSeconds(1));
        watch.process(10);
        mvc.perform(get("/creator/videos/10/comment-watch").header("Authorization", viewer))
            .andExpect(jsonPath("$.code").value(40400));
        mvc.perform(get("/creator/videos/10/comment-watch").header("Authorization", author))
            .andExpect(jsonPath("$.data.items[0].category").value("THANKS"));
        String path = "/creator/videos/10/comment-watch/" + comment + "/approve";
        mvc.perform(post(path).header("Authorization", author).contentType("application/json").content("{\"text\":\"谢谢你\"}"))
            .andExpect(jsonPath("$.code").value(200));
        db.update("UPDATE comment_watch_item SET send_after=? WHERE comment_id=?", LocalDateTime.now(ZoneOffset.UTC).minusSeconds(1), comment);
        var pending = watch.dueDeliveries().get(0);
        var worker = new CommentWatchWorker(watch, model);
        try {
            worker.start();
            long until = System.nanoTime() + java.util.concurrent.TimeUnit.SECONDS.toNanos(15);
            while (System.nanoTime() < until && !"SENT".equals(db.queryForObject(
                    "SELECT state FROM comment_watch_item WHERE comment_id=?", String.class, comment))) {
                Thread.sleep(100);
            }
        } finally {
            worker.stop();
        }
        assertEquals("SENT", db.queryForObject("SELECT state FROM comment_watch_item WHERE comment_id=?", String.class, comment));
        watch.deliver(pending);
        mvc.perform(post(path).header("Authorization", author).contentType("application/json").content("{\"text\":\"谢谢你\"}"))
            .andExpect(jsonPath("$.code").value(200));
        assertEquals(1, db.queryForObject("SELECT COUNT(*) FROM comment WHERE parent_comment_id=? AND user_id=1", Integer.class, comment));
        assertEquals(2, db.queryForObject("SELECT comment_count FROM video_stats WHERE video_id=10", Integer.class));

        mvc.perform(post("/video/create/comment").header("Authorization", viewer)
                .contentType("application/json").content("{\"videoId\":10,\"content\":\"谢谢！\"}"))
            .andExpect(jsonPath("$.code").value(200));
        long deleted = db.queryForObject("SELECT MAX(comment_id) FROM comment WHERE user_id=2", Long.class);
        db.update("UPDATE comment_watch_plan SET next_run_at=? WHERE video_id=10", LocalDateTime.now(ZoneOffset.UTC).minusSeconds(1));
        watch.process(10);
        mvc.perform(post("/creator/videos/10/comment-watch/" + deleted + "/approve").header("Authorization", author)
                .contentType("application/json").content("{\"text\":\"感谢\"}"))
            .andExpect(jsonPath("$.code").value(200));
        mvc.perform(post("/video/delete/comment").header("Authorization", viewer).contentType("application/json")
                .content("{\"videoId\":10,\"id\":" + deleted + "}"))
            .andExpect(jsonPath("$.code").value(200));
        assertEquals("INVALID", db.queryForObject("SELECT state FROM comment_watch_item WHERE comment_id=?", String.class, deleted));
        assertEquals(0, db.queryForObject("SELECT COUNT(*) FROM comment WHERE parent_comment_id=?", Integer.class, deleted));

        mvc.perform(get("/creator/comment-watch/videos").header("Authorization", author))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.code").value(200))
            .andExpect(jsonPath("$.data.items[0].videoId").value("10"));
        mvc.perform(get("/creator/videos/10/comment-watch").param("tab", "history").param("page", "1").header("Authorization", author))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data.activeTab").value("history"));
        mvc.perform(get("/creator/videos/10/comment-watch/pending-impact").header("Authorization", author))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data.activePendingCount").value(0));
        mvc.perform(post("/creator/videos/10/comment-watch/stop").header("Authorization", author))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data.state").value("PAUSED"));
        mvc.perform(get("/creator/comment-watch/adoption-summary").param("videoId", "10").param("range", "7d").header("Authorization", author))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data.denominator").value(1))
            .andExpect(jsonPath("$.data.sampleInsufficient").value(true));
    }
}
