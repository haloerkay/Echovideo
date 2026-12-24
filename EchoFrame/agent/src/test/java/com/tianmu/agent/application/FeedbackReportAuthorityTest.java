package com.tianmu.agent.application;

import com.tianmu.agent.adapters.storage.MemoryRunRepository;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.DanmakuTypes.ReportRef;
import com.tianmu.agent.core.FeedbackAnalysis;
import com.tianmu.agent.core.PendingOperation;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.StopReason;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.hook.HookDispatcher;
import com.tianmu.agent.preparation.TaskMeaning;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.runtime.AgentRuntime;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.spi.CompletionEvaluator;
import com.tianmu.agent.runtime.store.ReportStore;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.tool.ToolCatalog;
import io.opentelemetry.api.OpenTelemetry;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

class FeedbackReportAuthorityTest {
    private final MemoryRunRepository repository = new MemoryRunRepository();
    private final FeedbackReportAuthority authority = new FeedbackReportAuthority(repository);
    private final BusinessCompletionEvaluator completion = new BusinessCompletionEvaluator();

    @Test void missingReportAndDifferentEvidenceCannotPassDelivery() {
        var run = prepare();
        var evidence = bindEvidence(run, "ev_current");
        run.execution().reportReady(evidence.id());
        var missing = ReportStore.reference(run.id, "rp_missing");
        run.execution().observe(call(), result(missing, evidence.id()));
        assertReportRejected(run);

        var other = bindEvidence(run, "ev_other");
        var saved = new ReportArtifacts(repository).reuseOrSave(run, other.id(), html("other evidence"));
        run.execution().observe(call(), result(saved, evidence.id()));
        assertReportRejected(run);

        var current = new ReportArtifacts(repository).reuseOrSave(run, evidence.id(), html("current evidence"));
        run.execution().observe(call(), result(current, evidence.id()));
        assertInstanceOf(CompletionEvaluator.Deliver.class, completion.evaluate(AgentRuntime.completionInput(run, authority)));
        var wrongLink = new ReportRef(current.artifactId(), missing.url());
        run.execution().observe(call(), result(wrongLink, evidence.id()));
        assertReportRejected(run);

        var tracer = OpenTelemetry.noop().getTracer("report-test");
        try (var hooks = new HookDispatcher(List.of(), tracer); var harness = new RuntimeHarness(tracer, hooks)) {
            var delivery = new DeliveryService(harness, authority);
            var proposal = new Answer("[查看报告](" + current.url() + ")", List.of(evidence.id()));
            assertEquals("REPORT_REQUIRED", assertThrows(AgentException.class, () ->
                    delivery.answer(run, proposal, delivery.reserve(run), StopReason.TOOL_DELIVERY)).code());
            assertNull(run.snapshot().answer());
        }
        run.cancel();
    }

    @Test void retryReusesReadyArtifactAndDuplicateCompletionOnlyDeliversOnce() {
        var run = prepare();
        var evidence = bindEvidence(run, "ev_report");
        var operation = new PendingOperation(UUID.randomUUID(), "feedback-report", run.deadline());
        var call = call();
        run.execution().observe(call, new ToolResult(call.name(), Map.of("status", "PENDING"), null, null, operation));
        run.waitFor(operation);

        var artifacts = new ReportArtifacts(repository);
        var stored = artifacts.reuseOrSave(run, evidence.id(), html("stored report"));
        assertEquals(stored, artifacts.reuseOrSave(run, evidence.id(), html("retry")));
        assertArrayEquals(html("stored report"), repository.report(run.id, run.owner, stored.artifactId()));
        assertEquals(1, run.events().after(0).events().stream().filter(event -> event.type().equals("ARTIFACT_READY")).count());

        var ready = result(stored, evidence.id());
        assertTrue(run.completeOperation(operation, ready));
        assertFalse(run.completeOperation(operation, ready));
        assertEquals(List.of(new ToolExchange(call, ready)), run.execution().exchanges());
        var proposal = assertInstanceOf(CompletionEvaluator.Deliver.class, completion.evaluate(AgentRuntime.completionInput(run, authority)));
        var tracer = OpenTelemetry.noop().getTracer("report-test");
        try (var hooks = new HookDispatcher(List.of(), tracer); var harness = new RuntimeHarness(tracer, hooks)) {
            var delivery = new DeliveryService(harness, authority);
            delivery.answer(run, proposal.draft(), delivery.reserve(run), proposal.reason());
        }
        assertEquals(Status.SUCCEEDED, run.snapshot().status());
        assertEquals(1, run.events().after(0).events().stream().filter(event -> event.type().equals("DONE")).count());
    }

    private void assertReportRejected(RunState run) {
        var decision = completion.evaluate(AgentRuntime.completionInput(run, authority));
        assertEquals("REPORT_REQUIRED", assertInstanceOf(CompletionEvaluator.Reject.class, decision).code());
    }

    private RunState prepare() {
        var run = repository.create("只根据视频1001的评论生成报告，不读取视频内容",
                new AccessScope("demo", "alice", Set.of(1001L)), null, null, null).run();
        run.start();
        var spec = TaskMeaning.defaults().resolve(run.query(), run.businessDate, run.createdAt, run.memory());
        run.prepared(new Result(Route.HARNESS, new PreparedRequest(run.message, run.query(), Emotion.UNKNOWN,
                Set.of(), Set.of(), Intent.DANMAKU_REPORT, spec, null), null, null));
        run.task(new TaskAssembler(new SkillCatalog(), new PromptCatalog(), new ToolCatalog()).assemble(run));
        return run;
    }

    private Evidence bindEvidence(RunState run, String id) {
        var request = FeedbackTaskPolicy.request(run.task().specification());
        var binding = new FeedbackAnalysis.Binding(UUID.randomUUID(), request, new FeedbackAnalysis.Counts(1,0,0,0,1),
                Instant.now(), "hash", "fixture", "fixture");
        var evidence = new Evidence(id, run.id, run.owner, null, null, null, null, null, binding);
        run.execution().evidence().put(evidence);
        return evidence;
    }

    private ToolCall call() { return new ToolCall("create_feedback_report", Map.of(), UUID.randomUUID().toString()); }

    private ToolResult result(ReportRef report, String evidence) {
        return new ToolResult("create_feedback_report", Map.of("status", "READY", "artifact_id", report.artifactId(), "url", report.url()), evidence);
    }

    private byte[] html(String text) { return ("<html>" + text + "</html>").getBytes(StandardCharsets.UTF_8); }
}
