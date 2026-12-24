package com.tianmu.agent.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.access.IdentityPort;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.adapters.storage.MemoryRunRepository;
import com.tianmu.agent.feedback.MemoryFeedbackJobStore;
import com.tianmu.agent.api.AgentController;
import com.tianmu.agent.api.CreatorAccessController;
import com.tianmu.agent.api.FeedbackOperationController;
import com.tianmu.agent.api.ReportController;
import com.tianmu.agent.api.SseEventStreams;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.DanmakuTypes;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.RequestContext;
import com.tianmu.agent.feedback.*;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.query.VideoSearchPort.Candidate;
import com.tianmu.agent.runtime.RunService;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.store.ReportStore;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.beans.factory.support.StaticListableBeanFactory;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class MultiAccountIsolationTest {

    @Test
    void creatorSearchHistoryAccessSessionFeedbackAndReportsRemainStrictlyIsolated(@TempDir Path tempDir) {
        var now = Instant.parse("2026-11-10T02:00:00Z");
        var ownerA = new AccessScope("tenant-1", "creator-a", Set.of(101L, 102L, 1000L), "", Set.of(101L, 102L, 1000L));
        var ownerB = new AccessScope("tenant-1", "creator-b", Set.of(201L, 202L), "", Set.of(201L, 202L));
        var aRevoked = new AtomicBoolean(false);

        IdentityPort identity = tok -> {
            if ("tok-a".equals(tok)) {
                return aRevoked.get()
                        ? new AccessScope("tenant-1", "creator-a", Set.of(102L), "", Set.of(102L))
                        : ownerA;
            }
            if ("tok-b".equals(tok)) return ownerB;
            throw new AgentException("UNAUTHORIZED", "bad token");
        };

        // Creator A has duplicate title "自制豆腐" (101), historical deep video (102), and deleted video (103 not in catalog).
        // Creator B has same-title "自制豆腐" (201) and B-only "B独有手机对比" (202).
        List<Candidate> catalog = List.of(
                new Candidate("101", "自制豆腐", 60_000L, now.minusSeconds(100)),
                new Candidate("1000", "历史中间视频", 60_000L, now.minusSeconds(500)),
                new Candidate("102", "很早以前的旧作", 60_000L, now.minusSeconds(86400 * 300L)),
                new Candidate("201", "自制豆腐", 60_000L, now.minusSeconds(100)),
                new Candidate("202", "B独有手机对比", 60_000L, now.minusSeconds(200)));
        VideoSearchPort search = (req, scope, control) -> {
            List<Candidate> owned = catalog.stream()
                    .filter(c -> scope.readableVideoIds().contains(Long.parseLong(c.videoId())))
                    .filter(c -> req.query() == null || req.query().isBlank() || c.title().contains(req.query()))
                    .filter(c -> req.beforeVideoId() == null || Long.parseLong(c.videoId()) < req.beforeVideoId())
                    .skip(Math.max(0, req.offset()))
                    .limit(req.limit())
                    .toList();
            return new VideoSearchPort.Page(owned, req.offset() + owned.size(), false);
        };

        var accessController = new CreatorAccessController(identity, new StaticListableBeanFactory().getBeanProvider(VideoSearchPort.class) != null
                ? new org.springframework.beans.factory.ObjectProvider<>() {
                    public VideoSearchPort getObject(Object... args) { return search; }
                    public VideoSearchPort getIfAvailable() { return search; }
                    public VideoSearchPort getIfUnique() { return search; }
                    public VideoSearchPort getObject() { return search; }
                } : null);

        // /access isolates A vs B vs deleted/unowned ID 103 & 202.
        assertTrue((Boolean) accessController.access(101L, "Bearer tok-a").get("allowed"));
        assertEquals("FORBIDDEN", assertThrows(AgentException.class, () -> accessController.access(201L, "Bearer tok-a")).code());
        assertEquals("FORBIDDEN", assertThrows(AgentException.class, () -> accessController.access(103L, "Bearer tok-a")).code());
        assertEquals("FORBIDDEN", assertThrows(AgentException.class, () -> accessController.access(101L, "Bearer tok-b")).code());

        // /mine same title isolates per creator, never leaks other creator or deleted items.
        @SuppressWarnings("unchecked")
        var itemsA = (List<Map<String, Object>>) accessController.mine("自制豆腐", 0, 10, "Bearer tok-a").get("items");
        assertEquals(List.of("101"), itemsA.stream().map(m -> m.get("videoId")).toList());
        @SuppressWarnings("unchecked")
        var itemsB = (List<Map<String, Object>>) accessController.mine("自制豆腐", 0, 10, "Bearer tok-b").get("items");
        assertEquals(List.of("201"), itemsB.stream().map(m -> m.get("videoId")).toList());
        @SuppressWarnings("unchecked")
        var deepHistory = (List<Map<String, Object>>) accessController.history(1000L, "Bearer tok-a").get("items");
        assertEquals(List.of("101", "102"), deepHistory.stream().map(m -> m.get("videoId")).toList());
        assertEquals("INVALID_REQUEST", assertThrows(AgentException.class,
                () -> accessController.mine("", 1001, 10, "Bearer tok-a")).code());

        // IdentityPort.forCreate blocks page_context pointing to B's video even for authenticated A.
        assertEquals("FORBIDDEN", assertThrows(AgentException.class,
                () -> identity.forCreate("tok-a", "当前视频做报告", null, new RequestContext("202"), null)).code());

        // Run & session isolation via MemoryRunRepository + ReportController + FeedbackAnalysisService.
        var repo = new MemoryRunRepository();
        RunState runA = repo.create("视频101分析", ownerA, null, "k-a", null, null).run();
        assertEquals("RUN_NOT_FOUND", assertThrows(AgentException.class, () -> repo.load(runA.id, ownerB)).code());
        assertEquals("SESSION_NOT_FOUND", assertThrows(AgentException.class,
                () -> repo.create("第一条", ownerB, runA.sessionId, "k-b", runA.id, null)).code());

        // Feedback job + asset + mid-flow revocation isolation.
        var store = new MemoryFeedbackJobStore();
        var objects = new FeedbackObjects(new FileObjectStore(tempDir), new ObjectMapper().findAndRegisterModules());
        var policy = new FeedbackPolicy(67108864, 24000, 10, 2000, 16000000, Duration.ofHours(1), Duration.ofSeconds(30));
        Instant unitAt = LocalDateTime.of(2026, 11, 9, 12, 0).atZone(DanmakuTypes.ZONE).toInstant();
        var unit = new Unit("C:1", Source.COMMENT, "1", "豆腐口感细腻", "", false, null, "v1", unitAt, 10L);
        var sourcePort = new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {
                if (!caller.readableVideoIds().contains(videoId)) throw new AgentException("FORBIDDEN", "video revoked");
            }
            public Receipt export(Request request, AccessScope caller, CallControl control, java.util.function.Consumer<List<Unit>> sink) {
                authorize(caller, request.query().videoId());
                sink.accept(List.of(unit));
                return new Receipt(now, new Counts(1, 0, 0, 0, 1));
            }
        };
        var feedbackService = new FeedbackAnalysisService(store, objects, sourcePort, new FeedbackModels() {
            public String modelName() { return "m"; }
            public String policyHash() { return "p"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                return List.of(new Proposal("T1", "口感", "观众认可口感。", "", input.groups().stream().map(Group::id).toList()));
            }
        }, policy);
        feedbackService.clock(Clock.fixed(now, DanmakuTypes.ZONE));
        var reqA = new Request(new DanmakuTypes.Query(101L, LocalDateTime.of(2026, 11, 3, 0, 0), LocalDateTime.of(2026, 11, 10, 0, 0)),
                Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.QUICK_CHAT_VERSION);
        var jobA = feedbackService.submit(runA.id, ownerA, reqA, null);
        for (int i = 0; i < 30 && MemoryFeedbackJobStore.active(store.get(jobA.id()).phase()); i++) {
            feedbackService.advance(jobA.id());
        }
        assertEquals(Phase.READY, store.get(jobA.id()).phase(), () -> store.get(jobA.id()).errorCode());
        var assetA = feedbackService.asset(jobA.id(), ownerA, reqA);
        var origPage = feedbackService.originalText(assetA, null, "C:1", 0, 2048);
        assertEquals("C:1", origPage.get("original_id"));
        assertTrue(String.valueOf(origPage.get("page")).contains("豆腐口感细腻"));

        // Creator B cannot access A's feedback asset, run report, or feedback operation.
        assertEquals("RESULT_NOT_FOUND", assertThrows(AgentException.class, () -> feedbackService.owned(jobA.id(), ownerB)).code());
        assertEquals("RESULT_NOT_FOUND", assertThrows(AgentException.class, () -> feedbackService.asset(jobA.id(), ownerB, reqA)).code());

        ReportStore reportStore = mock(ReportStore.class);
        when(reportStore.report(runA.id, ownerA, "r1")).thenReturn("<html></html>".getBytes(StandardCharsets.UTF_8));
        when(reportStore.report(runA.id, ownerB, "r1")).thenThrow(new AgentException("FORBIDDEN", "not owner"));
        var reportController = new ReportController(identity, reportStore);
        assertEquals("FORBIDDEN", assertThrows(AgentException.class,
                () -> reportController.report(runA.id, "r1", "Bearer tok-b")).code());
        assertEquals("FORBIDDEN", assertThrows(AgentException.class,
                () -> reportController.json(runA.id, "r1", "Bearer tok-b")).code());

        RunService runService = mock(RunService.class);
        when(runService.owned(runA.id, ownerB)).thenThrow(new AgentException("FORBIDDEN", "not owner"));
        var opController = new FeedbackOperationController(runService, identity, feedbackService);
        assertEquals("FORBIDDEN", assertThrows(AgentException.class, () -> opController.get(runA.id, "Bearer tok-b")).code());
        assertEquals("FORBIDDEN", assertThrows(AgentException.class, () -> opController.resume(runA.id, "Bearer tok-b")).code());

        // Mid-flow revocation of video 101 blocks creator A from fetching asset / originals / originalText / historical run.
        aRevoked.set(true);
        assertEquals("FORBIDDEN", assertThrows(AgentException.class,
                () -> repo.load(runA.id, identity.authenticate("tok-a"))).code());
        assertEquals("FORBIDDEN", assertThrows(AgentException.class,
                () -> feedbackService.asset(jobA.id(), identity.authenticate("tok-a"), reqA)).code());
    }
}
