package com.tianmu.agent;

import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.demo.DemoAdapters;
import com.tianmu.agent.model.ModelPort;
import com.tianmu.agent.runtime.*;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.tool.ToolDispatcher;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.test.web.servlet.MockMvc;
import java.util.*;
import com.tianmu.agent.harness.RuntimeHarness;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties = "harness.trace.directory=./target/test-traces/runtime")
@AutoConfigureMockMvc
class AgentRuntimeTest {
    @Autowired AgentRuntime runtime;
    @Autowired ToolDispatcher tools;
    @Autowired RunService runs;
    @Autowired MockMvc mvc;
    @Autowired RuntimeHarness harness;
    private AccessScope alice() { return new AccessScope("demo", "alice", Set.of(1001L)); }
    private RunState run(String message) { return new RunState(alice(), message); }
    private AgentRuntime with(ModelPort model) { return com.tianmu.agent.application.AgentRuntimeFactory.create(model, tools, harness); }
    @Test void anonymousProbesExposeStatusWithoutOpeningOtherManagementEndpoints() throws Exception {
        for (String probe : List.of("liveness", "readiness")) {
            String body = mvc.perform(get("/actuator/health/" + probe)).andExpect(status().isOk())
                    .andReturn().getResponse().getContentAsString();
            assertEquals("UP", new com.fasterxml.jackson.databind.ObjectMapper().readTree(body).path("status").asText());
            assertFalse(body.contains("components")); assertFalse(body.contains("details"));
        }
        mvc.perform(get("/actuator/env")).andExpect(status().isNotFound());
    }

    private Snapshot await(RunState run) throws InterruptedException {
        // This verifies functional async completion, not a three-second latency SLA.
        long end = System.nanoTime() + java.util.concurrent.TimeUnit.SECONDS.toNanos(10);
        while (!com.tianmu.agent.core.AgentTypes.terminal(run.snapshot().status()) && System.nanoTime() < end) Thread.sleep(10);
        return run.snapshot();
    }
    @Test void httpEntryCanDirectlyDeliverFaq() throws Exception {
        String body = mvc.perform(post("/api/agent/runs").header("Authorization", "Bearer demo-alice")
                .contentType("application/json;charset=UTF-8").content("{\"message\":\"你能做什么\"}"))
                .andExpect(status().isAccepted()).andReturn().getResponse().getContentAsString();
        UUID id = UUID.fromString(new com.fasterxml.jackson.databind.ObjectMapper().readTree(body).get("runId").asText());
        Snapshot snapshot = await(runs.owned(id, alice()));
        assertEquals(com.tianmu.agent.core.PreparationTypes.Route.FAQ, snapshot.route());
        assertEquals("demo-capabilities", snapshot.faqId()); assertEquals("2", snapshot.faqVersion());
        assertEquals(Status.SUCCEEDED, snapshot.status()); assertEquals(0, snapshot.modelCalls());
    }
    @Test void serviceEntryDefaultsMissingRangeToAllRetainedHistory() throws Exception {
        Snapshot snapshot = await(runs.create("查询视频1001的弹幕数", alice()));
        assertEquals(Status.SUCCEEDED, snapshot.status());
        assertEquals("danmaku.overview",snapshot.task().specification().type());
        var q=((com.tianmu.agent.core.TaskConditions.Report)snapshot.task().specification().typed()).query();
        assertTrue(q.allTime());assertEquals(com.tianmu.agent.core.DanmakuTypes.ALL_TIME_START,q.start());
        assertEquals(3,snapshot.preparationCalls());assertFalse(snapshot.answer().evidenceIds().isEmpty());
        assertEquals(com.tianmu.agent.core.PreparationTypes.Emotion.NEUTRAL, snapshot.preparation().emotion());
    }
    @Test void serviceEntryPassesPreparedQueryToHarnessWithOwnedEvidence() throws Exception {
        String message = "  查询视频1001昨天的弹幕数  ";
        RunState run = runs.create(message, alice()); Snapshot snapshot = await(run);
        assertEquals(Status.SUCCEEDED, snapshot.status());
        assertEquals(com.tianmu.agent.core.PreparationTypes.Route.HARNESS, snapshot.route());
        assertEquals(message, snapshot.preparation().originalQuery());
        assertEquals(message.strip(), snapshot.preparation().query());
        assertEquals(3, snapshot.steps()); assertFalse(snapshot.answer().evidenceIds().isEmpty());
    }

    @Test void demoCompletesWithOwnedEvidence() {
        RunState run = run("查询视频1001昨天的弹幕数");
        runtime.execute(run);
        assertEquals(Status.SUCCEEDED, run.snapshot().status());
        assertEquals(3, run.snapshot().steps());
        Evidence evidence = run.execution().evidence().get(run.snapshot().answer().evidenceIds().get(0));
        assertEquals(128L, evidence.data().value());
        assertTrue(evidence.data().demo());
        assertEquals(run.id, evidence.runId());
    }
    @Test void missingDateRequestsClarification() {
        RunState run = run("查询视频1001的弹幕数");
        runtime.execute(run);
        assertEquals(Status.NEEDS_INPUT, run.snapshot().status());
    }
    @Test void outOfScopeVideoFails() {
        RunState run = run("查询视频1002昨天的弹幕数");
        runtime.execute(run);
        assertEquals("FORBIDDEN", run.snapshot().errorCode());
        assertTrue(run.execution().evidence().isEmpty());
    }
    @Test void toolCannotRunBeforeSkillActivation() {
        RunState run = run("x");
        with(ctx -> Decision.tool("query_video_metrics", Map.of())).execute(run);
        assertEquals("TOOL_NOT_AVAILABLE", run.snapshot().errorCode());
    }
    @Test void repeatedCallsStopLoop() {
        RunState run = run("x");
        with(ctx -> new Decision(Kind.TOOL,new ToolCall("read_skill",Map.of("name","video-metrics"),java.util.UUID.randomUUID().toString()),null,null)).execute(run);
        assertEquals("NO_PROGRESS", run.snapshot().errorCode());
    }
    @Test void unsafeNativeBatchIsRejectedBeforeActivatingAnySkill() {
        RunState run=run("x");
        with(ctx->new Decision(Kind.TOOL,new ToolCall("read_skill",Map.of("name","video-content"),"p1","g"),null,null,
                List.of(new ToolCall("read_skill",Map.of("name","video-metrics"),"p2","g")))).execute(run);
        assertEquals("INVALID_DECISION",run.snapshot().errorCode());assertTrue(run.execution().activeSkills().isEmpty());assertTrue(run.execution().observations().isEmpty());
    }
    @Test void independentNativeBatchExecutesBothReadsBeforeAnotherModelCall() {
        var dispatcher=org.mockito.Mockito.mock(ToolDispatcher.class);var seen=new ArrayList<String>();
        org.mockito.Mockito.when(dispatcher.clarificationCall(org.mockito.ArgumentMatchers.anyString())).thenAnswer(invocation->new ToolCall("ask_clarification",Map.of("question",invocation.getArgument(0,String.class))));
        org.mockito.Mockito.when(dispatcher.definitions(org.mockito.ArgumentMatchers.any(RunState.class))).thenReturn(List.of(new ToolDefinition("read_a","",Map.of()),new ToolDefinition("read_b","",Map.of()),new ToolDefinition("ask_clarification","",Map.of())));
        org.mockito.Mockito.when(dispatcher.capabilities(org.mockito.ArgumentMatchers.any(RunState.class),org.mockito.ArgumentMatchers.anyList())).thenReturn(CapabilityDirectory.empty());
        org.mockito.Mockito.when(dispatcher.execute(org.mockito.ArgumentMatchers.any(),org.mockito.ArgumentMatchers.any())).thenAnswer(invocation->{ToolCall call=invocation.getArgument(0);if(call.name().equals("ask_clarification"))return new ToolResult(call.name(),Map.of(),null,null,null,call.arguments().get("question").toString());seen.add(call.name());return new ToolResult(call.name(),Map.of(),null);});
        org.mockito.Mockito.when(dispatcher.dispatch(org.mockito.ArgumentMatchers.any(),org.mockito.ArgumentMatchers.any())).thenAnswer(invocation->new ToolDispatcher.Completed(dispatcher.execute(invocation.getArgument(0),invocation.getArgument(1))));
        var a=new ToolCall("read_a",Map.of(),"p1","g");var b=new ToolCall("read_b",Map.of(),"p2","g");RunState run=run("x");
        com.tianmu.agent.application.AgentRuntimeFactory.create(ctx->ctx.observations().isEmpty()?new Decision(Kind.TOOL,a,null,null,List.of(b)):Decision.clarify("已读取，请补充重点"),dispatcher,harness).execute(run);
        assertEquals(List.of("read_a","read_b"),seen);assertEquals(3,run.execution().observations().size());assertEquals(2,run.snapshot().modelCalls());assertEquals(Status.NEEDS_INPUT,run.snapshot().status());
    }
    @Test void unknownEvidenceIsRejected() {
        RunState run = run("x");
        with(ctx -> Decision.answer("unsupported", List.of("ev_forged"))).execute(run);
        assertEquals("INVALID_EVIDENCE", run.snapshot().errorCode());
    }
    @Test void cancellationPreventsExecutionAndFinalAnswer() {
        RunState run = run("查询视频1001昨天的弹幕数");
        run.cancel();
        runtime.execute(run);
        run.succeed(new Answer("late answer", List.of()));
        assertEquals(Status.CANCELLED, run.snapshot().status());
        assertNull(run.snapshot().answer());
    }
    @Test void unrecognizedArgumentsCannotInjectScope() {
        RunState run = run("x");
        with(ctx -> Decision.tool("read_skill", Map.of("name","video-metrics","tenant_id","other"))).execute(run);
        assertEquals("TOOL_FAILURE_LIMIT", run.snapshot().errorCode());
        assertEquals(2,run.execution().observations().size());
        assertTrue(run.execution().observations().stream().allMatch(r->r.data().get("error_code").equals("INVALID_ARGUMENTS")));
        assertTrue(run.execution().observations().stream().noneMatch(r->r.data().toString().contains("tenant_id")));
        assertEquals(alice(),run.owner);assertTrue(run.execution().evidence().isEmpty());
    }
    @Test void evidenceCannotBeReadFromAnotherRun() {
        RunState first = run("查询视频1001昨天的弹幕数");
        runtime.execute(first);
        String evidenceId = first.snapshot().answer().evidenceIds().get(0);
        RunState second = run("x");
        second.execution().activateSkill("video-content");
        with(ctx -> Decision.tool("read_result", Map.of("result_id", evidenceId))).execute(second);
        assertEquals("RESULT_NOT_FOUND", second.snapshot().errorCode());
    }
    @Test void invalidRequestAndIdentityAreRejected() throws Exception {
        mvc.perform(post("/api/agent/runs").contentType("application/json")
                .content("{\"message\":\"hello\"}")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/agent/runs").header("Authorization", "Bearer demo-alice")
                .contentType("application/json").content("{\"message\":\" \"}"))
                .andExpect(status().isBadRequest());
    }
    @Test void w3cTraceParentIsPropagatedToRunAndResponse() throws Exception {
        String traceId = "123456789012345678901234567890ab";
        mvc.perform(post("/api/agent/runs").header("Authorization", "Bearer demo-alice")
                .header("traceparent", "00-" + traceId + "-1234567890123456-01")
                .contentType("application/json").content("{\"message\":\"hello\"}"))
                .andExpect(status().isAccepted()).andExpect(header().string("X-Trace-ID", traceId))
                .andExpect(jsonPath("$.traceId").value(traceId));
    }
    @Test void statusAndSseDoNotExposeAnotherUsersRun() throws Exception {
        RunState run = runs.create("hello", alice());
        mvc.perform(get("/api/agent/runs/" + run.id).header("Authorization", "Bearer demo-bob"))
                .andExpect(status().isNotFound());
        mvc.perform(get("/api/agent/runs/" + run.id + "/events").header("Authorization", "Bearer demo-bob"))
                .andExpect(status().isNotFound());
    }
    @Test void completedRunReplaysSseEvents() throws Exception {
        RunState run = runs.create("hello", alice());
        for (int i = 0; i < 100 && !com.tianmu.agent.core.AgentTypes.terminal(run.snapshot().status()); i++)
            Thread.sleep(10);
        assertEquals(Status.NEEDS_INPUT, run.snapshot().status());
        var request = mvc.perform(get("/api/agent/runs/" + run.id + "/events")
                .header("Authorization", "Bearer demo-alice")).andExpect(request().asyncStarted()).andReturn();
        mvc.perform(asyncDispatch(request)).andExpect(status().isOk())
                .andExpect(content().string(org.hamcrest.Matchers.containsString("event:DONE")));
    }
}
