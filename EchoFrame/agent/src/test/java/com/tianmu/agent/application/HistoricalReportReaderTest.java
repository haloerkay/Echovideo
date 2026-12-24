package com.tianmu.agent.application;

import com.tianmu.agent.adapters.storage.MemoryRunRepository;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.feedback.FeedbackAnalysisService;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.store.ReportStore;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class HistoricalReportReaderTest {
    @Test void completedRankedQuotesOfferAReportWithoutGeneratingOne() {
        var owner = new AccessScope("demo", "alice", Set.of(1001L));
        var runId = UUID.randomUUID();
        var jobId = UUID.randomUUID();
        var date = LocalDate.of(2026, 10, 9).atStartOfDay();
        var request = new FeedbackAnalysis.Request(new DanmakuTypes.Query(1001L, date, date.plusDays(1)),
                Set.of(FeedbackAnalysis.Source.COMMENT), FeedbackAnalysis.Grounding.FEEDBACK_ONLY,
                null, null, "historical-test-v1");
        var cutoff = Instant.parse("2026-10-09T16:00:00Z");
        var binding = new FeedbackAnalysis.Binding(jobId, request, new FeedbackAnalysis.Counts(1, 0, 0, 0, 1),
                cutoff, "fixture", "fixture", "fixture");
        var evidence = new Evidence("saved", runId, owner, null, null, null, null, null, binding);
        var description = new ReportStore.Description(evidence.id(), cutoff.plusSeconds(3600L), "fixture");
        var source = new HistoricalReportReader.Source(null, description, evidence, Set.of(1001L), owner);
        var asset = mock(FeedbackAnalysis.Asset.class);
        var feedback = mock(FeedbackAnalysisService.class);
        var control = mock(CallControl.class);
        when(asset.request()).thenReturn(request);
        when(feedback.historicalAsset(jobId, owner)).thenReturn(asset);
        var unit = new FeedbackAnalysis.Unit("C:1", FeedbackAnalysis.Source.COMMENT, "1", "拍摄过程很清楚",
                "", false, null, "viewer", cutoff.minusSeconds(3600L), 12L);
        var original = new FeedbackAnalysisService.HistoricalQuote(unit, null);
        when(feedback.historicalQuotes(asset, "拍摄", null, 1, 0, 10, control))
                .thenReturn(new FeedbackAnalysisService.HistoricalQuotes(List.of(original), 1, 0));
        var result = new HistoricalReportReader(null, null, feedback)
                .deliverQuotes(source, evidence.id(), "拍摄", null, 1, 0, 10, control);
        assertTrue(result.terminalAnswer().text().contains("生成专题报告"));
        assertTrue(result.terminalAnswer().text().contains("12 赞"));
        assertTrue(result.terminalAnswer().userOnlyText());
        assertEquals(Map.of("historical", true, "matched_records", 1, "next_offset", 1, "complete", true), result.data());
    }

    @Test void readsTheExactSavedSourceAndPreservesHistoricalTimeWithoutModels(){
        var repo=new MemoryRunRepository();var owner=new AccessScope("demo","alice",Set.of(1001L,1002L));
        var run=repo.create("视频报告",owner,null,null,null).run();run.start();
        var old=Instant.parse("2026-10-01T00:00:00Z");
        var video=new VideoContent.Facts("video-content-v1",1001,"version-a",0,10000,"早期视频画面",List.of(new VideoContent.Moment(1000,"早期画面观察")),"","SAMPLED_FRAMES",List.of(1000L),"fixture",old);
        String id="ev_"+UUID.randomUUID();run.execution().evidence().put(new Evidence(id,run.id,owner,null,null,video));
        var report=repo.saveReport(run.id,owner,id,"<html>saved</html>".getBytes());run.succeed(new Answer("saved",List.of(id)));
        var reader=new HistoricalReportReader(repo,repo,null);var source=reader.source(run.id,report.artifactId(),owner,new TaskTypes.Specification("resource.lookup",Map.of(),Map.of()));
        var result=LookupFacts.normalize(reader.read(source,report.artifactId(),"summary",0,10));
        assertEquals(true,result.get("historical"));assertEquals("SOURCE_SNAPSHOT_ONLY",result.get("freshness"));
        assertEquals(old.toString(),result.get("data_as_of"));assertNotEquals(result.get("data_as_of"),result.get("generated_at"));
        assertEquals(id,source.report().evidenceId());
        assertEquals("TASK_CONSTRAINT_VIOLATION",assertThrows(AgentException.class,()->reader.source(run.id,report.artifactId(),owner,
                new TaskTypes.Specification("video.content",Map.of("video_id",1002),Map.of()))).code());
        assertThrows(AgentException.class,()->reader.source(run.id,report.artifactId(),new AccessScope("demo","bob",Set.of(1001L)),null));
        assertThrows(AgentException.class,()->reader.source(run.id,report.artifactId(),new AccessScope("demo","alice",Set.of(1002L)),null));
        assertThrows(AgentException.class,()->reader.source(run.id,"rp_"+UUID.randomUUID(),owner,null));
    }
}
