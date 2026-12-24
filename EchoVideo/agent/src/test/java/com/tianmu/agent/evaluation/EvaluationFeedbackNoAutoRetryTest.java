package com.tianmu.agent.evaluation;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.DanmakuTypes;
import com.tianmu.agent.core.FeedbackAnalysis.Counts;
import com.tianmu.agent.core.FeedbackAnalysis.Grounding;
import com.tianmu.agent.core.FeedbackAnalysis.Phase;
import com.tianmu.agent.core.FeedbackAnalysis.Request;
import com.tianmu.agent.core.FeedbackAnalysis.Source;
import com.tianmu.agent.core.FeedbackAnalysis.Unit;
import com.tianmu.agent.evaluation.admission.EvaluationFeeGate;
import com.tianmu.agent.evaluation.admission.EvaluationFeeLedger;
import com.tianmu.agent.feedback.FeedbackAnalysisService;
import com.tianmu.agent.feedback.FeedbackJobStore;
import com.tianmu.agent.feedback.FeedbackModels;
import com.tianmu.agent.feedback.FeedbackModels.Input;
import com.tianmu.agent.feedback.FeedbackModels.Proposal;
import com.tianmu.agent.feedback.FeedbackObjects;
import com.tianmu.agent.feedback.FeedbackPolicy;
import com.tianmu.agent.feedback.FeedbackRuntimeProperties;
import com.tianmu.agent.feedback.FeedbackSnapshotPort;
import com.tianmu.agent.feedback.MemoryFeedbackJobStore;
import com.tianmu.agent.model.ContextPolicy;
import com.tianmu.agent.model.ModelRecovery;
import com.tianmu.agent.model.deepseek.DeepSeekClient;
import com.tianmu.agent.model.deepseek.DeepSeekProperties;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.ModelBudget;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Verifies r13 retry ceiling compliance in both FeedbackAnalysisService and the evaluation entries:
 * 1) FeedbackRuntimeProperties.maxAttempts() == 1 stops FeedbackCorrectionException and INVALID_ANALYSIS after 1 call.
 * 2) StopAdmission and AOnlyAdmission (automatic_retry=false) block a 2nd paid feedback attempt even with default runtime properties.
 */
class EvaluationFeedbackNoAutoRetryTest {
    @TempDir Path directory;
    private final ObjectMapper json = new ObjectMapper().findAndRegisterModules();
    private final AccessScope owner = new AccessScope("tenant", "881", Set.of(1001L), "opaque-ref");
    private final LocalDate queryDate = LocalDate.now(DanmakuTypes.ZONE).minusDays(2);
    private final Request request = new Request(
            new DanmakuTypes.Query(1001, queryDate.atStartOfDay(), queryDate.plusDays(1).atStartOfDay()),
            Set.of(Source.COMMENT, Source.DANMAKU), Grounding.FEEDBACK_ONLY, null, null, "feedback-v1");

    @AfterEach
    void cleanup() {
        EvaluationFeeGate.clear();
    }

    private FeedbackRuntimeProperties runtimeProps(int maxAttempts) {
        return new FeedbackRuntimeProperties(
                90, 60, 30, maxAttempts, 0, 0,
                600, 2, 4, 30, 500, 8192, 32, 3600, 5000, 100, 5, 5, 30, 5, 100);
    }

    private FeedbackSnapshotPort singleUnitSource() {
        return new FeedbackSnapshotPort() {
            public void authorize(AccessScope scope, long id) {}
            public Receipt export(Request r, AccessScope o, CallControl c, java.util.function.Consumer<List<Unit>> sink) {
                sink.accept(List.of(new Unit("C:1", Source.COMMENT, "1", "测试评论", "", false, null, "1")));
                return new Receipt(Instant.parse("2026-10-21T00:00:00Z"), new Counts(1, 0, 0, 0, 1));
            }
        };
    }

    private FeedbackJobStore.Job runUntilTerminal(MemoryFeedbackJobStore store, FeedbackAnalysisService service, UUID jobId) {
        for (int i = 0; i < 20; i++) {
            var job = store.get(jobId);
            if (!MemoryFeedbackJobStore.active(job.phase())) return job;
            service.advance(jobId);
        }
        return fail("Job did not reach terminal phase");
    }

    @Test
    void maxAttemptsOneStopsFeedbackCorrectionExceptionAfterSingleAttempt() {
        var calls = new AtomicInteger();
        var store = new MemoryFeedbackJobStore();
        var objects = new FeedbackObjects(new FileObjectStore(directory.resolve("corr")), json);
        FeedbackModels models = new FeedbackModels() {
            public String modelName() { return "synthetic-model"; }
            public String policyHash() { return "synthetic-v1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                calls.incrementAndGet();
                ModelBudget.execute(control, "synthetic-model", true, 1024,
                        () -> json.createObjectNode().set("usage", json.createObjectNode().put("prompt_tokens", 10).put("completion_tokens", 5)));
                return List.of(new Proposal("T1", "标题", "观察", "建议", List.of("UNKNOWN_ID")));
            }
        };
        var service = new FeedbackAnalysisService(store, objects, singleUnitSource(), models, FeedbackPolicy.defaults(), runtimeProps(1));
        var job = service.submit(UUID.randomUUID(), owner, request, null);
        var terminal = runUntilTerminal(store, service, job.id());
        assertEquals(Phase.FAILED, terminal.phase());
        assertEquals("INVALID_ANALYSIS", terminal.errorCode());
        assertEquals(1, calls.get());
        assertEquals(1, terminal.modelCalls());
    }

    @Test
    void maxAttemptsOneStopsInvalidAnalysisAfterSingleAttempt() {
        var calls = new AtomicInteger();
        var store = new MemoryFeedbackJobStore();
        var objects = new FeedbackObjects(new FileObjectStore(directory.resolve("invalid")), json);
        FeedbackModels models = new FeedbackModels() {
            public String modelName() { return "synthetic-model"; }
            public String policyHash() { return "synthetic-v1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                calls.incrementAndGet();
                ModelBudget.execute(control, "synthetic-model", true, 1024,
                        () -> json.createObjectNode().set("usage", json.createObjectNode().put("prompt_tokens", 10).put("completion_tokens", 5)));
                throw new AgentException("INVALID_ANALYSIS", "Synthetic invalid analysis");
            }
        };
        var service = new FeedbackAnalysisService(store, objects, singleUnitSource(), models, FeedbackPolicy.defaults(), runtimeProps(1));
        var job = service.submit(UUID.randomUUID(), owner, request, null);
        var terminal = runUntilTerminal(store, service, job.id());
        assertEquals(Phase.FAILED, terminal.phase());
        assertEquals("ATTEMPTS_EXHAUSTED", terminal.errorCode());
        assertEquals(1, calls.get());
        assertEquals(1, terminal.modelCalls());
    }

    @Test
    void stopAdmissionRefusesSecondPaidFeedbackAttemptEvenWithDefaultRuntimeProperties() throws Exception {
        assertSinglePaidDispatchUnderAdmission(true);
    }

    @Test
    void aOnlyAdmissionRefusesSecondPaidFeedbackAttemptEvenWithDefaultRuntimeProperties() throws Exception {
        assertSinglePaidDispatchUnderAdmission(false);
    }

    private void assertSinglePaidDispatchUnderAdmission(boolean pairStopAdmission) throws Exception {
        Path root = directory.resolve(pairStopAdmission ? "stop-admission" : "a-only-admission");
        Files.createDirectories(root);
        String modelId = EvaluationAOnlyCanonEntry.MODEL_A;
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        AtomicInteger httpHits = new AtomicInteger();
        String okBody = "{\"choices\":[{\"message\":{\"role\":\"assistant\",\"content\":\"{\\\"ok\\\":true}\"},\"finish_reason\":\"stop\"}],\"usage\":{\"prompt_tokens\":100,\"completion_tokens\":50}}";
        server.createContext("/chat/completions", exchange -> {
            try (exchange) {
                exchange.getRequestBody().readAllBytes();
                httpHits.incrementAndGet();
                byte[] bytes = okBody.getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().add("Content-Type", "application/json");
                exchange.sendResponseHeaders(200, bytes.length);
                exchange.getResponseBody().write(bytes);
            }
        });
        server.start();
        Path ledgerFile = root.resolve("ledger.json");
        try (var ledger = new EvaluationFeeLedger(ledgerFile, 5000, 2000,
                Map.of("chat:127.0.0.1:" + modelId, new EvaluationFeeLedger.Price(200, 800)))) {
            EvaluationFeeGate.Admission admission = pairStopAdmission
                    ? new EvaluationVideoCanonEntry.StopAdmission(ledger, root)
                    : new EvaluationAOnlyCanonEntry.AOnlyAdmission(ledger, root);
            EvaluationFeeGate.install(admission);

            var props = new DeepSeekProperties(URI.create("http://127.0.0.1:" + server.getAddress().getPort()),
                    "synthetic-key", modelId, modelId, Duration.ofSeconds(5), 384, 1024);
            var client = new DeepSeekClient(props, json, ContextPolicy.defaults(), null, null, ModelRecovery.NONE);

            var store = new MemoryFeedbackJobStore();
            var objects = new FeedbackObjects(new FileObjectStore(root.resolve("objects")), json);
            FeedbackModels models = new FeedbackModels() {
                public String modelName() { return modelId; }
                public String policyHash() { return "synthetic-v1"; }
                public List<Proposal> analyze(Input input, CallControl control) {
                    client.complete(modelId, List.of(Map.of("role", "user", "content", "hi")), 256, control, true);
                    throw new AgentException("INVALID_ANALYSIS", "HTTP 200 returned invalid business topics");
                }
            };
            var service = new FeedbackAnalysisService(store, objects, singleUnitSource(), models, FeedbackPolicy.defaults(),
                    runtimeProps(3));
            var job = service.submit(UUID.randomUUID(), owner, request, null);
            var terminal = runUntilTerminal(store, service, job.id());
            int rows = json.readTree(Files.readString(ledgerFile, StandardCharsets.UTF_8)).path("reservations").size();
            assertEquals(Phase.FAILED, terminal.phase());
            assertEquals("AUTOMATIC_RETRY_REFUSED", terminal.errorCode());
            assertEquals(1, httpHits.get());
            assertEquals(1, rows);
        } finally {
            server.stop(0);
        }
    }
}
