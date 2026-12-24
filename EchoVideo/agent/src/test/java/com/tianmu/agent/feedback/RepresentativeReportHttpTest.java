package com.tianmu.agent.feedback;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.model.ModelPort;
import com.tianmu.agent.runtime.*;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.web.servlet.MockMvc;
import org.junit.jupiter.api.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import static org.mockito.Mockito.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties={"agent.preparation.deterministic-routing=true","agent.policy-snapshot.enabled=true","agent.feedback.compression.enabled=true","harness.trace.directory=./var/test-representative-http-trace"})
@AutoConfigureMockMvc
@Import(RepresentativeReportHttpTest.Vectors.class)
class RepresentativeReportHttpTest {
    @TestConfiguration static class Vectors {
        @Bean FeedbackEmbedding representativeEmbedding(){return new FeedbackEmbedding(){public String version(){return "fixture-text-v1";}public int dimension(){return 3;}public List<List<Float>> embed(List<String> input,com.tianmu.agent.runtime.control.CallControl c){return input.stream().map(t->List.of(1f,0f,0f)).toList();}};}
        @Bean FeedbackVectorIndex representativeVectors(){var v=mock(FeedbackVectorIndex.class);when(v.dimension()).thenReturn(3);when(v.fetch(any(),anyList(),any())).thenReturn(Map.of());return v;}
    }
    @Autowired RunService runs;@Autowired MockMvc mvc;@Autowired FeedbackAnalysisService analysis;
    @org.springframework.boot.test.mock.mockito.SpyBean FeedbackPreparationService preparation;
    @MockBean ModelPort model;@MockBean FeedbackSnapshotPort source;
    @org.springframework.boot.test.mock.mockito.SpyBean FeedbackModels feedbackModels;
    final AccessScope owner=new AccessScope("demo","alice",Set.of(1001L));
    final AtomicBoolean empty=new AtomicBoolean(),noise=new AtomicBoolean(),single=new AtomicBoolean(),authorized=new AtomicBoolean(true);
    @BeforeEach void script(){
        empty.set(false);noise.set(false);single.set(false);authorized.set(true);
        doAnswer(inv->{if(!authorized.get())throw new AgentException("FORBIDDEN","fixture revoked");return null;}).when(source).authorize(any(),anyLong());
        when(source.export(any(),any(),any(),any())).thenAnswer(inv->{Request request=inv.getArgument(0);java.util.function.Consumer<List<Unit>> sink=inv.getArgument(3);var rows=new ArrayList<Unit>();
            if(!empty.get())for(var s:request.sources())for(int i=1;i<=(single.get()?(s==Source.COMMENT?1:0):20);i++)rows.add(new Unit((s==Source.COMMENT?"C:":"D:")+i,s,""+i,noise.get()?"[笑哭]":i==1?"背景音乐盖住了人声":"[笑哭]声音太小听不清楚","",false,s==Source.DANMAKU?1000L:null,"viewer"+i,request.query().end().minusSeconds(1).atZone(DanmakuTypes.ZONE).toInstant(),i==1?120L:1L));
            sink.accept(rows);return new FeedbackSnapshotPort.Receipt(Instant.now(),new Counts(rows.stream().filter(r->r.source()==Source.COMMENT).count(),rows.stream().filter(r->r.source()==Source.DANMAKU).count(),0,0,rows.stream().map(Unit::userId).distinct().count()));});
        when(model.decide(any(),any())).thenAnswer(inv->{ModelContext c=inv.getArgument(0);
            assertTrue(c.observations().stream().noneMatch(r->r.pending()!=null));
            if(!c.activeSkills().contains("audience-report"))return Decision.tool("read_skill",Map.of("name","audience-report"));
            assertTrue(c.availableTools().stream().noneMatch(t->Set.of("analyze_comments","analyze_danmaku","create_feedback_report").contains(t.name())));
            var materials=c.observations().stream().filter(r->r.tool().equals("prepare_feedback_materials")).findFirst();
            if(materials.isEmpty())return Decision.tool("prepare_feedback_materials",Map.of());
            assertFalse(materials.get().data().toString().contains("背景音乐"),"Main Agent must receive references, not material bodies");
            return Decision.tool("generate_feedback_report",Map.of("materials_id",materials.get().data().get("materials_id")));
        });
    }
    @Test void threeToolWorkflowSavesStructuredJsonAndEnforcesReportAccess()throws Exception{exercise();}
    @Test void emptySnapshotIsSuccessfulTextOnly()throws Exception{
        empty.set(true);
        assertEmptyReport(awaitReport(),"这段时间没有新增评论或弹幕");
    }
    @Test void emptyMaterialsCompleteBeforeTheModelCanAnswerWithoutAReport() throws Exception {
        empty.set(true);
        var directAnswers = new java.util.concurrent.atomic.AtomicInteger();
        doAnswer(inv -> {
            ModelContext context = inv.getArgument(0);
            if (!context.activeSkills().contains("audience-report"))
                return Decision.tool("read_skill", Map.of("name", "audience-report"));
            var material = context.observations().stream().filter(r -> r.tool().equals("prepare_feedback_materials")).findFirst();
            if (material.isEmpty()) return Decision.tool("prepare_feedback_materials", Map.of());
            assertEquals(0L, ((Number) ((Map<?, ?>) material.get().data().get("summary")).get("eligible")).longValue());
            directAnswers.incrementAndGet();
            return Decision.answer("这段时间没有可分析的留言。", List.of(material.get().evidenceId()));
        }).when(model).decide(any(), any());

        var run = awaitReport();
        assertEquals(Status.SUCCEEDED, run.snapshot().status(), () -> String.valueOf(run.snapshot().errorCode()));
        assertTrue(run.snapshot().answer().text().startsWith("这段时间没有新增评论或弹幕"));
        assertEquals(0, directAnswers.get(), "A proven empty snapshot needs no more model calls");
        assertEquals(1, run.snapshot().modelCalls());
        assertEquals(List.of("read_skill", "prepare_feedback_materials"),
                run.execution().exchanges().stream().map(exchange -> exchange.call().name()).toList());
        assertReportAbsent(run);
    }
    @Test void onlyNoiseIsSuccessfulTextOnly()throws Exception{
        noise.set(true);
        assertEmptyReport(awaitReport(),"这段时间查到观众评论 20 条、弹幕 20 条");
    }
    @Test void revokedVideoAccessPreventsEarlyEmptyDelivery() throws Exception {
        empty.set(true);
        doAnswer(inv -> {
            authorized.set(false);
            return inv.callRealMethod();
        }).when(preparation).verifyEmptyMaterials(any(), any(), any(), any(), any(), any());
        try {
            var run = awaitReport();
            assertEquals(Status.FAILED, run.snapshot().status());
            assertEquals("FORBIDDEN", run.snapshot().errorCode());
            assertTrue(run.execution().artifactEvidence().isEmpty());
        } finally {
            authorized.set(true);
        }
    }
    @Test void noConfirmedTopicsWithNormalVolumeFailsWithoutAnArtifact()throws Exception{
        preparation.configureRerank(true,(query,documents,control)->new FeedbackReranker.Result(Collections.nCopies(documents.size(),1d),50L),FeedbackReusePolicy.defaults());
        doReturn(List.of()).when(feedbackModels).confirmReranked(any(),any());
        try{
            var run=awaitReport();
            assertEquals(Status.FAILED,run.snapshot().status());
            assertEquals("REPORT_NO_TOPICS",run.snapshot().errorCode());
            assertEquals(FeedbackChatSummary.NO_TOPICS,run.snapshot().answer().text());
            assertReportAbsent(run);
        }finally{preparation.configureRerank(false,null,FeedbackReusePolicy.defaults());}
    }
    private RunState awaitReport()throws InterruptedException{
        var run=runs.create("只根据视频1001的评论和弹幕生成报告，不读取视频内容",owner);
        long end=System.nanoTime()+TimeUnit.SECONDS.toNanos(30);
        while(!AgentTypes.terminal(run.snapshot().status()) && System.nanoTime()<end)Thread.sleep(20);
        assertTrue(AgentTypes.terminal(run.snapshot().status()));
        return run;
    }
    private void assertEmptyReport(RunState run,String expected)throws Exception{
        assertEquals(Status.SUCCEEDED,run.snapshot().status(),()->String.valueOf(run.snapshot().errorCode()));
        assertTrue(run.snapshot().answer().text().startsWith(expected),run.snapshot().answer().text());
        var receipt=run.execution().observations().stream().filter(r->r.tool().equals("prepare_feedback_materials")).findFirst().orElseThrow();
        assertEquals(List.of(receipt.evidenceId()),run.snapshot().answer().evidenceIds());
        assertEquals(0L,((Number)((Map<?,?>)receipt.data().get("summary")).get("eligible")).longValue());
        assertTrue(run.execution().observations().stream().noneMatch(r->r.tool().equals("generate_feedback_report")));
        assertFalse(receipt.data().containsKey("url"));
        assertFalse(receipt.data().containsKey("json_url"));
        assertReportAbsent(run);
    }
    private void assertReportAbsent(RunState run)throws Exception{
        assertTrue(run.execution().artifactEvidence().isEmpty());
        var job=analysis.forRun(run.id);
        assertEquals("RESULT_NOT_FOUND",assertThrows(AgentException.class,()->preparation.storedReportJson(job.id(),owner)).code());
        mvc.perform(get("/api/agent/runs/"+run.id+"/reports/rp_"+UUID.randomUUID()).header("Authorization","Bearer demo-alice"))
                .andExpect(status().isNotFound());
    }
    @Test void tieredDirectProtocolUsesTheSameReportToolAndJsonEndpoint()throws Exception{
        var calls=new java.util.concurrent.atomic.AtomicInteger();
        preparation.configureRerank(true,(query,documents,control)->{
            calls.incrementAndGet();
            return new FeedbackReranker.Result(java.util.Collections.nCopies(documents.size(),1d),50L);
        },FeedbackReusePolicy.defaults());
        try{
            var run=runs.create("只根据视频1001的评论和弹幕生成报告，不读取视频内容",owner);
            long end=System.nanoTime()+TimeUnit.SECONDS.toNanos(30);
            while(!AgentTypes.terminal(run.snapshot().status()) && System.nanoTime()<end)Thread.sleep(20);
            assertEquals(Status.SUCCEEDED,run.snapshot().status(),()->String.valueOf(run.snapshot().errorCode()));
            assertEquals(FeedbackCompression.RERANK_VERSION,analysis.forRun(run.id).request().rulesVersion());
            var receipt=run.execution().observations().stream().filter(r->r.tool().equals("generate_feedback_report")).findFirst().orElseThrow();
            mvc.perform(get(receipt.data().get("json_url").toString()).header("Authorization","Bearer demo-alice"))
                    .andExpect(status().isOk()).andExpect(jsonPath("$.method.eligible_comments").value(20))
                    .andExpect(jsonPath("$.method.eligible_danmaku").value(20)).andExpect(jsonPath("$.method.raw").doesNotExist())
                    .andExpect(jsonPath("$.method.route").doesNotExist()).andExpect(jsonPath("$.method.model_bytes").doesNotExist());
            assertEquals("DIRECT_LLM",preparation.materials(analysis.forRun(run.id).id(),owner,run.callControl()).screeningLedger().get("route"));
            assertEquals(0,calls.get());
        }finally{preparation.configureRerank(false,null,FeedbackReusePolicy.defaults());}
    }
    @Test void aSingleCommentAndNoDanmakuProduceASingleObservation()throws Exception{
        single.set(true);var run=runs.create("只根据视频1001的评论和弹幕生成报告，不读取视频内容",owner);long end=System.nanoTime()+TimeUnit.SECONDS.toNanos(30);
        while(!AgentTypes.terminal(run.snapshot().status()) && System.nanoTime()<end)Thread.sleep(20);
        assertEquals(Status.SUCCEEDED,run.snapshot().status(),()->String.valueOf(run.snapshot().errorCode()));
        var receipt=run.execution().observations().stream().filter(r->r.tool().equals("generate_feedback_report")).findFirst().orElseThrow();
        mvc.perform(get(receipt.data().get("json_url").toString()).header("Authorization","Bearer demo-alice")).andExpect(status().isOk()).andExpect(jsonPath("$.method.eligible_comments").value(1)).andExpect(jsonPath("$.method.unclassified").doesNotExist()).andExpect(jsonPath("$.unclassifiedExamples[0].text").value("背景音乐盖住了人声"));
        var asset=analysis.historicalAsset(analysis.forRun(run.id).id(),owner);var summary=analysis.read(asset,"summary",0,1);
        assertTrue(summary.containsKey("assigned_counts"));assertFalse(summary.containsKey("counts"));assertTrue(summary.toString().contains("unclassified"));assertFalse(summary.toString().contains("背景音乐"));
    }
    private void exercise()throws Exception{
        var run=awaitReport();
        assertEquals(Status.SUCCEEDED,run.snapshot().status(),()->String.valueOf(run.snapshot().errorCode()));
        assertTrue(run.task().resourceVersions().containsKey(com.tianmu.agent.application.TaskAssembler.COMPRESSION_RESOURCE));
        var receipt=run.execution().observations().stream().filter(r->r.tool().equals("generate_feedback_report")).findFirst().orElseThrow();
        String answer=run.snapshot().answer().text();
        assertTrue(answer.contains("观众原话"),answer);
        assertTrue(answer.contains(receipt.data().get("url").toString()));
        String htmlUrl = receipt.data().get("url").toString();
        var reportResponse = mvc.perform(get(htmlUrl).header("Authorization", "Bearer demo-alice"))
                .andExpect(status().isOk())
                .andExpect(header().string("Content-Security-Policy", FeedbackReportSecurity.responsePolicy()))
                .andReturn().getResponse();
        var pool = FeedbackEditorialLayoutTest.searchData(new String(reportResponse.getContentAsByteArray(),
                java.nio.charset.StandardCharsets.UTF_8)).path("originalSearchPool");
        assertEquals(40, pool.size());
        {
            assertTrue(pool.findValuesAsText("text").contains("[笑哭]声音太小听不清楚"));
            assertTrue(pool.findValues("playbackMs").stream().anyMatch(point -> point.asLong() == 1000));
        }
        mvc.perform(get(htmlUrl)).andExpect(status().isUnauthorized());
        String url=receipt.data().get("json_url").toString();
        var response=mvc.perform(get(url).header("Authorization","Bearer demo-alice")).andExpect(status().isOk())
                .andExpect(jsonPath("$.schemaVersion").value("feedback-report-json-v1"))
                .andExpect(jsonPath("$.method.eligible_comments").value(20))
                .andExpect(jsonPath("$.method.eligible_danmaku").value(20))
                .andExpect(jsonPath("$.originalSearchPool.length()").value(40));
        {
            response.andExpect(jsonPath("$.originalSearchPool[1].text").value("[笑哭]声音太小听不清楚"))
                    .andExpect(jsonPath("$.originalSearchPool[1].likes").value(1))
                    .andExpect(jsonPath("$.originalSearchPool[1].createdAt").exists())
                    .andExpect(jsonPath("$.originalSearchPool[1].userId").doesNotExist())
                    .andExpect(jsonPath("$.originalSearchPool[20].source").value("DANMAKU"))
                    .andExpect(jsonPath("$.originalSearchPool[20].playbackMs").value(1000));
            var terms=preparation.storedReportJson(analysis.forRun(run.id).id(),owner).keywords();
            assertTrue(terms.stream().anyMatch(term->term.word().equals("声音") && term.records()==38),terms::toString);
        }
        mvc.perform(get(url)).andExpect(status().isUnauthorized());mvc.perform(get(url).header("Authorization","Bearer demo-bob")).andExpect(result->assertTrue(Set.of(403,404).contains(result.getResponse().getStatus())));
        mvc.perform(get(url.replace("rp_","rp_0000")).header("Authorization","Bearer demo-alice")).andExpect(result->assertTrue(Set.of(400,404).contains(result.getResponse().getStatus())));
        authorized.set(false);mvc.perform(get(url).header("Authorization","Bearer demo-alice")).andExpect(status().isForbidden());
    }
}
