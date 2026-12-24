package com.tianmu.agent.feedback;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.runtime.control.CallControl;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** Temporary vector storage owned by one analysis. Instances are not shared across calls. */
final class MemoryFeedbackVectorIndex implements FeedbackVectorIndex {
    private final int dimension;
    private final Map<Namespace, Map<Reference, Entry>> rows = new HashMap<>();

    MemoryFeedbackVectorIndex(int dimension) {
        if (dimension <= 0) throw new IllegalArgumentException("Invalid vector dimension");
        this.dimension = dimension;
    }

    @Override public int dimension() {
        return dimension;
    }

    @Override public void upsert(Namespace namespace, List<Entry> entries, CallControl control) {
        check(control);
        var batch = new HashMap<Reference, Entry>();
        for (var entry : entries) {
            entry.reference().requireSource(namespace.source());
            norm(entry.vector());
            batch.put(entry.reference(), entry);
        }
        check(control);
        rows.computeIfAbsent(namespace, ignored -> new HashMap<>()).putAll(batch);
    }

    @Override public Map<Reference, Entry> fetchEntries(Namespace namespace, List<Reference> references,
                                                       CallControl control) {
        check(control);
        var stored = rows.getOrDefault(namespace, Map.of());
        var found = new HashMap<Reference, Entry>();
        for (var reference : references) {
            reference.requireSource(namespace.source());
            var entry = stored.get(reference);
            if (entry != null) found.put(reference, entry);
        }
        return Map.copyOf(found);
    }

    @Override public Map<Reference, List<Float>> fetch(Namespace namespace, List<Reference> references,
                                                      CallControl control) {
        var found = new HashMap<Reference, List<Float>>();
        fetchEntries(namespace, references, control).forEach((ref, entry) -> found.put(ref, entry.vector()));
        return Map.copyOf(found);
    }

    @Override public List<Candidate> search(Namespace namespace, List<Float> vector, int limit, CallControl control) {
        check(control);
        if (limit <= 0) throw new IllegalArgumentException("Invalid vector search limit");
        double queryNorm = norm(vector);
        var matched = new ArrayList<Candidate>();
        for (var entry : rows.getOrDefault(namespace, Map.of()).values()) {
            check(control);
            double dot = 0;
            double storedNorm = 0;
            for (int i = 0; i < dimension; i++) {
                double value = entry.vector().get(i);
                dot += value * vector.get(i);
                storedNorm += value * value;
            }
            matched.add(new Candidate(entry.reference(), dot / (queryNorm * Math.sqrt(storedNorm))));
        }
        return matched.stream().sorted(Comparator.comparingDouble(Candidate::similarity).reversed()
                .thenComparing(candidate -> candidate.reference().recordId())
                .thenComparing(candidate -> candidate.reference().contentVersion())).limit(limit).toList();
    }

    @Override public void delete(Namespace namespace, List<Reference> references, CallControl control) {
        check(control);
        references.forEach(reference -> reference.requireSource(namespace.source()));
        var stored = rows.get(namespace);
        if (stored != null) references.forEach(stored::remove);
    }

    private double norm(List<Float> vector) {
        if (vector.size() != dimension) throw new IllegalArgumentException("Invalid vector dimension");
        double normSquared = 0;
        for (float value : vector) {
            if (!Float.isFinite(value)) throw new IllegalArgumentException("Invalid vector value");
            normSquared += (double) value * value;
        }
        if (normSquared == 0) throw new IllegalArgumentException("Zero vector");
        return Math.sqrt(normSquared);
    }

    private static void check(CallControl control) {
        control.checkpoint();
        if (!Instant.now().isBefore(control.deadline())) {
            throw new AgentException("DEADLINE_EXCEEDED", "Vector index deadline exceeded");
        }
    }
}
