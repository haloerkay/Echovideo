package com.tianmu.agent.harness;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.application.AgentRuntimeFactory;
import com.tianmu.agent.config.ExecutionConfiguration;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PendingOperation;
import com.tianmu.agent.runtime.*;
import com.tianmu.agent.skill.SkillCatalog;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.*;
import java.util.*;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.IntFunction;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ToolFailureConsistencyTest {
    @org.junit.jupiter.api.Test
    void interruptingSiblingDoesNotCancelParent() throws Exception {
        var workers = ExecutionConfiguration.standalone("failure-sibling", 2, 2, 4);
        var started = new CountDownLatch(1);
        var interrupted = new CountDownLatch(1);
        try (var fixture = new HarnessLifecycleTest.Fixture()) {
            var tools = HarnessLifecycleTest.dispatcher(new SkillCatalog(), (query, scope) -> {
                try {
                    if (query.date().equals(today.minusDays(1))) {
                        assertTrue(started.await(3, TimeUnit.SECONDS));
                        throw new AgentException("FORBIDDEN", "fixture");
                    }
                    started.countDown();
                    interrupted.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException stopped) {
                    interrupted.countDown();
                    Thread.currentThread().interrupt();
                }
                throw new AgentException("CANCELLED", "fixture");
            }, fixture.harness);
            var run = fixture.run();
            run.start();
            run.execution().activateSkill("video-metrics");
            var executor = new ToolBatchExecutor(fixture.harness, workers, true, 2);
            var failure = assertThrows(AgentException.class, () ->
                    executor.execute(run, List.of(call(1, "group"), call(2, "group")), tools));
            assertEquals("FORBIDDEN", failure.code());
            assertTrue(interrupted.await(3, TimeUnit.SECONDS));
            workers.getThreadPoolExecutor().shutdown();
            assertTrue(workers.getThreadPoolExecutor().awaitTermination(3, TimeUnit.SECONDS));
            assertEquals(Status.RUNNING, run.snapshot().status());
        } finally {
            workers.shutdown();
        }
    }

    private static final ZoneId ZONE = ZoneId.of("Asia/Shanghai");
    private String forcedFailure;
    private final LocalDate today = LocalDate.now(ZONE);

    private ToolCall call(int day, String group) {
        return new ToolCall("query_video_metrics", Map.of("video_id", 1001, "metric", "bullet_count",
                "date", today.minusDays(day).toString()), "call-" + day, group);
    }

    private Decision batch(int first, int size) {
        String group = "group-" + first;
        var others = new ArrayList<ToolCall>();
        for (int i = 1; i < size; i++) others.add(call(first + i, group));
        return new Decision(Kind.TOOL, call(first, group), null, null, others);
    }

    private record Outcome(String code, int turns, int attempts, List<ToolExchange> history) {}

    private Outcome execute(boolean parallel, IntFunction<Decision> script, Set<Integer> successes,
                            PendingOperation.Continuation saved, ToolBatchLedger ledger) {
        var workers = ExecutionConfiguration.standalone("failure-test", 2, 2, 4);
        try (var fixture = new HarnessLifecycleTest.Fixture()) {
            var attempts = new AtomicInteger();
            var turns = new AtomicInteger();
            var tools = HarnessLifecycleTest.dispatcher(new SkillCatalog(), (query, scope) -> {
                attempts.incrementAndGet();
                int day = (int) (today.toEpochDay() - query.date().toEpochDay());
                if (!successes.contains(day))
                    throw new AgentException(forcedFailure != null ? forcedFailure : day % 2 == 0 ? "TOOL_TEMPORARY_ERROR" : "TOOL_CALL_TIMEOUT", "fixture");
                return new MetricData(query.videoId(), query.date(), query.metric(), 42, "v1", "fixture",
                        Instant.now(), ZONE.getId(), true, true);
            }, fixture.harness);
            var runtime = AgentRuntimeFactory.create(ctx -> script.apply(turns.getAndIncrement()), tools, fixture.harness);
            var executor = new ToolBatchExecutor(fixture.harness, workers, parallel, 2);
            ReflectionTestUtils.setField(runtime, "toolBatches", executor);
            if (ledger != null) {
                ReflectionTestUtils.setField(runtime, "batchLedger", ledger);
                ReflectionTestUtils.setField(executor, "ledger", ledger);
            }
            var run = fixture.run();
            if (saved == null) run.execution().activateSkill("video-metrics");
            else run.execution().restore(saved);
            runtime.execute(run);
            return new Outcome(run.snapshot().errorCode(), turns.get(), attempts.get(), run.execution().exchanges());
        } finally {
            workers.shutdown();
        }
    }

    private PendingOperation.Continuation roundTrip(List<ToolExchange> history) throws Exception {
        var operation = new PendingOperation(UUID.randomUUID(), "example-export", Instant.now().plusSeconds(60));
        var saved = new PendingOperation.Continuation(operation, Set.of("video-metrics"), history, null, null);
        var mapper = new ObjectMapper().findAndRegisterModules();
        return mapper.readValue(mapper.writeValueAsBytes(saved), PendingOperation.Continuation.class);
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void consecutiveFailuresStopBeforeFourthHandlerAndPairEveryCall(boolean parallel) {
        var ledger = mock(ToolBatchLedger.class);
        var out = execute(parallel, turn -> batch(2 * turn + 1, 2), Set.of(), null, ledger);
        assertEquals("TOOL_FAILURE_LIMIT", out.code());
        assertEquals(2, out.turns());
        assertEquals(3, out.attempts());
        assertEquals(4, out.history().size());
        for (int i = 0; i < 4; i++) {
            var item = out.history().get(i);
            assertEquals("call-" + (i + 1), item.call().providerCallId());
            if (i < 3) assertEquals(i + 1, item.result().data().get("attempt"));
            else {
                assertEquals("TOOL_FAILURE_LIMIT", item.result().data().get("error_code"));
                assertEquals(false, item.result().data().get("handler_executed"));
            }
            verify(ledger).complete(any(), eq(i % 2), same(item.result()), eq(false));
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void singleCallAfterBatchHasSameLimitAcrossContinuation(boolean parallel) throws Exception {
        var live = execute(parallel, t -> t == 0 ? batch(1, 2) : batch(t + 2, 1), Set.of(), null, null);
        var saved = roundTrip(live.history().subList(0, 2));
        var resumed = execute(parallel, t -> batch(t + 3, 1), Set.of(), saved, null);
        assertEquals("TOOL_FAILURE_LIMIT", resumed.code());
        assertEquals(1, resumed.attempts());
        assertEquals(resumed.code(), live.code());
        assertEquals(2 + resumed.attempts(), live.attempts());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void orderedSuccessResetsStreakAndPreservesBatchIndices(boolean parallel) {
        var ledger = mock(ToolBatchLedger.class);
        var out = execute(parallel, t -> t == 0 ? batch(1, 4) : batch(4 + t, 1), Set.of(2), null, ledger);
        assertEquals("TOOL_FAILURE_LIMIT", out.code());
        assertEquals(5, out.attempts());
        assertEquals(2, out.turns());
        var results = out.history();
        assertNotNull(results.get(1).result().evidenceId());
        assertEquals(1, results.get(2).result().data().get("attempt"));
        assertEquals(2, results.get(3).result().data().get("attempt"));
        var ordered = inOrder(ledger);
        for (int i = 0; i < 4; i++) {
            ordered.verify(ledger).complete(any(), eq(i), same(results.get(i).result()), eq(i == 1));
        }
        if (parallel) verify(ledger).replay(any(), eq(3));
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void rejectedBatchCostsOneCorrectionAndNoHandlerAttempts(boolean parallel) throws Exception {
        var duplicate = call(1, "group-1");
        var invalid = new Decision(Kind.TOOL, duplicate, null, null,
                List.of(new ToolCall(duplicate.name(), duplicate.arguments(), "duplicate", "group-1")));
        var live = execute(parallel, t -> t == 0 ? invalid : batch(t + 1, 1), Set.of(), null, null);
        assertEquals("TOOL_FAILURE_LIMIT", live.code());
        assertEquals(3, live.attempts());
        var resumed = execute(parallel, t -> batch(t + 2, 1), Set.of(), roundTrip(live.history().subList(0, 2)), null);
        assertEquals(live.code(), resumed.code());
        assertEquals(live.attempts(), resumed.attempts());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void restoredLimitStopsBeforeMoreWork(boolean parallel) throws Exception {
        var out = execute(parallel, t -> batch(1, 4), Set.of(), null, null);
        assertEquals(3, out.attempts());
        assertEquals(4, out.history().size());
        var resumed = execute(parallel, t -> batch(5, 1), Set.of(), roundTrip(out.history()), null);
        assertEquals("TOOL_FAILURE_LIMIT", resumed.code());
        assertEquals(0, resumed.turns());
        assertEquals(0, resumed.attempts());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void fatalFailureIsNeverReturnedForReplanning(boolean parallel) {
        for (String code : List.of("FORBIDDEN", "STORAGE_FENCED", "INVALID_TOOL_RESULT")) {
            forcedFailure = code;
            var out = execute(parallel, t -> batch(1, 2), Set.of(), null, null);
            assertEquals(code, out.code());
            assertEquals(1, out.turns());
            assertTrue(out.history().isEmpty());
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void batchKeepsRecoverableMediaErrorAndSuccessfulSibling(boolean parallel) {
        forcedFailure = "VIDEO_MODEL_TIMEOUT";
        var out = execute(parallel, t -> t == 0 ? batch(1, 2) : Decision.clarify("请确认日期"),
                Set.of(2), null, null);
        assertEquals(2, out.turns());
        assertEquals(2, out.attempts());
        assertEquals("VIDEO_MODEL_TIMEOUT", out.history().get(0).result().data().get("error_code"));
        assertEquals(false, out.history().get(0).result().data().get("retryable"));
        assertNotNull(out.history().get(1).result().evidenceId());
    }
}
