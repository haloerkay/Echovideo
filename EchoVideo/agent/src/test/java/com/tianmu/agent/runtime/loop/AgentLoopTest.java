package com.tianmu.agent.runtime.loop;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.Answer;
import com.tianmu.agent.core.AgentTypes.Decision;
import com.tianmu.agent.core.AgentTypes.Kind;
import com.tianmu.agent.core.AgentTypes.ToolCall;
import com.tianmu.agent.core.AgentTypes.ToolResult;
import com.tianmu.agent.core.PendingOperation;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.Predicate;

import static org.junit.jupiter.api.Assertions.*;

class AgentLoopTest {
    @Test void yieldsWhileWaitingAndResumesWithTheRemainingTurnBudget() {
        var loop = new AgentLoop();
        var host = new ScriptedHost();
        var call = new ToolCall("lookup", Map.of(), "call-1");
        var answer = new Answer("Result reviewed", List.of("evidence-1"));
        host.decisions.add(new Decision(Kind.TOOL, call, null, null));
        host.decisions.add(Decision.answer(answer.text(), answer.evidenceIds()));
        host.toolResults = List.of(new ToolResult(call.name(), Map.of(), null, null,
                new PendingOperation(UUID.randomUUID(), "lookup", Instant.MAX)));

        loop.run(host);

        assertEquals(List.of(3), host.remainingByTurn);
        assertEquals(List.of(call), host.executedCalls);
        assertEquals(1, host.decisions.size(), "Awaiting an operation yields before the next model call");
        assertFalse(host.atLimit);
        assertNull(host.delivered);

        loop.run(host);
        assertEquals(List.of(3), host.remainingByTurn, "A still-pending result cannot open a model turn");

        host.committedResults = List.of(new ToolResult(call.name(), Map.of(), "evidence-1"));
        loop.run(host);

        assertEquals(List.of(3, 2), host.remainingByTurn);
        assertEquals(List.of(call), host.executedCalls);
        assertEquals(answer, host.delivered);
        assertFalse(host.atLimit);
    }

    @Test void rejectsConflictingTerminalProposalsAfterTheWholeBatch() {
        var host = new ScriptedHost();
        var first = new ToolCall("first", Map.of(), "call-1", "group");
        var second = new ToolCall("second", Map.of(), "call-2", "group");
        host.decisions.add(new Decision(Kind.TOOL, first, null, null, List.of(second)));
        host.toolResults = List.of(
                new ToolResult(first.name(), Map.of(), null, new Answer("First", List.of())),
                new ToolResult(second.name(), Map.of(), null, null, null, "Which one?"));

        var rejected = assertThrows(AgentException.class, () -> new AgentLoop().run(host));

        assertEquals("INVALID_TOOL_RESULT", rejected.code());
        assertEquals(List.of(first, second), host.executedCalls);
        assertNull(host.delivered);
    }

    @Test void anExhaustedRunAsksTheHostToFinalizeWithoutAnotherTurn() {
        var host = new ScriptedHost();
        host.completedTurns = 3;

        new AgentLoop().run(host);

        assertTrue(host.atLimit);
        assertTrue(host.remainingByTurn.isEmpty());
    }

    private static final class ScriptedHost implements AgentLoop.Host, AgentLoop.Turn {
        private final ArrayDeque<Decision> decisions = new ArrayDeque<>();
        private final List<Integer> remainingByTurn = new ArrayList<>();
        private final List<ToolCall> executedCalls = new ArrayList<>();
        private List<ToolResult> toolResults = List.of();
        private List<ToolResult> committedResults = List.of();
        private int completedTurns;
        private boolean atLimit;
        private Answer delivered;

        @Override
        public boolean settle(AgentLoop.Proposal proposal) {
            if (committedResults.stream().anyMatch(result -> result.pending() != null)) return true;
            delivered = proposal.answer();
            return delivered != null;
        }

        @Override
        public AgentLoop.TurnBudget begin() {
            return new AgentLoop.TurnBudget(completedTurns, 3);
        }

        @Override
        public boolean inTurn(int remaining, Predicate<AgentLoop.Turn> advance) {
            remainingByTurn.add(remaining);
            completedTurns++;
            return advance.test(this);
        }

        @Override
        public Decision requestModel() {
            return decisions.remove();
        }

        @Override
        public boolean executeTools(List<ToolCall> calls, Predicate<List<ToolResult>> settle) {
            executedCalls.addAll(calls);
            committedResults = toolResults;
            return settle.test(committedResults);
        }

        @Override
        public boolean executeClarification(String question, Predicate<List<ToolResult>> settle) {
            throw new AssertionError("Unexpected clarification");
        }

        @Override
        public void finishAtLimit() {
            atLimit = true;
        }
    }
}
