package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import com.tianmu.agent.runtime.control.CallControl;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestReporter;
import org.junit.jupiter.api.io.TempDir;

import java.lang.management.ManagementFactory;
import java.lang.management.ThreadMXBean;
import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Reproducible offline same-sample comparison between the direct ranked-originals path
 * ({@code feedback-ranked-comments-v1}) and the original bounded classification path ({@code feedback-quick-v1}).
 * Run with {@code -Dranked.benchmark.runs=20} for 20-iteration P50/P95 distribution metrics.
 */
class RankedCommentsComparisonBenchmarkTest {
    @TempDir Path tempDir;

    private static final int DATASET_SIZE = 10_858;
    private static final int RUNS = Math.max(1, Integer.getInteger("ranked.benchmark.runs", 3));
    private static final AccessScope OWNER = new AccessScope("bench-tenant", "bench-creator", Set.of(42L));
    private static final LocalDate BUSINESS_DATE = LocalDate.of(2026, 11, 10);
    private static final Instant FIXED_AT = Instant.parse("2026-11-10T02:00:00Z");

    private record RunStats(
            double top5ExactAccuracy,
            double searchExactAccuracy,
            long falseMetadataMatches,
            int backgroundModelCalls,
            long promptJsonBytes,
            long estimatedPromptTokens,
            long latencyNanos,
            long allocatedBytes,
            long peakHeapDeltaBytes) {}

    @Test
    @SuppressWarnings("unchecked")
    void compareDirectRankedPathVsClassificationPathOnIdenticalSample(TestReporter reporter) throws Exception {
        var json = new ObjectMapper().findAndRegisterModules();
        List<Unit> dataset = buildDeterministicDataset(DATASET_SIZE);
        List<String> expectedTop5Ids = List.of("C:4", "C:1", "C:2", "C:3", "C:101");

        // Warmup once to minimize JIT skew before timed iterations.
        runRankedPass(tempDir.resolve("warmup-ranked"), json, dataset, expectedTop5Ids);
        runQuickClassificationPass(tempDir.resolve("warmup-quick"), json, dataset, expectedTop5Ids);

        var rankedRuns = new ArrayList<RunStats>(RUNS);
        var quickRuns = new ArrayList<RunStats>(RUNS);
        for (int i = 0; i < RUNS; i++) {
            rankedRuns.add(runRankedPass(tempDir.resolve("ranked-" + i), json, dataset, expectedTop5Ids));
            quickRuns.add(runQuickClassificationPass(tempDir.resolve("quick-" + i), json, dataset, expectedTop5Ids));
        }

        var rFirst = rankedRuns.get(0);
        var qFirst = quickRuns.get(0);
        double[] rankedMs = rankedRuns.stream().mapToDouble(r -> r.latencyNanos() / 1_000_000.0).sorted().toArray();
        double[] quickMs = quickRuns.stream().mapToDouble(r -> r.latencyNanos() / 1_000_000.0).sorted().toArray();

        long rankedAvgAlloc = Math.round(rankedRuns.stream().mapToLong(RunStats::allocatedBytes).average().orElse(0));
        long quickAvgAlloc = Math.round(quickRuns.stream().mapToLong(RunStats::allocatedBytes).average().orElse(0));
        long rankedMaxHeap = rankedRuns.stream().mapToLong(RunStats::peakHeapDeltaBytes).max().orElse(0);
        long quickMaxHeap = quickRuns.stream().mapToLong(RunStats::peakHeapDeltaBytes).max().orElse(0);

        String summary = String.format(Locale.ROOT,
                "BENCHMARK_10858 runs=%d | "
                        + "ranked(top5Acc=%.2f searchAcc=%.2f metaFP=%d bgCalls=%d promptBytes=%d estTokens=%d p50Ms=%.2f p95Ms=%.2f avgAllocMB=%.2f peakHeapDeltaMB=%.2f) | "
                        + "quick(top5Acc=%.2f searchAcc=%.2f metaFP=%d bgCalls=%d promptBytes=%d estTokens=%d p50Ms=%.2f p95Ms=%.2f avgAllocMB=%.2f peakHeapDeltaMB=%.2f)",
                RUNS,
                rFirst.top5ExactAccuracy(), rFirst.searchExactAccuracy(), rFirst.falseMetadataMatches(),
                rFirst.backgroundModelCalls(), rFirst.promptJsonBytes(), rFirst.estimatedPromptTokens(),
                percentile(rankedMs, 0.50), percentile(rankedMs, 0.95),
                rankedAvgAlloc / (1024.0 * 1024.0), rankedMaxHeap / (1024.0 * 1024.0),
                qFirst.top5ExactAccuracy(), qFirst.searchExactAccuracy(), qFirst.falseMetadataMatches(),
                qFirst.backgroundModelCalls(), qFirst.promptJsonBytes(), qFirst.estimatedPromptTokens(),
                percentile(quickMs, 0.50), percentile(quickMs, 0.95),
                quickAvgAlloc / (1024.0 * 1024.0), quickMaxHeap / (1024.0 * 1024.0));
        System.out.println(summary);
        reporter.publishEntry("ranked_vs_quick_benchmark", summary);

        assertEquals(1.0, rFirst.top5ExactAccuracy());
        assertEquals(1.0, rFirst.searchExactAccuracy());
        assertEquals(0L, rFirst.falseMetadataMatches());
        assertEquals(0, rFirst.backgroundModelCalls());
        assertEquals(0L, rFirst.promptJsonBytes());
        assertTrue(qFirst.backgroundModelCalls() >= 1);
        assertTrue(qFirst.promptJsonBytes() > 0L);
        if (rankedAvgAlloc > 0 && quickAvgAlloc > 0) {
            assertTrue(rankedAvgAlloc < quickAvgAlloc,
                    "Direct ranked path should allocate less thread memory than building quick-chat classification batches");
        }
    }

    @SuppressWarnings("unchecked")
    private RunStats runRankedPass(Path dir, ObjectMapper json, List<Unit> dataset, List<String> expectedTop5) {
        var objects = new FeedbackObjects(new FileObjectStore(dir), json);
        var store = new MemoryFeedbackJobStore();
        var calls = new AtomicInteger();
        var promptBytes = new AtomicLong();
        var models = new FeedbackModels() {
            public String modelName() { return "bench-fixture"; }
            public String policyHash() { return "bench-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                calls.incrementAndGet();
                promptBytes.addAndGet(objects.bytes(input));
                return fail("Direct ranked path must not invoke background classification models");
            }
        };
        var service = new FeedbackAnalysisService(store, objects, fixedSnapshotPort(dataset), models, FeedbackPolicy.defaults());
        service.clock(Clock.fixed(FIXED_AT, DanmakuTypes.ZONE));
        var req = new Request(
                new DanmakuTypes.Query(42L, DanmakuTypes.ALL_TIME_START, FIXED_AT.atZone(DanmakuTypes.ZONE).toLocalDateTime()),
                Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.RANKED_COMMENTS_VERSION);

        long allocBefore = currentThreadAllocatedBytes();
        long heapBefore = usedHeapBytes();
        long t0 = System.nanoTime();

        var job = service.submit(UUID.randomUUID(), OWNER, req, null);
        service.advance(job.id());
        service.advance(job.id());
        assertEquals(Phase.READY, store.get(job.id()).phase(), () -> "Ranked job error: " + store.get(job.id()).errorCode());
        var asset = service.asset(job.id(), OWNER, req);
        var originals = service.read(asset, "originals", 0, 10);
        var topIds = ((List<Map<String, Object>>) originals.get("originals")).stream()
                .limit(5).map(m -> String.valueOf(m.get("id"))).toList();
        var searchHit = service.search(asset, "配乐音量稍微偏大", 0, 10);
        var metaHit = service.search(asset, "author", 0, 10);
        var broadHit = service.search(asset, "日常观后感编号", 0, 10);

        long elapsed = System.nanoTime() - t0;
        long peakHeapDelta = Math.max(0L, usedHeapBytes() - heapBefore);
        long allocDelta = Math.max(0L, currentThreadAllocatedBytes() - allocBefore);

        double top5Acc = matchCount(expectedTop5, topIds) / 5.0;
        boolean searchOk = ((Number) searchHit.get("matched_records")).intValue() == 3
                && ((Number) searchHit.get("direct_text_matches")).intValue() == 2
                && ((Number) searchHit.get("context_only_matches")).intValue() == 1
                && ((Number) broadHit.get("matched_records")).intValue() == DATASET_SIZE - 6;
        long metaFp = ((Number) metaHit.get("matched_records")).longValue();

        return new RunStats(top5Acc, searchOk ? 1.0 : 0.0, metaFp,
                calls.get(), promptBytes.get(), 0L, elapsed, allocDelta, peakHeapDelta);
    }

    @SuppressWarnings("unchecked")
    private RunStats runQuickClassificationPass(Path dir, ObjectMapper json, List<Unit> dataset, List<String> expectedTop5) {
        var objects = new FeedbackObjects(new FileObjectStore(dir), json);
        var store = new MemoryFeedbackJobStore();
        var calls = new AtomicInteger();
        var promptBytes = new AtomicLong();
        var models = new FeedbackModels() {
            public String modelName() { return "bench-fixture"; }
            public String policyHash() { return "bench-h1"; }
            public List<Proposal> analyze(Input input, CallControl control) {
                calls.incrementAndGet();
                promptBytes.addAndGet(objects.bytes(input));
                var ids = input.groups().stream().map(Group::id).toList();
                return List.of(new Proposal("T1", "综合反馈讨论", "包含热评与日常讨论。", "", ids));
            }
        };
        var service = new FeedbackAnalysisService(store, objects, fixedSnapshotPort(dataset), models, FeedbackPolicy.defaults());
        service.clock(Clock.fixed(FIXED_AT, DanmakuTypes.ZONE));
        var req = new Request(
                new DanmakuTypes.Query(42L, DanmakuTypes.ALL_TIME_START, FIXED_AT.atZone(DanmakuTypes.ZONE).toLocalDateTime()),
                Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.QUICK_CHAT_VERSION);

        long allocBefore = currentThreadAllocatedBytes();
        long heapBefore = usedHeapBytes();
        long t0 = System.nanoTime();

        var job = service.submit(UUID.randomUUID(), OWNER, req, null);
        for (int i = 0; i < 64 && MemoryFeedbackJobStore.active(store.get(job.id()).phase()); i++) {
            service.advance(job.id());
        }
        assertEquals(Phase.READY, store.get(job.id()).phase());
        var asset = service.asset(job.id(), OWNER, req);
        var topics = service.read(asset, "topics", 0, 10);
        assertFalse(((List<?>) topics.get("topics")).isEmpty());
        var originals = service.read(asset, "originals", 0, 10);
        var topIds = ((List<Map<String, Object>>) originals.get("originals")).stream()
                .limit(5).map(m -> String.valueOf(m.get("id"))).toList();
        var searchHit = service.search(asset, "配乐音量稍微偏大", 0, 10);
        var metaHit = service.search(asset, "author", 0, 10);
        var broadHit = service.search(asset, "日常观后感编号", 0, 10);

        long elapsed = System.nanoTime() - t0;
        long peakHeapDelta = Math.max(0L, usedHeapBytes() - heapBefore);
        long allocDelta = Math.max(0L, currentThreadAllocatedBytes() - allocBefore);

        double top5Acc = matchCount(expectedTop5, topIds) / 5.0;
        boolean searchOk = ((Number) searchHit.get("matched_records")).intValue() == 3
                && ((Number) searchHit.get("direct_text_matches")).intValue() == 2
                && ((Number) searchHit.get("context_only_matches")).intValue() == 1
                && ((Number) broadHit.get("matched_records")).intValue() == DATASET_SIZE - 6;
        long metaFp = ((Number) metaHit.get("matched_records")).longValue();
        long bytes = promptBytes.get();
        // Conservative UTF-8 JSON to token estimate (~3.0 bytes per token for Chinese + JSON keys).
        long estTokens = Math.round(bytes / 3.0);

        return new RunStats(top5Acc, searchOk ? 1.0 : 0.0, metaFp,
                calls.get(), bytes, estTokens, elapsed, allocDelta, peakHeapDelta);
    }

    private static FeedbackSnapshotPort fixedSnapshotPort(List<Unit> dataset) {
        return new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long videoId) {}
            public Receipt export(Request request, AccessScope caller, CallControl control,
                                  java.util.function.Consumer<List<Unit>> sink) {
                long users = dataset.stream().filter(u -> !u.author() && u.userId() != null)
                        .map(Unit::userId).distinct().count();
                sink.accept(dataset.subList(0, 5000));
                sink.accept(dataset.subList(5000, dataset.size()));
                return new Receipt(FIXED_AT, new Counts(dataset.size(), 0, 0, 0, users));
            }
        };
    }

    private static List<Unit> buildDeterministicDataset(int total) {
        var units = new ArrayList<Unit>(total);
        Instant t = FIXED_AT.minusSeconds(20_000);
        // Top 5 synthetic ground truth by likes desc: C:4 (2400), C:1 (1950), C:2 (1620), C:3 (1280), C:101 (940)
        units.add(new Unit("C:1", Source.COMMENT, "1", "开场镜头很稳", "", false, null, "u1", t.plusSeconds(1), 1950L));
        units.add(new Unit("C:2", Source.COMMENT, "2", "字幕节奏挺舒服", "", false, null, "u2", t.plusSeconds(2), 1620L));
        units.add(new Unit("C:3", Source.COMMENT, "3", "这段配乐音量稍微偏大", "", false, null, "u3", t.plusSeconds(3), 1280L));
        units.add(new Unit("C:4", Source.COMMENT, "4", "建议结尾加一下总结", "", false, null, "u4", t.plusSeconds(4), 2400L));
        units.add(new Unit("C:101", Source.COMMENT, "101", "同意楼上建议调小一点",
                "[{\"id\":\"3\",\"author\":false,\"text\":\"这段配乐音量稍微偏大\"}]",
                false, null, "u5", t.plusSeconds(5), 940L));
        for (int i = 6; i <= total; i++) {
            String id = "C:" + (1000 + i);
            String msg = i == 5000 ? "感觉配乐音量稍微偏大一点" : "日常观后感编号" + i + "，画面和剪辑整体不错";
            String ctx = (i % 10 == 0) ? "[{\"id\":\"1\",\"author\":false,\"text\":\"父评关注画面节奏与收音\"}]": "";
            long likes = (i % 50) + 1L;
            units.add(new Unit(id, Source.COMMENT, Integer.toString(1000 + i), msg, ctx, false, null, "u" + i, t.plusSeconds(i), likes));
        }
        return units;
    }

    private static int matchCount(List<String> expected, List<String> actual) {
        int hit = 0;
        for (int i = 0; i < expected.size() && i < actual.size(); i++) {
            if (expected.get(i).equals(actual.get(i))) hit++;
        }
        return hit;
    }

    private static double percentile(double[] sorted, double p) {
        if (sorted.length == 0) return 0.0;
        int idx = Math.min(sorted.length - 1, Math.max(0, (int) Math.ceil(p * sorted.length) - 1));
        return sorted[idx];
    }

    private static long currentThreadAllocatedBytes() {
        ThreadMXBean bean = ManagementFactory.getThreadMXBean();
        if (bean instanceof com.sun.management.ThreadMXBean sun && sun.isThreadAllocatedMemorySupported()) {
            return sun.getCurrentThreadAllocatedBytes();
        }
        return 0L;
    }

    private static long usedHeapBytes() {
        var rt = Runtime.getRuntime();
        return rt.totalMemory() - rt.freeMemory();
    }
}
