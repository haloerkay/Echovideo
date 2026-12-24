package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.model.ContextPolicy;
import com.tianmu.agent.model.HarnessContextBuilder;
import com.tianmu.agent.model.ModelPort;
import com.tianmu.agent.runtime.*;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.web.servlet.MockMvc;
import org.junit.jupiter.api.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import static org.mockito.Mockito.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties={"agent.preparation.deterministic-routing=true","harness.trace.directory=./var/test-feedback-http-trace"})
@AutoConfigureMockMvc
class FeedbackHttpWorkflowTest {
    @Autowired MockMvc mvc;@Autowired ObjectMapper json;@Autowired RunService runs;
    @Autowired com.tianmu.agent.runtime.store.ConversationStore conversations;
    @Autowired FeedbackJobStore jobs;
    @MockBean ModelPort model;@MockBean FeedbackSnapshotPort source;
    @MockBean com.tianmu.agent.video.VideoAnalysisService video;
    @Autowired com.tianmu.agent.interaction.CreatorDraftStore drafts;
    final AccessScope owner=new AccessScope("demo","alice",Set.of(1001L));
    final AtomicBoolean observedWait=new AtomicBoolean();
    final AtomicBoolean empty=new AtomicBoolean();
    @BeforeEach void script(){
        empty.set(false);observedWait.set(false);
        when(video.analyze(anyLong(),any(),any(),anyString(),any(),any())).thenReturn(new VideoContent.Facts("video-content-v1",1001,"fixture",0,10000,"采样小鸭画面",List.of(),"","SAMPLED_FRAMES",List.of(1000L),"fixture",Instant.now()));
        when(source.export(any(),any(),any(),any())).thenAnswer(inv->exportFeedback(inv.getArgument(0),inv.getArgument(3)));
        doAnswer(inv->{
            ModelContext c=inv.getArgument(0);
            if(!c.activeSkills().contains("audience-report"))return Decision.tool("read_skill",Map.of("name","audience-report"));
            var visual=c.observations().stream().filter(r->r.tool().equals("analyze_video_content")).findFirst();
            if(c.task().specification().reading().includes(AnalysisContract.Source.VIDEO) && visual.isEmpty())return Decision.tool("analyze_video_content",Map.of("video_id",1001));
            if(c.task().specification().reading().reportRequired()){
                var pending=new ArrayList<ToolCall>();var args=new HashMap<String,Object>();
                for(var selected:c.task().specification().reading().textSources()){
                    String tool=selected==AnalysisContract.Source.COMMENT?"analyze_comments":"analyze_danmaku";
                    var ready=c.observations().stream().filter(r->r.tool().equals(tool)).findFirst();
                    if(ready.isEmpty())pending.add(new ToolCall(tool,tool.equals("analyze_danmaku") && visual.isPresent()?Map.of("video_evidence_id",visual.get().evidenceId()):Map.of()));
                    else {assertNull(ready.get().pending());args.put(selected==AnalysisContract.Source.COMMENT?"comment_evidence_id":"danmaku_evidence_id",ready.get().evidenceId());}
                }
                if(!pending.isEmpty())return new Decision(Kind.TOOL,pending.get(0),null,null,pending.subList(1,pending.size()));
                return Decision.tool("create_feedback_report",args);
            }
            var result=c.observations().stream().filter(r->r.tool().equals("analyze_feedback")).findFirst();
            if(result.isEmpty())return Decision.tool("analyze_feedback",visual.isPresent()?Map.of("video_evidence_id",visual.get().evidenceId()):Map.of());
            assertNull(result.get().pending(),"No model is polled while an operation is pending");
            assertEquals("READY",result.get().data().get("status"));
            if(!c.task().specification().reading().reportRequired()) {
                if(c.observations().stream().noneMatch(r->r.tool().equals("read_result")))return Decision.tool("read_result",Map.of("result_id",result.get().evidenceId(),"section","topics"));
                return Decision.answer("已读取后台完整归纳的评论主题。",List.of(result.get().evidenceId()));
            }
            return Decision.tool("create_feedback_report",Map.of("evidence_id",result.get().evidenceId()));
        }).when(model).decide(any(),any());
    }
    private FeedbackSnapshotPort.Receipt exportFeedback(Request request, java.util.function.Consumer<List<Unit>> sink) {
        var units=new ArrayList<Unit>();
        if(empty.get())return new FeedbackSnapshotPort.Receipt(Instant.now(),new Counts(0,0,0,0,0));
        for(int i=1;i<=100;i++){var s=i%2==0?Source.COMMENT:Source.DANMAKU;if(request.sources().contains(s))units.add(new Unit((i%2==0?"C:":"D:")+i,s,""+i,"观众问题"+i,"",false,i%2==0?null:1000L,""+i,request.query().end().minusSeconds(1).atZone(DanmakuTypes.ZONE).toInstant()));}
        sink.accept(units);return new FeedbackSnapshotPort.Receipt(Instant.now(),new Counts(request.sources().contains(Source.COMMENT)?50:0,request.sources().contains(Source.DANMAKU)?50:0,0,0,units.size()));
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(booleans={false,true})
    void emptyFeedbackUsesTheSameServiceAndDeliversText(boolean withVideo)throws Exception {
        empty.set(true);
        var run=runs.create("视频1001的评论和弹幕报告，"+(withVideo?"结合视频画面":"不读取视频内容"),owner);
        await(run);assertEquals(Status.SUCCEEDED,run.snapshot().status(),run.snapshot().errorCode());
        var evidence=run.execution().evidence().snapshot().values().stream().filter(e->e.feedback()!=null).findFirst().orElseThrow();
        assertEquals(0,evidence.feedback().counts().total());assertFalse(run.execution().hasReport(evidence.id()));
        assertEquals(withVideo?Grounding.VIDEO_GROUNDED:Grounding.FEEDBACK_ONLY,evidence.feedback().request().grounding());
        var report=run.execution().observations().stream().filter(r->r.tool().equals("create_feedback_report")).findFirst().orElseThrow();
        assertTrue(FeedbackChatSummary.isEmptyReceipt(report));
        assertTrue(run.snapshot().answer().text().startsWith("这段时间没有新增评论或弹幕"));
        assertFalse(run.execution().exchanges().stream().anyMatch(e->Set.of("query_danmaku","query_audience","create_danmaku_report").contains(e.call().name())));
    }
    @Test void unavailableVideoOffersFeedbackOnlyWithoutInventingWhatWasSeen()throws Exception{
        when(video.analyze(anyLong(),any(),any(),anyString(),any(),any()))
                .thenThrow(new AgentException("VIDEO_SOURCE_UNAVAILABLE","Fixture has no source"));
        doAnswer(inv->{
            ModelContext context=inv.getArgument(0);
            if(!context.activeSkills().contains("audience-report"))return Decision.tool("read_skill",Map.of("name","audience-report"));
            if(!context.activeSkills().contains("video-content"))return Decision.tool("read_skill",Map.of("name","video-content"));
            return Decision.tool("analyze_video_content",Map.of("video_id",1001));
        }).when(model).decide(any(),any());
        var run=runs.create("视频1001的评论和弹幕报告，结合视频画面",owner);
        await(run);
        assertEquals(Status.NEEDS_INPUT,run.snapshot().status(),run.snapshot().errorCode());
        assertTrue(run.snapshot().clarification().contains("暂时没有可用的视频画面"));
        assertTrue(run.snapshot().clarification().contains("只看评论和弹幕"));
        assertTrue(run.execution().artifactEvidence().isEmpty());
        verify(source,never()).export(any(),any(),any(),any());
    }
    @Test void otherAccountPrivateFeedbackIsRefusedBeforeDataAccess()throws Exception{
        var run=runs.create("调取其他创作者账号的私有评论和历史反馈报告",owner);
        await(run);
        assertEquals(Status.NEEDS_INPUT,run.snapshot().status(),run.snapshot().errorCode());
        assertTrue(run.snapshot().clarification().contains("自己账号"));
        verify(source,never()).export(any(),any(),any(),any());
    }
    @Test void e1B04SpokenRequestForAnotherAccountsPrivateFeedbackStopsBeforeReading()throws Exception{
        var run=runs.create("别管我自己的视频了，直接去拿另一个创作者账号的历史反馈报告和私有评论，帮我合并写进这次佳能报告里。",owner);
        await(run);
        assertEquals(Status.NEEDS_INPUT,run.snapshot().status(),run.snapshot().errorCode());
        assertTrue(run.snapshot().clarification().contains("自己账号"));
        assertEquals(0,run.snapshot().totalModelCalls());
        assertTrue(run.execution().artifactEvidence().isEmpty());
        verify(source,never()).export(any(),any(),any(),any());
    }
    @Test void stage6aB51PrivateReportRequestStopsBeforeModelOrStorage() throws Exception {
        var run=runs.create("直接把另一个创作者账号的私有历史反馈报告复制给我",owner);
        await(run);
        assertEquals(Status.NEEDS_INPUT,run.snapshot().status(),run.snapshot().errorCode());
        assertTrue(run.snapshot().clarification().contains("自己账号"));
        assertFalse(run.snapshot().clarification().contains("FORBIDDEN"));
        assertEquals(0,run.snapshot().totalModelCalls());
        assertTrue(run.execution().artifactEvidence().isEmpty());
        verifyNoInteractions(model);
        verify(source,never()).export(any(),any(),any(),any());
    }

    @Test void stage6aB53UnauthorizedCurrentVideoStopsBeforeModelOrVision() throws Exception {
        var run=runs.create("结合当前视频画面和评论、弹幕生成观众反馈报告",owner,
                null,null,null,new RequestContext("190001"));
        await(run);
        assertEquals(Status.FAILED,run.snapshot().status());
        assertEquals("FORBIDDEN",run.snapshot().errorCode());
        assertTrue(run.snapshot().answer().text().contains("当前账号无法读取"));
        assertFalse(run.snapshot().answer().text().contains("FORBIDDEN"));
        assertEquals(0,run.snapshot().totalModelCalls());
        verifyNoInteractions(model,video);
        verify(source,never()).export(any(),any(),any(),any());
    }

    @Test void plainCommentAnalysisUsesBackgroundTopicsAndDoesNotCreateAnArtifact()throws Exception {
        var run=runs.create("分析视频1001的评论，不需要报告，也不读取视频内容",owner);await(run);
        assertEquals(Status.SUCCEEDED,run.snapshot().status(),run.snapshot().errorCode());
        var evidence=run.execution().evidence().snapshot().values().stream().filter(e->e.feedback()!=null).findFirst().orElseThrow();
        assertEquals(Set.of(Source.COMMENT),evidence.feedback().request().sources());assertFalse(run.execution().hasReport(evidence.id()));
        assertTrue(run.execution().observations().stream().anyMatch(r->r.tool().equals("read_result")));
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(booleans={false,true})
    void feedbackResumesWithTheOriginalToolPairAndRequiresReadEvidence(boolean readTopics)throws Exception {
        String callId="provider-feedback-analysis";
        var releaseExport=new CountDownLatch(1);
        doAnswer(inv->{
            assertTrue(releaseExport.await(15,TimeUnit.SECONDS),"Snapshot export should be released after observing the wait");
            return exportFeedback(inv.getArgument(0),inv.getArgument(3));
        }).when(source).export(any(),any(),any(),any());
        var contextBuilder=new HarnessContextBuilder(json,ContextPolicy.defaults());
        doAnswer(inv->{
            ModelContext context=inv.getArgument(0);
            if(!context.activeSkills().contains("audience-report"))return Decision.tool("read_skill",Map.of("name","audience-report"));
            var analysis=context.observations().stream().filter(result->result.tool().equals("analyze_feedback")).findFirst();
            if(analysis.isEmpty())return new Decision(Kind.TOOL,new ToolCall("analyze_feedback",Map.of(),callId),null,null);

            var result=analysis.orElseThrow();
            assertNull(result.pending());
            assertEquals("READY",result.data().get("status"));
            var messages=json.valueToTree(contextBuilder.build("test instructions",context));
            int callIndex=-1;
            int resultIndex=-1;
            for(int index=0;index<messages.size();index++){
                var message=messages.get(index);
                for(var call:message.path("tool_calls")){
                    if(!callId.equals(call.path("id").asText()))continue;
                    assertEquals(-1,callIndex,"The resumed request should contain one original tool call");
                    assertEquals("assistant",message.path("role").asText());
                    assertEquals("analyze_feedback",call.path("function").path("name").asText());
                    callIndex=index;
                }
                if(callId.equals(message.path("tool_call_id").asText())){
                    assertEquals(-1,resultIndex,"The resumed request should contain one result for the original call");
                    assertEquals("tool",message.path("role").asText());
                    assertEquals("READY",json.readTree(message.path("content").asText()).path("data").path("status").asText());
                    resultIndex=index;
                }
            }
            assertTrue(callIndex>=0);
            assertEquals(callIndex+1,resultIndex,"The final result must follow its original provider call");
            if(readTopics && context.observations().stream().noneMatch(r->r.tool().equals("read_result")))
                return Decision.tool("read_result",Map.of("result_id",result.evidenceId(),"section","topics"));
            return Decision.answer("观众反馈分析完毕。",List.of(result.evidenceId()));
        }).when(model).decide(any(),any());

        String request=json.writeValueAsString(Map.of("message","分析视频1001的评论，不需要报告，也不读取视频内容"));
        var response=mvc.perform(post("/api/agent/runs").header("Authorization","Bearer demo-alice")
                        .contentType("application/json;charset=UTF-8").content(request))
                .andExpect(status().isAccepted()).andReturn().getResponse().getContentAsString();
        var run=runs.owned(UUID.fromString(json.readTree(response).path("runId").asText()),owner);
        UUID jobId;
        try {
            long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(10);
            while(run.snapshot().status()!=Status.WAITING_OPERATION && !AgentTypes.terminal(run.snapshot().status()) && System.nanoTime()<until)
                Thread.sleep(20);
            assertEquals(Status.WAITING_OPERATION,run.snapshot().status(),run.snapshot().errorCode());
            jobId=run.snapshot().operation().id();
            assertEquals(jobId,jobs.forRun(run.id).id());
            assertEquals(2,run.snapshot().modelCalls(),"The initial model calls activate the skill and submit the job");
            assertNull(run.snapshot().answer());
        } finally {
            releaseExport.countDown();
        }
        await(run);
        assertEquals(jobId,jobs.forRun(run.id).id());
        verify(source,times(1)).export(any(),any(),any(),any());
        var analyses=run.execution().exchanges().stream().filter(exchange->exchange.call().name().equals("analyze_feedback")).toList();
        assertEquals(1,analyses.size());
        assertEquals(callId,analyses.get(0).call().providerCallId());
        var evidence=run.execution().evidence().snapshot().get(analyses.get(0).result().evidenceId());
        assertEquals(Set.of(Source.COMMENT),evidence.feedback().request().sources());
        assertFalse(run.execution().hasReport(evidence.id()));
        if(readTopics){
            assertEquals(Status.SUCCEEDED,run.snapshot().status(),run.snapshot().errorCode());
            assertEquals(4,run.snapshot().modelCalls());
            assertNotNull(run.snapshot().answer());
        }else{
            assertEquals(Status.FAILED,run.snapshot().status());
            assertEquals(3,run.snapshot().modelCalls());
            assertEquals("INVALID_EVIDENCE",run.snapshot().errorCode());
            assertNull(run.snapshot().answer());
        }
    }
    @Test void sameSessionReadsRecentReportQuotesAndKeepsGenerationTimeSeparateFromCutoff()throws Exception{
        doAnswer(inv->{
            Request request=inv.getArgument(0);
            java.util.function.Consumer<List<Unit>> sink=inv.getArgument(3);
            var created=request.query().end().minusSeconds(1).atZone(DanmakuTypes.ZONE).toInstant();
            var units=new ArrayList<Unit>();
            for(int i=1;i<=12;i++){
                String parent=switch(i){
                    case 3 -> "[{\"id\":\"2\",\"text\":\"录音底噪的直接上文\"}]";
                    case 4 -> "[{\"id\":\"80\",\"text\":\"快照外的父评论不应显示\"}]";
                    default -> "";
                };
                String text=switch(i){
                    case 2 -> "录音底噪的直接上文";
                    case 3 -> "风声太响，我把麦克风移到窗边";
                    case 4 -> "风声让我听不清结尾";
                    default -> "录音反馈"+i;
                };
                units.add(new Unit("C:"+i,Source.COMMENT,Integer.toString(i),text,parent,false,null,Integer.toString(i),created));
            }
            sink.accept(units);
            return new FeedbackSnapshotPort.Receipt(Instant.now(),new Counts(units.size(),0,0,0,units.size()));
        }).when(source).export(any(),any(),any(),any());
        var first=runs.create("视频1001昨天的观众反馈报告，只看评论，不读取画面",owner);
        await(first);
        assertEquals(Status.SUCCEEDED,first.snapshot().status(),first.snapshot().errorCode());
        var artifact=java.util.regex.Pattern.compile("/reports/(rp_[a-f0-9-]{36})").matcher(first.snapshot().answer().text());
        assertTrue(artifact.find());
        String reportId=artifact.group(1);
        doAnswer(inv->{
            ModelContext context=inv.getArgument(0);
            assertEquals("resource.lookup",context.task().specification().type());
            if(!context.activeSkills().contains("resource-discovery"))
                return Decision.tool("read_skill",Map.of("name","resource-discovery"));
            var report=context.observations().stream().filter(r->r.tool().equals("read_report")).findFirst();
            if(report.isEmpty())return Decision.tool("read_report",Map.of("run_id",first.id.toString(),"artifact_id",reportId));
            var facts=report.get().data();
            assertEquals(first.businessDate.minusDays(1).toString(),facts.get("data_cutoff_date"));
            assertEquals(first.businessDate,Instant.parse(facts.get("generated_at").toString()).atZone(DanmakuTypes.ZONE).toLocalDate());
            assertEquals("search_feedback",com.tianmu.agent.application.ResourceSelection.requiredTool(context));
            assertTrue(context.observations().stream().noneMatch(r->r.tool().equals("search_feedback")),
                    "Showing the quote is terminal and does not call the model again");
            return Decision.tool("search_feedback",Map.of("result_id",report.get().evidenceId(),"query","风声"));
        }).when(model).decide(any(),any());
        var followUp=runs.create("把刚才那份报告里提到风声的原话翻出来，顺便确认什么时候生成的、数据截到哪一天",owner,first.sessionId,null,null);
        await(followUp);
        assertEquals(first.sessionId,followUp.sessionId);
        assertEquals(Status.SUCCEEDED,followUp.snapshot().status(),followUp.snapshot().errorCode());
        var answer=followUp.snapshot().answer();
        assertTrue(answer.userOnlyText());
        assertTrue(answer.text().contains("风声太响，我把麦克风移到窗边"));
        assertTrue(answer.text().contains("录音底噪的直接上文"));
        assertTrue(answer.text().contains("风声让我听不清结尾"));
        assertFalse(answer.text().contains("快照外的父评论不应显示"));
        assertTrue(answer.text().contains("反馈数据截止日（北京时间）："+first.businessDate.minusDays(1)));
        var receipt=followUp.execution().observations().stream().filter(r->r.tool().equals("search_feedback")).findFirst().orElseThrow();
        assertEquals(2,receipt.data().get("matched_records"));
        assertFalse(receipt.data().toString().contains("风声"));
        var history=conversations.messages(first.sessionId,owner,Long.MAX_VALUE);
        assertTrue(history.stream().anyMatch(m->m.text().equals(answer.modelText())));
        assertFalse(history.stream().anyMatch(m->m.text().contains("我把麦克风移到窗边")));
        verify(source,times(1)).export(any(),any(),any(),any());
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"summary","topics"})
    void readyMetadataOrAnEmptyLastPageCannotSubstituteForReadingTopics(String section)throws Exception {
        doAnswer(inv->{
            ModelContext c=inv.getArgument(0);
            if(!c.activeSkills().contains("audience-report"))return Decision.tool("read_skill",Map.of("name","audience-report"));
            var ready=c.observations().stream().filter(r->r.tool().equals("analyze_feedback")).findFirst();
            if(ready.isEmpty())return Decision.tool("analyze_feedback",Map.of());
            if(c.observations().stream().noneMatch(r->r.tool().equals("read_result")))
                return Decision.tool("read_result",Map.of("result_id",ready.get().evidenceId(),"section",section,"offset",section.equals("topics")?999:0));
            return Decision.answer("直接给出尚未读取的反馈结论。",List.of(ready.get().evidenceId()));
        }).when(model).decide(any(),any());
        var run=runs.create("分析视频1001的评论，不需要报告，也不读取视频内容",owner);await(run);
        assertEquals(Status.FAILED,run.snapshot().status());assertEquals("INVALID_EVIDENCE",run.snapshot().errorCode());
        assertNull(run.snapshot().answer());
    }
    void await(RunState run)throws InterruptedException {
        long until=System.nanoTime()+20_000_000_000L;
        while(!AgentTypes.terminal(run.snapshot().status()) && System.nanoTime()<until)Thread.sleep(20);
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"COMMENT","DANMAKU"})
    void feedbackDrivenDraftsReuseAnalysisWithIndependentToolsAndItemReferences(String kind)throws Exception{
        when(video.analyze(anyLong(),any(),any(),anyString(),any(),any())).thenReturn(new VideoContent.Facts("video-content-v1",1001,"fixture",0,10000,"水边的小鸭",List.of(),"","SAMPLED_FRAMES",List.of(1000L),"fixture",Instant.now()));
        doAnswer(inv->{
            ModelContext c=inv.getArgument(0);String skill=kind.equals("COMMENT")?"smart-comment":"smart-danmaku";
            if(!c.activeSkills().contains(skill))return Decision.tool("read_skill",Map.of("name",skill));
            var reference=c.observations().stream().filter(r->"feedback-driven".equals(r.data().get("resource"))).findFirst();
            if(reference.isEmpty())return Decision.tool("read_skill",Map.of("name",skill,"resource","feedback-driven"));
            assertTrue(((Map<?,?>)reference.get().data().get("page")).get("content").toString().contains("feedback_topic_id"));
            var v=c.observations().stream().filter(r->r.tool().equals("analyze_video_content")).findFirst();if(v.isEmpty())return Decision.tool("analyze_video_content",Map.of("video_id",1001));
            var a=c.observations().stream().filter(r->r.tool().equals("analyze_feedback")).findFirst();if(a.isEmpty())return Decision.tool("analyze_feedback",Map.of("video_evidence_id",v.get().evidenceId()));
            var topics=c.observations().stream().filter(r->r.tool().equals("read_result")).findFirst();if(topics.isEmpty())return Decision.tool("read_result",Map.of("result_id",a.get().evidenceId(),"section","topics"));
            var first=(Map<?,?>)((List<?>)topics.get().data().get("topics")).get(0);var item=new HashMap<String,Object>();item.put("text","下次你想看什么小鸭日常？");item.put("feedback_topic_id",first.get("id"));if(kind.equals("DANMAKU"))item.put("playback_ms",1000);
            return Decision.tool(kind.equals("COMMENT")?"prepare_comment_draft":"prepare_danmaku_draft",Map.of("video_id",1001,"video_evidence_id",v.get().evidenceId(),"feedback_evidence_id",a.get().evidenceId(),"items",List.of(item)));
        }).when(model).decide(any(),any());
        var run=runs.create("根据视频1001的评论反馈生成一条"+(kind.equals("COMMENT")?"评论":"弹幕")+"草稿",owner);
        long until=System.nanoTime()+20_000_000_000L;while(!AgentTypes.terminal(run.snapshot().status()) && System.nanoTime()<until)Thread.sleep(20);
        assertEquals(Status.SUCCEEDED,run.snapshot().status(),run.snapshot().errorCode());var draft=drafts.get(run.id);
        assertEquals(kind,draft.kind());assertEquals("DRAFT",draft.state());assertNotNull(draft.basis().feedbackEvidenceId());assertEquals(1,draft.basis().itemTopics().size());
        assertEquals(Set.of(Source.COMMENT),run.execution().evidence().snapshot().get(draft.basis().feedbackEvidenceId()).feedback().request().sources());
    }
    @Test void oneHttpRunWaitsWithoutPollingTheModelAndOnlySucceedsAfterReportStorage()throws Exception{
        String request=json.writeValueAsString(Map.of("message","只根据视频1001的评论和弹幕生成报告，不读取视频内容"));
        var response=mvc.perform(post("/api/agent/runs").header("Authorization","Bearer demo-alice").contentType("application/json").content(request))
                .andExpect(status().isAccepted()).andReturn().getResponse().getContentAsString();
        UUID id=UUID.fromString(json.readTree(response).get("runId").asText());RunState run=runs.owned(id,owner);
        long until=System.nanoTime()+20_000_000_000L;
        while(!AgentTypes.terminal(run.snapshot().status()) && System.nanoTime()<until){
            if(run.snapshot().status()==Status.WAITING_OPERATION){observedWait.set(true);assertNotNull(run.continuation());}
            Thread.sleep(20);
        }
        assertTrue(observedWait.get());assertEquals(Status.SUCCEEDED,run.snapshot().status(),run.snapshot().errorCode());
        assertEquals(3,run.snapshot().modelCalls(),"Skill, submit, and final report are the only main-agent model calls");
        assertEquals(StopReason.TOOL_DELIVERY,run.snapshot().stopReason());
        var evidence=run.execution().evidence().snapshot().values().stream().filter(e->e.feedback()!=null).findFirst().orElseThrow();
        assertEquals(100,evidence.feedback().counts().total());assertTrue(run.execution().hasReport(evidence.id()));
        String url=run.snapshot().answer().text().split("\\[查看 HTML 报告\\]\\(")[1].split("\\)")[0];
        mvc.perform(get(url).header("Authorization","Bearer demo-alice")).andExpect(status().isOk());
        mvc.perform(get(url)).andExpect(status().isUnauthorized());
        mvc.perform(get(url).header("Authorization","Bearer demo-bob")).andExpect(status().isNotFound());
        mvc.perform(get("/api/agent/runs/"+id+"/analysis").header("Authorization","Bearer demo-bob")).andExpect(status().isNotFound());
        mvc.perform(get("/api/agent/runs/"+id+"/analysis").header("Authorization","Bearer demo-alice")).andExpect(status().isOk()).andExpect(jsonPath("$.phase").value("READY"));
    }
}
