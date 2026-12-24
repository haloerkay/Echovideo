package com.tianmu.agent.feedback;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.FeedbackAnalysis.Source;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.CancellationToken;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.List;
import java.util.Map;

import static com.tianmu.agent.feedback.FeedbackVectorIndex.*;
import static org.junit.jupiter.api.Assertions.*;

class MemoryFeedbackVectorIndexTest {
    private final CallControl control = new CallControl(Instant.now().plusSeconds(10), new CancellationToken());
    private final Namespace namespace = new Namespace("tenant", "owner", 23L, Source.COMMENT, "version");
    private final Reference first = new Reference("C:1", "a".repeat(64));
    private final Reference second = new Reference("C:2", "b".repeat(64));

    @Test void preservesProvenanceAndReturnsOnlyExactVersionsInTheSameNamespace() {
        var index = new MemoryFeedbackVectorIndex(2);
        var provenance = new Provenance(Origin.REPORT_ANALYSIS, Instant.EPOCH, "version");
        var stored = new Entry(first, List.of(1f, 0f), provenance);
        index.upsert(namespace, List.of(stored, new Entry(second, List.of(0f, 1f))), control);
        var edited = new Reference(first.recordId(), "0".repeat(64));
        assertEquals(Map.of(first, stored), index.fetchEntries(namespace, List.of(first, edited), control));
        assertTrue(index.fetchEntries(new Namespace("tenant", "other", 23L, Source.COMMENT, "version"),
                List.of(first), control).isEmpty());
        assertEquals(List.of(new Candidate(first, 1)), index.search(namespace, List.of(2f, 0f), 1, control));
        index.delete(namespace, List.of(first), control);
        assertEquals(Map.of(second, List.of(0f, 1f)), index.fetch(namespace, List.of(first, second), control));
    }

    @Test void rejectsInvalidBatchesBeforeStoringEntriesAndChecksDeadline() {
        var index = new MemoryFeedbackVectorIndex(2);
        assertThrows(IllegalArgumentException.class, () -> index.upsert(namespace,
                List.of(new Entry(first, List.of(1f, 0f)), new Entry(second, List.of(0f))), control));
        assertTrue(index.fetch(namespace, List.of(first, second), control).isEmpty());
        assertEquals("DEADLINE_EXCEEDED", assertThrows(AgentException.class,
                () -> index.fetch(namespace, List.of(first),
                        new CallControl(Instant.EPOCH, new CancellationToken()))).code());
    }
}
