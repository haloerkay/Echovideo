package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import com.tianmu.agent.adapters.embedding.QwenFeedbackReranker;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import com.tianmu.agent.evaluation.admission.EvaluationFeeGate;
import com.tianmu.agent.evaluation.admission.EvaluationFeeLedger;
import com.tianmu.agent.model.deepseek.*;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.runtime.control.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.IntStream;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class FeedbackRerankWorkflowTest {
    private static final LocalDateTime WINDOW_START = LocalDate.now(DanmakuTypes.ZONE).minusDays(2).atStartOfDay();
    @TempDir Path directory;

    @Test void reportAdviceRequiresReferencesFromItsOwnConfirmedTopic() throws Exception {
        var json=new ObjectMapper().findAndRegisterModules();
        var citation=new java.util.concurrent.atomic.AtomicReference<List<String>>(List.of());
        var writingPrompt=new AtomicReference<String>();
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        server.createContext("/chat/completions",exchange->{
            try(exchange){
                writingPrompt.set(json.readTree(exchange.getRequestBody()).path("messages").get(0).path("content").asText());
                var content=json.writeValueAsString(Map.of("overallSummary",List.of("有观众询问字幕字号。"),"topics",List.of(
                        Map.of("topicId","T1","observation","观众提出了具体反馈。","recommendation","调整字幕。",
                                "recommendationEvidence",citation.get(),"tone","实操追问","replyDraft","可以在设置里调大字号。",
                                "replyDraftEvidence",Map.of("expressionId","C:1","quote","请问字幕字号怎么调？")))));
                byte[] body=json.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","stop","message",Map.of("content",content))),
                        "usage",Map.of("prompt_tokens",100,"completion_tokens",30)));
                exchange.sendResponseHeaders(200,body.length);exchange.getResponseBody().write(body);
            }
        });
        server.start();
        try{
            var properties=new DeepSeekProperties(URI.create("http://127.0.0.1:"+server.getAddress().getPort()),"fixture","fixture","fixture",Duration.ofSeconds(3),384,1536,"fixture",false);
            var models=new DeepSeekFeedbackModels(new DeepSeekClient(properties,json),properties,json,new PromptCatalog());
            var group=new FeedbackModels.Group("C:1",Source.COMMENT,"字幕看不清，请问字幕字号怎么调？","",false,null,1,List.of("C:1"),"B1");
            var topic=new Topic("topic","字幕","观众反馈字幕。","",List.of("C:1"),1,0,null);
            var input=new FeedbackModels.Input(WorkKind.MERGE,List.of(group),List.of(topic),null);
            var control=new CallControl(Instant.now().plusSeconds(20),new CancellationToken());
            assertEquals("",models.writeReport(input,control).get(0).recommendation());
            citation.set(List.of("C:other"));
            assertEquals("",models.writeReport(input,control).get(0).recommendation());
            citation.set(List.of("C:1"));
            var report=FeedbackReportWriting.validate("written",input,models.writeReportDraft(input,control));
            assertEquals("调整字幕。",report.topics().get(0).recommendation());
            assertEquals("实操追问",report.topics().get(0).tone());
            assertEquals("可以在设置里调大字号。",report.topics().get(0).replyDraft());
            assertEquals(List.of("有观众询问字幕字号。"),report.overallSummary());
            assertTrue(writingPrompt.get().contains("禁止替创作者脑补原片或留言未明说的制作原理、选材意图或主观原因"));
        }finally{server.stop(0);}
    }

    @Test void writingSendsOnlyTheTopicMatchedFramesAndAcceptsGroundedThermalComparison() throws Exception {
        var json = new ObjectMapper().findAndRegisterModules();
        var sent = new AtomicReference<com.fasterxml.jackson.databind.JsonNode>();
        var writePrompt = new AtomicReference<String>();
        String comparison = "07:36 字幕提示约13分钟过热自动关机";
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        server.createContext("/chat/completions",exchange->{
            try(exchange){
                var messages = json.readTree(exchange.getRequestBody()).path("messages");
                writePrompt.set(messages.get(0).path("content").asText());
                sent.set(json.readTree(messages.get(messages.size()-1).path("content").asText()));
                String content = json.writeValueAsString(Map.of("topics",List.of(
                        Map.of("topicId","T1","observation","观众希望高规格录像能录久一点。","videoComparison",comparison,"recommendation",""),
                        Map.of("topicId","T2","observation","观众想看画质实拍。","videoComparison","","recommendation",""))));
                byte[] response = json.writeValueAsBytes(Map.of("choices",List.of(
                        Map.of("finish_reason","stop","message",Map.of("content",content))),
                        "usage",Map.of("prompt_tokens",100,"completion_tokens",30)));
                exchange.sendResponseHeaders(200,response.length);
                exchange.getResponseBody().write(response);
            }
        });
        server.start();
        try {
            var properties = new DeepSeekProperties(URI.create("http://127.0.0.1:"+server.getAddress().getPort()),
                    "fixture","fixture","fixture",Duration.ofSeconds(3),384,1536,"fixture",false);
            var prompts = new PromptCatalog();
            var client = new DeepSeekClient(properties,json);
            var models = new DeepSeekFeedbackModels(client,properties,json,prompts);
            var changedPrompts = new PromptCatalog() {
                @Override public String text(String id) {
                    return super.text(id)+(id.equals("feedback.write-report")?" 追加规则。":"");
                }
            };
            assertNotEquals(models.rerankConfirmationHash(),
                    new DeepSeekFeedbackModels(client,properties,json,changedPrompts).rerankConfirmationHash());
            var thermal = new FeedbackModels.Group("C:1",Source.COMMENT,"希望高规格录像能录久一点。","",
                    false,null,1,List.of("C:1"),"B1");
            var picture = new FeedbackModels.Group("C:2",Source.COMMENT,"想看画质实拍。","",
                    false,null,1,List.of("C:2"),"B2");
            long at = 456000L;
            String subtitle = "翻转屏显示过热即将关机；底部字幕为“13分钟左右它就会因为过热自动关机”。";
            var video = new VideoContent.Facts("video-content-v1",730013L,"fixture",0,1_200_000L,"过热测试。",
                    List.of(new VideoContent.Moment(411644L,"擦拭笔记本电脑屏幕。"),
                            new VideoContent.Moment(at,subtitle),new VideoContent.Moment(460000L,"画".repeat(170)),
                            new VideoContent.Moment(470000L,"另一次取景。"),
                            new VideoContent.Moment(1055686L,"展示佳能全新 LP-E6P 电池。")),"","SAMPLED_FRAMES",
                    List.of(411644L,at,460000L,470000L,1055686L),"fixture",Instant.EPOCH);
            var topics = List.of(
                    new Topic("thermal","过热表现","观众希望录制更久。","",List.of("C:1"),1,0,
                            new Selection(List.of("C:1"),List.of(at,460000L),"COHERENT",true,"过热实测画面")),
                    new Topic("quality","画质实拍","观众希望增加画质实拍。","",List.of("C:2"),1,0,null));
            var input = new FeedbackModels.Input(WorkKind.MERGE,List.of(thermal,picture),topics,video);
            var control = new CallControl(Instant.now().plusSeconds(20),new CancellationToken());
            var written = FeedbackReportWriting.validate("written",input,models.writeReportDraft(input,control));
            assertEquals("观众希望高规格录像能录久一点。",written.topics().get(0).observation());
            assertEquals(comparison,written.topics().get(0).videoComparison());
            assertEquals("",written.topics().get(1).videoComparison());
            assertTrue(writePrompt.get().contains("overallSummary 用 2～3 条自然复盘短句"));
            assertTrue(writePrompt.get().contains("严禁以“有观众反映"));
            assertTrue(writePrompt.get().contains("videoComparison"));
            assertTrue(writePrompt.get().contains("直接照抄"));
            assertTrue(writePrompt.get().contains("宁缺毋滥"));
            assertTrue(writePrompt.get().contains("严禁对整条视频下"));
            assertTrue(writePrompt.get().contains("反话、玩梗"));
            var request = sent.get();
            assertEquals(FeedbackReportWriting.VIDEO_FACT_LIMIT, request.path("text_limits").path("videoComparison").asInt());
            assertEquals("SAMPLED_FRAMES", request.path("video_context").path("coverage").asText());
            assertFalse(request.path("video_context").path("hasTranscript").asBoolean());
            var matched = request.path("topics").get(0).path("matchedVideoMoments");
            assertEquals(2,matched.size());
            assertEquals(at,matched.get(0).path("atMs").asLong());
            assertEquals("07:36",matched.get(0).path("time").asText());
            assertEquals(subtitle,matched.get(0).path("observation").asText());
            assertEquals(460000L,matched.get(1).path("atMs").asLong());
            assertEquals("07:40",matched.get(1).path("time").asText());
            assertEquals("画".repeat(160),matched.get(1).path("observation").asText());
            assertFalse(request.path("topics").get(1).has("matchedVideoMoments"));
            var global = request.path("video_context").path("moments");
            assertEquals(5,global.size());
            assertEquals(411644L,global.get(0).path("atMs").asLong());
            assertEquals("06:51",global.get(0).path("time").asText());
            assertEquals(global.get(1),matched.get(0));
            assertEquals(global.get(2),matched.get(1));
            assertEquals(470000L,global.get(3).path("atMs").asLong());
            assertEquals(1055686L,global.get(4).path("atMs").asLong());
            assertEquals("17:35",global.get(4).path("time").asText());
        } finally {
            server.stop(0);
        }
    }

    @Test void confirmationSendsSampledObservationsAndAppliesTheSmallSampleLimit() throws Exception {
        var json=new ObjectMapper().findAndRegisterModules();
        var frames=new AtomicReference<Object>(List.of(1000L));
        var topicCount=new AtomicInteger(1);
        var sent=new AtomicReference<com.fasterxml.jackson.databind.JsonNode>();
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        server.createContext("/chat/completions",exchange->{
            try(exchange){
                var request=json.readTree(exchange.getRequestBody());
                var prompt=request.path("messages").get(0).path("content").asText();
                var messages=request.path("messages");
                sent.set(json.readTree(messages.get(messages.size()-1).path("content").asText()));
                var topics=IntStream.range(0,topicCount.get()).mapToObj(index->Map.of(
                        "title","画面操作"+index,"observation","观众问画面里怎样开字幕。","evidence",List.of(
                                Map.of("groupId","D"+(index+1),"expressionId","E"+(index+1))),
                        "quotes",List.of("E"+(index+1)),"frameMs",frames.get())).toList();
                var content=json.writeValueAsString(Map.of("topics",topics));
                var body=json.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","stop","message",Map.of("content",content))),
                        "usage",Map.of("prompt_tokens",100,"completion_tokens",30)));
                exchange.sendResponseHeaders(prompt.contains("max_topics")?200:400,body.length);
                exchange.getResponseBody().write(body);
            }
        });
        server.start();
        try{
            var properties=new DeepSeekProperties(URI.create("http://127.0.0.1:"+server.getAddress().getPort()),
                    "fixture","fixture","fixture",Duration.ofSeconds(3),384,1536,"fixture",false);
            var models=new DeepSeekFeedbackModels(new DeepSeekClient(properties,json),properties,json,new PromptCatalog());
            var groups=IntStream.rangeClosed(1,15).mapToObj(index->new FeedbackModels.Group("C:"+index,Source.COMMENT,
                    "请问画面里的字幕怎样打开"+index,"",false,null,index==14?20:1,
                    List.of("C:"+index),"D"+index)).toList();
            var video=new VideoContent.Facts("video-content-v1",1001,"fixture",0,3000,"画面展示字幕设置。",
                    List.of(new VideoContent.Moment(1000,"在设置页打开字幕。")),"","SAMPLED_FRAMES",
                    List.of(1000L,2000L),"fixture",Instant.now());
            var small=new FeedbackModels.Input(WorkKind.CLASSIFY,groups.subList(0,14),List.of(),video);
            var normal=new FeedbackModels.Input(WorkKind.CLASSIFY,groups,List.of(),video);
            var control=new CallControl(Instant.now().plusSeconds(20),new CancellationToken());
            var confirmed=models.confirmReranked(small,control);
            assertEquals(2,sent.get().path("max_topics").asInt());
            assertEquals(1000,sent.get().path("video_context").path("sampledAtMs").get(0).asLong());
            assertEquals("在设置页打开字幕。",sent.get().path("video_context").path("moments").get(0).path("observation").asText());
            assertEquals(List.of(1000L),FeedbackRerankConfirmation.validate("work",small,confirmed).topics().get(0).selection().frameMs());
            for(Object invalid:List.of(List.of(),List.of(1001L),List.of(2000L),List.of("1000"),List.of(1000L,2000L))){
                frames.set(invalid);
                assertEquals(List.of(),models.confirmReranked(small,control).get(0).selection().frameMs());
            }
            frames.set(List.of(1000L));
            var noVideo=new FeedbackModels.Input(WorkKind.CLASSIFY,groups.subList(0,14),List.of(),null);
            assertEquals(List.of(),models.confirmReranked(noVideo,control).get(0).selection().frameMs());
            assertFalse(sent.get().has("video_context"));
            topicCount.set(3);
            assertThrows(AgentException.class,()->models.confirmReranked(small,control));
            var proposals=models.confirmReranked(normal,control);
            assertEquals(5,sent.get().path("max_topics").asInt());
            assertEquals(3,FeedbackRerankConfirmation.validate("work",normal,proposals).topics().size());
            assertThrows(AgentException.class,()->FeedbackRerankConfirmation.validate("work",small,proposals));
            var exactlyFifteen=new FeedbackModels.Input(WorkKind.CLASSIFY,groups.stream()
                    .map(g->new FeedbackModels.Group(g.id(),g.source(),g.text(),"",false,null,1,g.originalIds(),g.candidateCluster()))
                    .toList(),List.of(),video);
            assertEquals(5,FeedbackRerankConfirmation.maxTopics(exactlyFifteen.groups()));
        }finally{server.stop(0);}
    }

    @Test void preparesFiveBucketsThenConfirmsAndWritesBeforeDelivery() throws Exception {
        verifyWorkflow(false);
    }
    @Test void directReadingConfirmsAndWritesWithoutEmbeddingOrRerank() throws Exception {
        verifyWorkflow(true);
    }
    @Test void highLikeEvidenceSurvivesTheRankerAndLongUnclassifiedCommentsStayIndependent(){
        var json=new ObjectMapper().findAndRegisterModules();
        var jobStore=new MemoryFeedbackJobStore();var prepStore=new MemoryFeedbackPreparationStore();
        var objects=new FeedbackObjects(new FileObjectStore(directory),json);
        var owner=new AccessScope("tenant","creator",Set.of(1001L));
        var sent=WINDOW_START.plusHours(9).atZone(DanmakuTypes.ZONE).toInstant();
        var rows=new ArrayList<Unit>();
        for(int id=1;id<=8;id++)rows.add(new Unit("C:"+id,Source.COMMENT,""+id,"可见的拍摄反馈编号"+id,
                "",false,null,"viewer"+id,sent,id==3?200L:id==4?100L:1L));
        for(int id=20;id<=26;id++)rows.add(new Unit("C:"+id,Source.COMMENT,""+id,
                "建议编号"+id+"请在操作讲解结束时把相机画质菜单的具体参数和不同帧率的区别再对照演示一次。",
                "[{\"id\":\"1\",\"text\":\"可见的拍摄反馈编号1\",\"author\":false}]",false,null,"viewer"+id,sent,(long)id));
        rows.add(new Unit("C:30",Source.COMMENT,"30","哈哈哈哈","",false,null,"viewer30",sent,999L));
        FeedbackSnapshotPort source=new FeedbackSnapshotPort(){
            public void authorize(AccessScope scope,long video){assertEquals(owner,scope);assertEquals(1001L,video);}
            public Receipt export(Request request,AccessScope scope,CallControl control,java.util.function.Consumer<List<Unit>> sink){
                sink.accept(rows);return new Receipt(Instant.now(),new Counts(rows.size(),0,0,0,rows.size()));
            }
        };
        var model=mock(FeedbackModels.class);
        when(model.modelName()).thenReturn("fixture");when(model.policyHash()).thenReturn("fixture");
        var service=new FeedbackAnalysisService(jobStore,objects,source,model,FeedbackPolicy.defaults());
        FeedbackEmbedding embedding=new FeedbackEmbedding(){
            public String version(){return "fixture";}
            public int dimension(){return 3;}
            public List<List<Float>> embed(List<String> text,CallControl c){return text.stream().map(t->List.of(1f,0f,0f)).toList();}
        };
        var policy=new FeedbackCompressionProperties(true,3,15000,.90,32,.75,2,3,60,.96,300,600,32768,67108864,512);
        var compression=new FeedbackCompression(embedding,new MemoryFeedbackVectorIndex(3),policy,json);
        var prep=new FeedbackPreparationService(service,prepStore,objects,FeedbackPolicy.defaults(),new FeedbackClusters(null,null),FeedbackRuntimeProperties.defaults(),compression);
        var calls=new AtomicInteger();
        prep.configureRerank(true,(query,documents,control)->{
            calls.incrementAndGet();
            assertTrue(query.endsWith("编号1"));
            assertEquals(List.of("可见的拍摄反馈编号3","可见的拍摄反馈编号4"),documents.subList(0,2));
            return new FeedbackReranker.Result(java.util.stream.IntStream.range(0,documents.size()).mapToObj(i->(double)i).toList(),100L);
        },FeedbackReusePolicy.defaults());
        var run=UUID.randomUUID();
        var request=new Request(new DanmakuTypes.Query(1001,WINDOW_START,WINDOW_START.plusDays(1)),Set.of(Source.COMMENT),Grounding.FEEDBACK_ONLY,null,null,prep.reportRulesVersion(run));
        var control=new CallControl(Instant.now().plusSeconds(30),new CancellationToken());
        var job=prep.requestMaterials(run,owner,request,control.deadline());
        for(int i=0;i<8 && !prep.materialsReady(job.id());i++)for(var step:prep.pending(job.id()))prep.advance(job.id(),step,control.cancellation());
        var material=prep.materials(job.id(),owner,control);
        assertEquals(1,calls.get());
        assertEquals(List.of("C:1","C:3","C:4"),material.clusters().get(0).representatives().stream().limit(3).map(FeedbackCompression.Representative::id).toList());
        var groups=material.inputs().get(0).groups();
        var independent=groups.stream().filter(g->g.candidateCluster().equals(FeedbackCompression.INDEPENDENT_GROUP)).toList();
        assertEquals(List.of("C:26","C:25","C:24","C:23","C:22"),independent.stream().map(FeedbackModels.Group::id).toList());
        assertTrue(independent.stream().allMatch(g->g.originalIds().equals(List.of(g.id()))));
        assertEquals(5,FeedbackRerankConfirmation.confirmationEvidence(groups).stream()
                .filter(row->"DU".equals(row.get("groupId"))).count());
        var root=groups.stream().filter(g->g.id().equals("C:1")).findFirst().orElseThrow();
        assertEquals(List.of("C:21","C:20"),root.replies().stream().map(FeedbackModels.Reply::id).toList());
        assertEquals(1L,material.screeningLedger().get("noise_records"));
        assertEquals(12L,material.screeningLedger().get("model_input_records"));
        assertEquals(objects.bytes(FeedbackRerankConfirmation.confirmationEvidence(groups)),material.screeningLedger().get("model_input_evidence_bytes"));
        var selection=new Selection(List.of("C:26"),List.of(),"COHERENT",true,"高赞纠错");
        var proposal=new FeedbackModels.Proposal("T1","补充参数讲解","观众希望再演示菜单里的画质设置。","",List.of("C:26"),selection);
        assertEquals(1,FeedbackRerankConfirmation.validate("confirm",material.inputs().get(0),List.of(proposal)).topics().size());
    }
    @Test void providerFailureCannotDeliverASuccessfulEmptyReport() throws Exception {
        verifyWorkflow(false,true);
    }
    private void verifyWorkflow(boolean direct) throws Exception { verifyWorkflow(direct,false); }
    @Test void writingFailureKeepsConfirmedTopicsButCannotDeliverReport() throws Exception {
        verifyWorkflow(false,false,true);
    }
    private void verifyWorkflow(boolean direct,boolean failProvider) throws Exception {verifyWorkflow(direct,failProvider,false);}
    @Test void stage6aB63NoiseIsParsedWrittenAndRankedBelowLowLikeProductIssues() throws Exception {
        verifyWorkflow(true,false,false,true);
    }
    private void verifyWorkflow(boolean direct,boolean failProvider,boolean failWriter) throws Exception {
        verifyWorkflow(direct,failProvider,failWriter,false);
    }
    private void verifyWorkflow(boolean direct,boolean failProvider,boolean failWriter,boolean noise) throws Exception {
        var json=new ObjectMapper().findAndRegisterModules();
        var qwenCalls=new AtomicInteger();
        var deepseekCalls=new AtomicInteger();
        var sentEvidence=new AtomicInteger();
        var confirmationEvidence=new java.util.concurrent.atomic.AtomicReference<com.fasterxml.jackson.databind.JsonNode>();
        var writingEvidence=new java.util.concurrent.atomic.AtomicReference<com.fasterxml.jackson.databind.JsonNode>();
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        server.createContext("/reranks",exchange->{
            try(exchange){
                int call=qwenCalls.incrementAndGet();
                var input=json.readTree(exchange.getRequestBody());
                if(call==2){exchange.sendResponseHeaders(429,-1);return;}
                var results=new ArrayList<Map<String,Object>>();
                for(int index=input.path("documents").size()-1;index>=0;index--)results.add(Map.of("index",index,"relevance_score",index));
                byte[] body=json.writeValueAsBytes(Map.of("model","qwen3-rerank","results",results,"usage",Map.of("total_tokens",100)));
                exchange.sendResponseHeaders(200,body.length);exchange.getResponseBody().write(body);
            }
        });
        server.createContext("/chat/completions",exchange->{
            try(exchange){
                int attempt=deepseekCalls.incrementAndGet();
                if(failProvider){exchange.getResponseHeaders().add("Retry-After","0");exchange.sendResponseHeaders(503,-1);return;}
                var input=json.readTree(exchange.getRequestBody());
                var payload=json.readTree(input.path("messages").get(1).path("content").asText());
                if(payload.has("topics")){
                    writingEvidence.set(payload.path("topics").get(0).path("evidence"));
                    if(failWriter){exchange.sendResponseHeaders(503,-1);return;}
                    var output=new ArrayList<Map<String,String>>();
                    for(var topic:payload.path("topics")) {
                        boolean isNoise="INTERACTION_NOISE".equals(topic.path("kind").asText());
                        output.add(Map.of("topicId",topic.path("topicId").asText(),
                                "observation",isNoise?"官方活动欢迎私信领奖。":"报告正文：观众描述了实际体验，原话说明了具体感受。",
                                "recommendation",isNoise?"建议继续发红包。":""));
                    }
                    var content=json.writeValueAsString(Map.of("topics",output));
                    byte[] body=json.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","stop","message",Map.of("content",content))),
                            "usage",Map.of("prompt_tokens",200,"completion_tokens",80)));
                    exchange.sendResponseHeaders(200,body.length);exchange.getResponseBody().write(body);return;
                }
                var evidence=payload.path("evidence");
                confirmationEvidence.set(evidence);
                sentEvidence.set(evidence.size());
                var edges=new ArrayList<Map<String,String>>();
                for(int i=0;i<5;i++)edges.add(Map.of("groupId",evidence.get(i).path("groupId").asText(),"expressionId",evidence.get(i).path("expressionId").asText()));
                Map<String,Object> topic=Map.of("title","反馈主题","observation","观众描述了实际体验。","recommendation","",
                        "evidence",edges,"quotes",edges.stream().limit(3).map(edge->edge.get("expressionId")).toList());
                var topics=new ArrayList<Map<String,Object>>();
                if (noise) {
                    for (var pair : Map.of("抽奖","官方活动","闪屏","折叠屏闪屏","充电","充电速度").entrySet().stream()
                            .sorted(Comparator.comparing(e -> e.getKey().equals("抽奖") ? 0 : 1)).toList()) {
                        var members=new ArrayList<Map<String,String>>();
                        for (var row : evidence) if (row.path("text").asText().contains(pair.getKey()))
                            members.add(Map.of("groupId",row.path("groupId").asText(),"expressionId",row.path("expressionId").asText()));
                        var card=new LinkedHashMap<String,Object>();
                        card.put("title",pair.getValue());
                        card.put("observation","这些留言谈到"+pair.getKey()+"。");
                        card.put("evidence",members);
                        if (pair.getKey().equals("抽奖")) card.put("kind","INTERACTION_NOISE");
                        if (pair.getKey().equals("充电")) card.put("kind","SUBSTANTIVE");
                        topics.add(card);
                    }
                } else topics.add(topic);
                var content=json.writeValueAsString(Map.of("topics",topics));
                byte[] body=json.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","stop","message",Map.of("content",content))),
                        "usage",Map.of("prompt_tokens",200,"completion_tokens",40)));
                exchange.sendResponseHeaders(200,body.length);exchange.getResponseBody().write(body);
            }
        });
        server.start();
        try{
            var base="http://127.0.0.1:"+server.getAddress().getPort();
            var properties=new DeepSeekProperties(URI.create(base),"fixture","fixture","fixture",Duration.ofSeconds(3),384,1536,"fixture",false);
            var models=new DeepSeekFeedbackModels(new DeepSeekClient(properties,json),properties,json,new PromptCatalog());
            var jobs=new MemoryFeedbackJobStore();
            var steps=new MemoryFeedbackPreparationStore();
            var objects=new FeedbackObjects(new FileObjectStore(directory),json);
            var owner=new AccessScope("tenant","creator",Set.of(1001L));
            var rows=new ArrayList<Unit>();
            for(int bucket=0;bucket<5;bucket++)for(int i=0;i<6;i++){
                int id=bucket*6+i+1;
                String text="方向"+bucket+"有具体体验"+i+"观众描述了具体内容和感受".repeat(3);
                if (noise) {
                    text=id<=24?"抽奖求中奖，做分母，等私信领奖，希望抽中手机的观众"+id
                            :id<=28?"折叠屏闪屏影响日常阅读，展开时复现的留言"+id:"充电速度太慢，外出时无法补电的留言"+id;
                }
                rows.add(new Unit("C:"+id,Source.COMMENT,""+id,text,"",false,null,"viewer"+id,
                        WINDOW_START.plusHours(9).atZone(DanmakuTypes.ZONE).toInstant(),noise && id>24?1L:10L));
            }
            FeedbackSnapshotPort source=new FeedbackSnapshotPort(){
                public void authorize(AccessScope scope,long video){
                    if(!scope.equals(owner) || video!=1001)throw new AgentException("FORBIDDEN","fixture");
                }
                public Receipt export(Request r,AccessScope scope,CallControl c,java.util.function.Consumer<List<Unit>> sink){
                    authorize(scope,r.query().videoId());sink.accept(rows);return new Receipt(Instant.now(),new Counts(30,0,0,0,30));
                }
            };
            var service=new FeedbackAnalysisService(jobs,objects,source,models,FeedbackPolicy.defaults());
            service.resultCache(new FeedbackResultCache(json,FeedbackReusePolicy.defaults(),null));
            var embedding=mock(FeedbackEmbedding.class);
            when(embedding.dimension()).thenReturn(5);when(embedding.version()).thenReturn("fixture");
            when(embedding.embed(anyList(),any())).thenAnswer(inv->inv.<List<String>>getArgument(0).stream()
                    .map(text->java.util.stream.IntStream.range(0,5).mapToObj(n->text.contains("方向"+n)?1f:0f).toList()).toList());
            var vectors=mock(FeedbackVectorIndex.class);
            when(vectors.dimension()).thenReturn(5);when(vectors.fetch(any(),anyList(),any())).thenReturn(Map.of());
            var policy=new FeedbackCompressionProperties(true,3,15000,.90,32,.75,2,3,60,.96,300,600,32768,67108864,512);
            var compression=new FeedbackCompression(embedding,vectors,policy,json);
            if(direct)compression.tieredPolicy(new FeedbackTieredProperties(true,32768));
            var prep=new FeedbackPreparationService(service,steps,objects,FeedbackPolicy.defaults(),new FeedbackClusters(null,null),
                    FeedbackRuntimeProperties.defaults(),compression);
            prep.configureRerank(true,new QwenFeedbackReranker(base+"/reranks","fixture",json),FeedbackReusePolicy.defaults());
            var run=UUID.randomUUID();
            var request=new Request(new DanmakuTypes.Query(1001,WINDOW_START,WINDOW_START.plusDays(1)),
                    Set.of(Source.COMMENT),Grounding.FEEDBACK_ONLY,null,null,prep.reportRulesVersion(run));
            var control=new CallControl(Instant.now().plusSeconds(90),new CancellationToken());
            var job=prep.requestMaterials(run,owner,request,control.deadline());
            for(int n=0;n<10 && !prep.materialsReady(job.id());n++)for(var step:prep.pending(job.id()))prep.advance(job.id(),step,control.cancellation());
            var material=prep.materials(job.id(),owner,control);
            assertEquals(FeedbackCompression.RERANK_VERSION,material.version());
            assertEquals(direct?0:5,qwenCalls.get());
            assertEquals(direct?30:25,material.representativeCount());
            assertTrue(material.modelBytes()>2700,"All selected evidence survives beyond the former tail-cut limit");
            assertEquals(0,deepseekCalls.get());
            prep.startCompressedReport(job.id(),owner,null,control);
            for(int n=0;n<8 && jobs.get(job.id()).phase()!=Phase.READY;n++)service.advance(job.id());
            if(failProvider){
                assertEquals(Phase.FAILED,jobs.get(job.id()).phase());
                assertEquals(2,deepseekCalls.get(),"A temporary provider failure gets exactly one additional confirmation");
                assertThrows(AgentException.class,()->prep.reportJson(job.id(),owner,control));
                return;
            }
            if(failWriter){
                assertEquals(Phase.FAILED,jobs.get(job.id()).phase());
                assertEquals(2,deepseekCalls.get());
                assertEquals(1,jobs.completedLevel(job.id(),0).size());
                assertTrue(jobs.completedLevel(job.id(),1).isEmpty());
                assertThrows(AgentException.class,()->prep.reportJson(job.id(),owner,control));return;
            }
            assertEquals(Phase.READY,jobs.get(job.id()).phase(),()->String.valueOf(jobs.get(job.id()).errorCode()));
            assertEquals(2,deepseekCalls.get());
            assertEquals(direct?30:25,sentEvidence.get());
            assertTrue(jobs.hasLevel(job.id(),1));
            var report=prep.reportJson(job.id(),owner,control);
            if (noise) {
                assertEquals(List.of("折叠屏闪屏","充电速度","观众互动刷屏"),report.topics().stream().map(FeedbackReportJson.TopicView::title).toList());
                var first=report.topics().get(0);
                var noisiest=report.topics().get(2);
                assertEquals(4,first.commentCount());
                assertEquals(2,report.topics().get(1).commentCount());
                assertEquals(24,noisiest.commentCount());
                assertEquals(TopicKind.INTERACTION_NOISE,noisiest.kind());
                assertTrue(noisiest.recommendation().isEmpty() && noisiest.replyDraft().isEmpty());
                assertEquals("部分留言集中在抽奖、求中奖或引流互动。",noisiest.observation());
                assertFalse(new String(report.html(),StandardCharsets.UTF_8).contains("官方活动"));
                assertFalse(FeedbackChatSummary.fromReport(report).contains("观众互动刷屏"));
                assertTrue(report.topics().subList(0,2).stream().noneMatch(FeedbackReportJson.TopicView::interactionNoise));
                assertEquals(TopicKind.INTERACTION_NOISE,json.readValue(json.writeValueAsBytes(noisiest),
                        FeedbackReportJson.TopicView.class).kind());
                return;
            }
            assertTrue(objects.get(jobs.completedLevel(job.id(),1).get(0).result(),ResultNode.class).topics().get(0).observation().startsWith("报告正文"));
            assertEquals(5L,report.method().get("confirmed_records"));
            assertEquals(25L,report.method().get("unclassified"));
            assertEquals(!direct,report.method().get("rerank_degraded"));
            assertEquals(5,report.topics().get(0).commentCount());
            assertEquals(3,report.topics().get(0).representatives().size());
            assertEquals(5,writingEvidence.get().size(),"All confirmed evidence reaches the writer even when only three quotes are displayed");
            for(var evidence:List.of(confirmationEvidence.get(),writingEvidence.get()))for(var row:evidence){
                assertTrue(row.has("playbackMs"));assertTrue(row.path("playbackMs").isNull());
                assertEquals(1,row.path("exactMessages").asInt());
                assertEquals(10,row.path("likes").asInt());assertTrue(row.path("likesAvailable").asBoolean());
            }
            assertTrue(new String(report.html(),StandardCharsets.UTF_8).contains("二、核心焦点拆解"));

            if(direct){
                assertEquals("DIRECT_LLM",report.method().get("route"));
                verify(embedding,never()).embed(anyList(),any());
                return;
            }

            for(int repetition=0;repetition<2;repetition++){
                var repeated=prep.requestMaterials(UUID.randomUUID(),owner,request,control.deadline());
                for(int n=0;n<10 && !prep.materialsReady(repeated.id());n++)for(var step:prep.pending(repeated.id()))prep.advance(repeated.id(),step,control.cancellation());
                prep.startCompressedReport(repeated.id(),owner,null,control);
                for(int n=0;n<8 && jobs.get(repeated.id()).phase()!=Phase.READY;n++)service.advance(repeated.id());
                assertEquals(Phase.READY,jobs.get(repeated.id()).phase());
                assertEquals(6,qwenCalls.get(),"Only the bucket that previously received 429 should require another request");
                assertEquals(4+repetition,deepseekCalls.get(),"Confirmation reuse still requires a separate report writing step");
            }

            var recovered=prep.requestMaterials(UUID.randomUUID(),owner,request,control.deadline());
            prep.configureRerank(false,null,FeedbackReusePolicy.defaults());
            assertEquals(FeedbackCompression.RERANK_VERSION,prep.reportRulesVersion(recovered.runId()));
            assertEquals(FeedbackCompression.FIVE_VERSION,prep.reportRulesVersion(UUID.randomUUID()));
            for(int n=0;n<10 && !prep.materialsReady(recovered.id());n++)for(var step:prep.pending(recovered.id()))prep.advance(recovered.id(),step,control.cancellation());
            prep.startCompressedReport(recovered.id(),owner,null,control);
            var first=jobs.claim(recovered.id(),Instant.now(),Duration.ofMillis(200));
            assertNotNull(first);
            jobs.reserve(recovered.id(),first.id(),first.fence(),8192);
            while(Instant.now().isBefore(first.leaseUntil()))Thread.sleep(2);
            assertFalse(jobs.transitionClaim(first,Phase.WAITING_AUTH,null));
            for(int n=0;n<8 && jobs.get(recovered.id()).phase()!=Phase.READY;n++)service.advance(recovered.id());
            assertEquals(Phase.FAILED,jobs.get(recovered.id()).phase());
            assertEquals("ANALYSIS_CONFIRMATION_UNAVAILABLE",jobs.get(recovered.id()).errorCode());
            assertEquals(5,deepseekCalls.get(),"A reclaimed confirmation must not send another request");
            assertThrows(AgentException.class,()->prep.reportJson(recovered.id(),owner,control));

            var beforeReservation=prep.requestMaterials(UUID.randomUUID(),owner,request,control.deadline());
            for(int n=0;n<10 && !prep.materialsReady(beforeReservation.id());n++)
                for(var step:prep.pending(beforeReservation.id()))prep.advance(beforeReservation.id(),step,control.cancellation());
            prep.startCompressedReport(beforeReservation.id(),owner,null,control);
            var unreserved=jobs.claim(beforeReservation.id(),Instant.now().minusSeconds(1),Duration.ofMillis(1));
            assertNotNull(unreserved);
            for(int n=0;n<8 && jobs.get(beforeReservation.id()).phase()!=Phase.READY;n++)service.advance(beforeReservation.id());
            assertEquals(Phase.READY,jobs.get(beforeReservation.id()).phase());
            assertEquals(7,deepseekCalls.get(),"Lease loss before reservation must allow confirmation and report writing");
        }finally{server.stop(0);}
    }

    @Test void anUnknownRerankAttemptCannotBeReservedByANewLease(){
        var store=new MemoryFeedbackPreparationStore();
        var id=UUID.randomUUID();
        var step=FeedbackPreparationStore.Step.MATERIALS;
        store.request(id,step);
        var old=store.claim(id,step,Instant.now(),Duration.ofSeconds(30));
        assertTrue(store.reserveRerank(old,"B1",null));
        store.release(old);
        var renewed=store.claim(id,step,Instant.now().plusSeconds(4),Duration.ofSeconds(30));
        assertNotNull(renewed);
        assertFalse(store.reserveRerank(renewed,"B1",null));
        assertNull(store.rerankSlot(id,"B1").result());
        assertThrows(AgentException.class,()->store.reserveRerank(old,"B2",null));
    }

    @Test void e1B09ConfirmationRetriesOnceOnWaitTimeout() throws Exception { runTimeoutRetryCase(1,0); }
    @Test void e1B09WritingRetriesOnceOnWaitTimeout() throws Exception { runTimeoutRetryCase(0,1); }
    @Test void e1B09TwoConfirmationTimeoutsStopAndCloseTheLedger() throws Exception { runTimeoutRetryCase(2,0); }
    @Test void e1B09TwoWritingTimeoutsStopAndCloseTheLedger() throws Exception { runTimeoutRetryCase(0,2); }

    private void runTimeoutRetryCase(int confirmFailures,int writeFailures) throws Exception {
        Path ledgerPath=directory.resolve("fee.json");
        try(var ledger=new EvaluationFeeLedger(ledgerPath,8,8,
                Map.of("chat:127.0.0.1:fixture",new EvaluationFeeLedger.Price(0,0)))){
            var admission=org.mockito.Mockito.spy(ledger);
            EvaluationFeeGate.install(admission);
            try { runTimeoutRetryCase(confirmFailures,writeFailures,ledger,admission); }
            finally { EvaluationFeeGate.clear(); }
        }
    }
    private void runTimeoutRetryCase(int confirmFailures,int writeFailures,EvaluationFeeLedger ledger,
            EvaluationFeeGate.Admission admission) throws Exception {
        boolean expectReady=confirmFailures<2 && writeFailures<2;
        var jobs = new MemoryFeedbackJobStore();
        var steps = new MemoryFeedbackPreparationStore();
        var objects = new FeedbackObjects(new FileObjectStore(directory.resolve("objects")), new ObjectMapper().findAndRegisterModules());
        var owner = new AccessScope("tenant", "creator", Set.of(1001L));
        var rows = new ArrayList<Unit>();
        for (int i = 1; i <= 10; i++) {
            rows.add(new Unit("C:" + i, Source.COMMENT, "" + i, "续航和画面表现都不错，希望能再测细致一点" + i, "", false, null,
                    "viewer" + i, WINDOW_START.plusHours(9).atZone(DanmakuTypes.ZONE).toInstant(), 10L));
        }
        FeedbackSnapshotPort source = new FeedbackSnapshotPort() {
            public void authorize(AccessScope scope, long video) {
                if (!scope.equals(owner) || video != 1001) throw new AgentException("FORBIDDEN", "fixture");
            }
            public Receipt export(Request r, AccessScope scope, CallControl c, java.util.function.Consumer<List<Unit>> sink) {
                authorize(scope, r.query().videoId());
                sink.accept(rows);
                return new Receipt(Instant.now(), new Counts(10, 0, 0, 0, 10));
            }
        };
        var confirmCalls = new AtomicInteger();
        var writeCalls = new AtomicInteger();
        FeedbackModels models = mock(FeedbackModels.class);
        when(models.modelName()).thenReturn("fixture");
        when(models.policyHash()).thenReturn("policy");
        when(models.rerankConfirmationHash()).thenReturn("hash");
        when(models.confirmReranked(any(), any())).thenAnswer(inv -> {
            int attempt=confirmCalls.incrementAndGet();
            var input = inv.<Input>getArgument(0);
            assertEquals(attempt==2,input.correction()!=null);
            localDispatch(inv.getArgument(1),attempt<=confirmFailures);
            var ids = input.groups().stream().limit(2).map(Group::id).toList();
            return List.of(new Proposal("T1", "续航与实拍表现", "观众关心续航与实拍表现。", "", ids,
                    new Selection(ids, List.of(), "COHERENT", true, "确认话题")));
        });
        when(models.writeReportDraft(any(), any())).thenAnswer(inv -> {
            int attempt = writeCalls.incrementAndGet();
            var input = inv.<Input>getArgument(0);
            assertEquals(attempt==2,input.correction()!=null);
            localDispatch(inv.getArgument(1),attempt<=writeFailures);
            var topicId = input.children().get(0).id();
            return new ReportDraft(List.of("观众聚焦续航与实拍表现。"),
                    List.of(new Proposal("T1", "续航与实拍表现", "观众希望看到更细致的续航与实拍测试。", "下期补充实拍对比",
                            List.of(topicId), null, "纠结", "针对「续航测验」：下期会补齐连续录像时长数据。",
                            new ReplyEvidence("C:1", rows.get(0).text()))));
        });

        var fastRetryGovernance = new FeedbackRuntimeProperties(90, 60, 30, 3, 0, 30, 600, 2, 4, 30, 500, 8192, 32, 3600, 5000, 100, 5, 5, 30, 5, 100);
        var service = new FeedbackAnalysisService(jobs, objects, source, models, FeedbackPolicy.defaults(), fastRetryGovernance);
        var embedding = mock(FeedbackEmbedding.class);
        when(embedding.dimension()).thenReturn(5);
        when(embedding.version()).thenReturn("fixture");
        when(embedding.embed(anyList(), any())).thenAnswer(inv -> inv.<List<String>>getArgument(0).stream()
                .map(t -> List.of(1f, 0f, 0f, 0f, 0f)).toList());
        var vectors = mock(FeedbackVectorIndex.class);
        when(vectors.dimension()).thenReturn(5);
        when(vectors.fetch(any(), anyList(), any())).thenReturn(Map.of());
        var json = new ObjectMapper().findAndRegisterModules();
        var compression = new FeedbackCompression(embedding, vectors,
                new FeedbackCompressionProperties(true, 3, 15000, .90, 32, .75, 2, 3, 60, .96, 300, 600, 32768, 67108864, 512),
                json);
        compression.tieredPolicy(new FeedbackTieredProperties(true, 32768));
        var prep = new FeedbackPreparationService(service, steps, objects, FeedbackPolicy.defaults(), new FeedbackClusters(null, null),
                fastRetryGovernance, compression);
        prep.configureRerank(true, new QwenFeedbackReranker("http://127.0.0.1:1/reranks", "fixture", json), FeedbackReusePolicy.defaults());
        var run = UUID.randomUUID();
        var request = new Request(new DanmakuTypes.Query(1001, WINDOW_START, WINDOW_START.plusDays(1)),
                Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, prep.reportRulesVersion(run));
        var control = new CallControl(Instant.now().plusSeconds(60), new CancellationToken());
        var job = prep.requestMaterials(run, owner, request, control.deadline());
        for (int n = 0; n < 10 && !prep.materialsReady(job.id()); n++) {
            for (var step : prep.pending(job.id())) prep.advance(job.id(), step, control.cancellation());
        }
        prep.startCompressedReport(job.id(), owner, null, control);
        for (int n = 0; n < 8 && jobs.get(job.id()).phase() != Phase.READY && jobs.get(job.id()).phase() != Phase.FAILED; n++) {
            service.advance(job.id());
            Thread.sleep(5);
        }
        assertEquals(expectReady ? Phase.READY : Phase.FAILED, jobs.get(job.id()).phase(),
                () -> "error=" + jobs.get(job.id()).errorCode()
                        + " confirm=" + confirmCalls.get() + " write=" + writeCalls.get());
        int expectedConfirm=Math.min(2,1+confirmFailures);
        int expectedWrite=confirmFailures==2?0:Math.min(2,1+writeFailures);
        assertEquals(expectedConfirm,confirmCalls.get());
        assertEquals(expectedWrite,writeCalls.get());
        assertEquals(expectedConfirm+expectedWrite,jobs.get(job.id()).modelCalls());
        verify(admission,times(1+(expectedWrite>0?1:0))).beforeFeedbackAttempt(1);
        verify(admission,times((expectedConfirm==2?1:0)+(expectedWrite==2?1:0))).beforeFeedbackAttempt(2);
        verify(admission,never()).beforeFeedbackAttempt(3);
        assertTrue(ledger.openReservations().isEmpty());
        assertEquals(expectedConfirm+expectedWrite,ledger.conservativeUsedFen(),
                "The mock ledger rounds each dispatch to one simulated fen");
        assertEquals(expectedConfirm+expectedWrite-confirmFailures-writeFailures,ledger.knownSettledFen(),
                "Every success is settled and each timeout retains only its own simulated reservation");
        if (expectReady) {
            var report = prep.reportJson(job.id(), owner, control);
            assertEquals(1, report.topics().size());
        } else {
            assertEquals("ATTEMPTS_EXHAUSTED", jobs.get(job.id()).errorCode());
        }
    }
    private static void localDispatch(CallControl control,boolean timeout){
        ModelBudget.execute(control,"fixture",false,64,()->{
            var reservation=EvaluationFeeGate.admitChat("fixture","127.0.0.1",64,32);
            if(timeout){
                reservation.fail("WAIT_TIMEOUT");
                throw new com.tianmu.agent.model.TransportFailure("MODEL_CALL_TIMEOUT","simulated read timeout",
                        com.tianmu.agent.model.TransportFault.of(com.tianmu.agent.model.TransportFault.Kind.WAIT_TIMEOUT,50));
            }
            var response=new ObjectMapper().createObjectNode();
            response.putObject("usage").put("prompt_tokens",20).put("completion_tokens",10);
            reservation.settle(response);
            return response;
        });
    }
}
