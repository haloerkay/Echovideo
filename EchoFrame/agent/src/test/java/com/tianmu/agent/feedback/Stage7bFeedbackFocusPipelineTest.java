package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.DanmakuTypes;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackCompression.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import com.tianmu.agent.model.deepseek.*;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.runtime.control.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.*;
import java.util.*;

import static org.junit.jupiter.api.Assertions.*;

class Stage7bFeedbackFocusPipelineTest {

    @TempDir
    Path tempDir;

    @Test
    void focusRecallRescuesRareFocusRecordsFrom5000PlusPoolWithZeroPartitionError() {
        var json = new ObjectMapper().findAndRegisterModules();
        var objects = new FeedbackObjects(new FileObjectStore(tempDir.resolve("obj")), json);
        var compression = new FeedbackCompression(null, null, FeedbackCompressionProperties.defaults(), json);
        compression.tieredPolicy(new FeedbackTieredProperties(true, 16384));
        var control = new CallControl(Instant.now().plusSeconds(10), new CancellationToken());

        // Build >5,000 comments: 4,997 popular generic comments + 3 rare niche comments mentioning 屏幕闪屏
        var rows = new ArrayList<Unit>(5020);
        Instant baseTime = Instant.parse("2026-11-05T00:00:00Z");
        for (int i = 1; i <= 5000; i++) {
            String text = switch (i) {
                case 4998 -> "用两天低亮度下屏幕闪屏特别明显，眼睛看久了很酸";
                case 4999 -> "夜里关灯看视频屏幕闪屏调光受不了，充电也偏慢";
                case 5000 -> "价格太贵了但更在意低亮度屏幕闪屏到底修没修";
                default -> "这期视频拍得真好整体体验很棒点赞支持一下" + (i % 5);
            };
            long likes = i <= 4997 ? 5000L - (i % 200) : 1L;
            rows.add(new Unit("C:" + i, Source.COMMENT, "" + i, text, "", false, null, "user" + i, baseTime.plusSeconds(i), likes));
        }

        var parts = List.of(compression.prepare(Source.COMMENT, rows, control));
        var part = parts.get(0);
        // Simulate compressed material where only top popular expression entered initial material inputs (none of 4998..5000)
        var initialUnits = part.eligible().subList(0, 5);
        var initialGroups = initialUnits.stream()
                .map(u -> new Group(u.id(), u.source(), u.text(), "", false, null, 1L, List.of(u.id()), "C1", u.likeCount()))
                .toList();
        var c1Members = new ArrayList<String>();
        for (int i = 0; i < 4000; i++) c1Members.add(part.eligible().get(i).id());
        var c1Reps = initialUnits.stream().map(u -> compression.representativeFor(u, 1L, "h1")).toList();
        var unclassified = new ArrayList<String>();
        for (int i = 4000; i < part.eligible().size(); i++) unclassified.add(part.eligible().get(i).id());

        var counts = new Counts(part.eligible().size(), 0, 0, 0, part.eligible().size());
        var manifest = new Blob("fb_" + "a".repeat(32) + ".json", 1, "b".repeat(64));
        var material = new Material(FeedbackCompression.RERANK_VERSION, FeedbackCompressionProperties.defaults(), "rev1",
                manifest, counts, counts, part.excluded(), part.eligible().size(),
                List.of(new Cluster("C1", c1Members, c1Reps)),
                List.of(new Input(WorkKind.CLASSIFY, initialGroups, List.of(), null)),
                initialGroups.size(), 1024, unclassified, List.of(), null, null);

        var augmented = FeedbackFocusRecall.augment(material, parts, "屏幕闪屏与价格充电", compression, objects);
        var recalledIds = augmented.inputs().get(0).groups().stream().map(Group::id).collect(java.util.stream.Collectors.toSet());
        assertTrue(recalledIds.contains("C:4998"));
        assertTrue(recalledIds.contains("C:4999"));
        assertTrue(recalledIds.contains("C:5000"));
        assertEquals("屏幕闪屏与价格充电", augmented.inputs().get(0).reportFocus());

        // Partition invariant must reconcile cleanly in FeedbackReportJson
        var scope = new AccessScope("t", "u", Set.of(10005L), "", Set.of(10005L));
        var request = new Request(
                new DanmakuTypes.Query(10005L, LocalDateTime.of(2026, 11, 3, 0, 0), LocalDateTime.of(2026, 11, 10, 0, 0)),
                Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.RERANK_VERSION, false, "屏幕闪屏与价格充电");
        var asset = new Asset(UUID.randomUUID(), UUID.randomUUID(), "t", "u", request, new Snapshot("feedback-snapshot-v1", Instant.now(), counts, List.of(), manifest.sha256()), List.of(), "m", "p", null, List.of());

        var g4998 = augmented.inputs().get(0).groups().stream().filter(g -> g.id().equals("C:4998")).findFirst().orElseThrow();
        var topic = new Topic("T1", "屏幕闪屏问题反馈", "低亮度下观众反映存在明显闪屏观感偏累。", "", List.of("C:4998"), 1, 0,
                new Selection(List.of("C:4998"), List.of(), "COHERENT", true, "原话支撑"));
        var reportJson = FeedbackReportJson.build(asset, augmented, List.of(topic), t -> List.of(g4998));
        assertEquals("屏幕闪屏与价格充电", reportJson.scope().get("report_focus"));

        byte[] htmlBytes = FeedbackReportHtml.renderSnapshot(reportJson, sink -> part.eligible().forEach(sink));
        String html = new String(htmlBytes, StandardCharsets.UTF_8);
        assertTrue(html.contains("EchoFrame 专题反馈报告"));
        assertTrue(html.contains("专题聚焦：屏幕闪屏与价格充电"));
        assertTrue(html.contains("<title>专题反馈报告 |"));
    }

    @Test
    void resultCacheKeyIsolatesFocusAndRerankHashReflectsVersionV6() {
        var json = new ObjectMapper().findAndRegisterModules();
        var cache = new FeedbackResultCache(json, FeedbackReusePolicy.defaults(), null);
        var query = new DanmakuTypes.Query(10005L, LocalDateTime.of(2026, 11, 1, 0, 0), LocalDateTime.of(2026, 11, 2, 0, 0));
        var owner = new AccessScope("t", "u", Set.of(10005L));
        var baseReq = new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.RERANK_VERSION);
        var focusReq = new Request(query, Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.RERANK_VERSION, false, "仅看屏幕闪屏");

        var baseJob = new FeedbackJobStore.Job(UUID.randomUUID(), UUID.randomUUID(), owner, baseReq, Phase.ANALYZING, Instant.now(), Instant.now().plusSeconds(30), 1000, 10, 0, 0, "m", "p", null, null, null, null, 0, 0);
        var focusJob = new FeedbackJobStore.Job(UUID.randomUUID(), UUID.randomUUID(), owner, focusReq, Phase.ANALYZING, Instant.now(), Instant.now().plusSeconds(30), 1000, 10, 0, 0, "m", "p", null, null, null, null, 0, 0);

        var groups = List.of(new Group("G1", Source.COMMENT, "原话", "", false, null, 1, List.of("C:1")));
        var baseInput = new Input(WorkKind.CLASSIFY, groups, List.of(), null);
        var focusInput = new Input(WorkKind.CLASSIFY, groups, List.of(), null, null, null, false, "仅看屏幕闪屏");

        assertNotEquals(cache.key(baseJob, baseInput), cache.key(focusJob, focusInput));
        assertNotEquals(cache.key(baseJob, baseInput), cache.key(focusJob, baseInput));

        var catalog = new PromptCatalog();
        var props = new DeepSeekProperties(java.net.URI.create("https://api.deepseek.com"), "test-key", "deepseek-chat", "deepseek-chat", Duration.ofSeconds(3), 384, 3072);
        var ds = new DeepSeekFeedbackModels(new DeepSeekClient(props, json), props, json, catalog);
        String expected = FeedbackObjects.sha((catalog.text("feedback.confirm-reranked") + "\n" + catalog.text("feedback.write-report") + "|two-stage-v7|" + props.analysisProtocolRevision()).getBytes(StandardCharsets.UTF_8));
        assertEquals(expected, ds.rerankConfirmationHash());
    }
}
