package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.*;
import com.sun.net.httpserver.HttpServer;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.model.deepseek.*;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.runtime.control.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.net.*;
import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class RepresentativeReportPipelineTest {
    private static final LocalDateTime WINDOW_START = LocalDate.now(DanmakuTypes.ZONE).minusDays(2).atStartOfDay();
    @TempDir Path directory;
    @Test void realProviderProjectionOnlyReadsRepresentativesAndPersistsCanonicalJson() throws Exception {
        var json=new ObjectMapper().findAndRegisterModules();var requests=new CopyOnWriteArrayList<String>();var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        server.createContext("/chat/completions",exchange->{try{
            String body=new String(exchange.getRequestBody().readAllBytes(),java.nio.charset.StandardCharsets.UTF_8);requests.add(body);
            var wire=json.readTree(body);var payload=json.readTree(wire.path("messages").get(wire.path("messages").size()-1).path("content").asText());
            var assignments=new LinkedHashMap<String,String>();for(var g:payload.path("groups"))assignments.put(g.path("id").asText(),"T1");
            var topic=new LinkedHashMap<String,Object>();topic.put("key","T1");topic.put("title","声音清晰度");topic.put("observation","代表反馈认为配乐影响人声辨识。");topic.put("recommendation","建议检查配乐和人声的平衡。");
            if(payload.path("representative_review").asBoolean()){
                assignments.clear();payload.path("expected_input_ids").forEach(id->assignments.put(id.asText(),"T1"));
                var ids=new ArrayList<String>();for(var g:payload.path("groups"))for(var rep:g.path("representatives"))ids.add(rep.path("id").asText());Collections.reverse(ids);
                topic.put("selection",Map.of("representativeIds",ids.stream().limit(3).toList(),"frameMs",List.of(),"coherence","COHERENT","distinct",true,"reason","原话支持音量建议；静帧不能核实声音，不引用画面。"));
            }
            var content=Map.of("topics",List.of(topic),"assignments",assignments);
            byte[] result=json.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","stop","message",Map.of("content",json.writeValueAsString(content)))),"usage",Map.of("prompt_tokens",300,"completion_tokens",80)));
            exchange.sendResponseHeaders(200,result.length);exchange.getResponseBody().write(result);
        }finally{exchange.close();}});server.start();
        try {
            var properties=new DeepSeekProperties(URI.create("http://127.0.0.1:"+server.getAddress().getPort()),"fixture","fixture","fixture",Duration.ofSeconds(2),384,1536,"fixture",false);
            var models=new DeepSeekFeedbackModels(new DeepSeekClient(properties,json),properties,json,new PromptCatalog());
            var jobs=new MemoryFeedbackJobStore();var steps=new MemoryFeedbackPreparationStore();var objects=new FeedbackObjects(new FileObjectStore(directory),json);
            var owner=new AccessScope("tenant","creator",Set.of(1001L));var rows=new ArrayList<Unit>();
            rows.add(unit(1,Source.COMMENT,"背景音乐盖住人声了",120L));
            for(int i=2;i<=22;i++)rows.add(unit(i,Source.COMMENT,"音乐太大听不清楚",1L));
            rows.add(unit(23,Source.COMMENT,"太吵",0L));rows.add(unit(24,Source.DANMAKU,"手机外放，听不清楚",null));
            var exports=new AtomicInteger();FeedbackSnapshotPort source=new FeedbackSnapshotPort(){
                public void authorize(AccessScope scope,long video){if(!scope.equals(owner) || video!=1001)throw new AgentException("FORBIDDEN","fixture");}
                public Receipt export(Request r,AccessScope scope,CallControl c,java.util.function.Consumer<List<Unit>> sink){authorize(scope,r.query().videoId());exports.incrementAndGet();sink.accept(rows);return new Receipt(Instant.now(),new Counts(23,1,0,0,24));}
            };
            var service=new FeedbackAnalysisService(jobs,objects,source,models,FeedbackPolicy.defaults());
            FeedbackEmbedding embedding=new FeedbackEmbedding(){public String version(){return "fixture";}public int dimension(){return 3;}public List<List<Float>> embed(List<String> t,CallControl c){return t.stream().map(v->List.of(1f,0f,0f)).toList();}};
            var vectors=mock(FeedbackVectorIndex.class);when(vectors.dimension()).thenReturn(3);when(vectors.fetch(any(),anyList(),any())).thenReturn(Map.of());
            var policy=new FeedbackCompressionProperties(true,3,15000,.90,32,.75,2,3,60,.96,300,600,32768,67108864,512);
            var preparation=new FeedbackPreparationService(service,steps,objects,FeedbackPolicy.defaults(),new FeedbackClusters(null,null),FeedbackRuntimeProperties.defaults(),new FeedbackCompression(embedding,vectors,policy,json));
            var request=new Request(new DanmakuTypes.Query(1001,WINDOW_START,WINDOW_START.plusDays(1)),Set.of(Source.COMMENT,Source.DANMAKU),Grounding.VIDEO_GROUNDED,0L,10000L,FeedbackCompression.FIVE_VERSION);
            var run=UUID.randomUUID();FeedbackJobStore.Job job;
            try(var provider=io.opentelemetry.sdk.trace.SdkTracerProvider.builder().build()){
                var span=provider.get("test").spanBuilder("agent.tool").startSpan();
                try(var scope=span.makeCurrent()){job=preparation.requestMaterials(run,owner,request,Instant.now().plusSeconds(90));
                    assertEquals(Optional.of(span.getSpanContext().getSpanId()),preparation.materialTrigger(job.id(),span.getSpanContext().getTraceId()));
                    assertTrue(preparation.materialTrigger(job.id(),"0".repeat(32)).isEmpty());
                }finally{span.end();}
            }
            for(int n=0;n<10 && !preparation.materialsReady(job.id());n++)for(var step:preparation.pending(job.id()))preparation.advance(job.id(),step,new CancellationToken());
            var control=new CallControl(Instant.now().plusSeconds(90),new CancellationToken());var material=preparation.materials(job.id(),owner,control);
            assertEquals(3,material.representativeCount());assertEquals(1,material.excluded().size());assertEquals(23,material.eligibleCounts().total());
            var video=new VideoContent.Facts("video-content-v1",1001,"version",0,10000,"摄影教程",List.of(new VideoContent.Moment(1000,"演示参数")),"","SAMPLED_FRAMES",List.of(1000L),"fixture",Instant.now());
            preparation.startCompressedReport(job.id(),owner,video,control);
            for(int n=0;n<12 && jobs.get(job.id()).phase()!=Phase.READY;n++)service.advance(job.id());
            assertEquals(Phase.READY,jobs.get(job.id()).phase(),()->String.valueOf(jobs.get(job.id()).errorCode()));
            var report=preparation.reportJson(job.id(),owner,control);
            assertEquals(1,exports.get());assertEquals(2,requests.size());assertFalse(requests.get(0).contains("originalIds"));assertTrue(requests.get(0).contains("背景音乐盖住人声了"));assertTrue(requests.get(1).contains("representative_review"));
            assertEquals(22,report.topics().get(0).commentCount());assertEquals(1,report.topics().get(0).danmakuCount());assertEquals(3,report.topics().get(0).representatives().size());assertEquals("D:24",report.topics().get(0).representatives().get(0).id());
            assertEquals(24L,report.daily().values().stream().mapToLong(Long::longValue).sum());assertEquals(1,report.playback().plotted());assertEquals(0,report.playback().omitted());assertFalse(requests.get(0).contains("playbackMissing"));assertFalse(requests.get(0).contains("raw_unique_audience"));
            assertEquals(report,preparation.storedReportJson(job.id(),owner));var html=new String(report.html(),java.nio.charset.StandardCharsets.UTF_8);assertFalse(html.contains("关于本次分析"));assertTrue(html.contains("class='dm-track'"));assertFalse(html.contains("/video/1001"));assertFalse(html.contains("更多原话与片段依据"));
            assertFalse(html.contains("阅读说明"));assertFalse(html.contains("按发送日期查看反馈"));
            assertTrue(html.contains("<h2 class='sec-title'>三、下期视频参考</h2>"));assertFalse(html.contains("可以尝试"));
            assertTrue(html.indexOf("二、核心焦点拆解")<html.indexOf("四、翻看观众原话"));
            int topicStart=html.indexOf("<article id='topic-1'");
            String topicHtml=html.substring(topicStart,html.indexOf("</article>",topicStart));
            assertEquals(2,topicHtml.split("<blockquote class='cm-body'>",-1).length-1);
            assertTrue(html.indexOf("<blockquote class='cm-body'>",topicStart)<html.indexOf("<section class='doc-section' id='creation'>",topicStart));
            assertEquals(1,html.split("建议检查配乐和人声的平衡。",-1).length-1);
            assertTrue(html.contains("class='tl-chart-wrap'"));assertFalse(html.contains("SAMPLED_FRAMES"));
            assertFalse(html.contains(WINDOW_START.toString()));
            assertTrue(html.contains("<h1 class='hero-title'>这条视频，观众怎么说</h1>"));
            assertFalse(html.contains("视频 #1001"));assertFalse(html.contains("视频1001观众反馈报告"));
            for(String internal:List.of("证据成员","授权证据","分桶统计","SAMPLED_FRAMES"))assertFalse(html.contains(internal),internal);
            var readableScope=new LinkedHashMap<String,Object>(report.scope());
            readableScope.put("start","1970-01-01T00:00");readableScope.put("video_title","标题<script>alert(1)</script>");
            var readable=new FeedbackReportJson(report.schemaVersion(),report.title(),report.summary(),report.topics(),report.otherTopics(),report.method(),report.videoSummary(),readableScope,report.dataAsOf(),report.videoCoverage(),report.unclassifiedExamples(),report.daily(),report.playback(),report.videoDetails());
            var readableHtml=new String(readable.html(),java.nio.charset.StandardCharsets.UTF_8);
            assertTrue(readableHtml.contains("截至 "));assertFalse(readableHtml.contains("1970-01-01"));
            assertTrue(readableHtml.contains("标题&lt;script&gt;"));assertFalse(readableHtml.contains("<script>alert(1)"));
            assertEquals(List.of(1000L),report.videoDetails().sampledAtMs());assertEquals("演示参数",report.videoDetails().moments().get(0).observation());assertEquals(List.of(),report.topics().get(0).selectedFrameMs());assertFalse(html.contains("原话播放位置附近的采样画面"));
            var historical=(com.fasterxml.jackson.databind.node.ObjectNode)json.valueToTree(report);historical.remove(List.of("daily","playback","videoDetails"));var old=json.treeToValue(historical,FeedbackReportJson.class);assertTrue(old.daily().isEmpty());assertNull(old.playback());assertNull(old.videoDetails());
            var asset=service.asset(job.id(),owner,request);
            var exactQuotes=preparation.historicalQuotes(job.id(),owner,"手机外放",0,10,control);
            assertEquals(1,exactQuotes.matched());
            assertEquals("手机外放，听不清楚",exactQuotes.rows().get(0).original().text());
            var exactLikes = preparation.historicalQuotes(job.id(),owner,"音乐盖住说话声",120L,null,0,10,control);
            assertEquals(1, exactLikes.matched());
            assertEquals("背景音乐盖住人声了", exactLikes.rows().get(0).original().text());
            assertEquals(120L, exactLikes.rows().get(0).original().likeCount());
            assertEquals(0, preparation.historicalQuotes(job.id(),owner,"相同赞数也不能猜",1L,null,0,10,control).matched());
            assertEquals(21, preparation.historicalQuotes(job.id(),owner,"音乐",1L,null,0,10,control).matched());
            var rankedQuotes = preparation.historicalQuotes(job.id(),owner,"音乐",null,2,0,10,control);
            assertEquals(2, rankedQuotes.matched());
            assertEquals(List.of(120L, 1L), rankedQuotes.rows().stream().map(q -> q.original().likeCount()).toList());
            var secondQuote = preparation.historicalQuotes(job.id(),owner,"音乐",null,2,1,10,control);
            assertEquals(1, secondQuote.rows().size());
            assertEquals(1L, secondQuote.rows().get(0).original().likeCount());
            assertEquals("太吵",preparation.historicalQuotes(job.id(),owner,"太吵",0,10,control).rows().get(0).original().text());
            assertEquals("FORBIDDEN",assertThrows(AgentException.class,()->preparation.historicalQuotes(job.id(),
                    new AccessScope("tenant","creator",Set.of()),"手机",0,10,control)).code());
            assertEquals("REPRESENTATIVE_ONLY",assertThrows(AgentException.class,()->service.search(asset,"音乐",0,5)).code());
            assertEquals("REPRESENTATIVE_ONLY",assertThrows(AgentException.class,()->service.originalText(asset,report.topics().get(0).id(),"C:2",0,50)).code());
            assertEquals("REPRESENTATIVE_ONLY",assertThrows(AgentException.class,()->service.read(asset,"originals",report.topics().get(0).id(),0,5)).code());
            assertEquals("FORBIDDEN",assertThrows(AgentException.class,()->preparation.storedReportJson(job.id(),new AccessScope("tenant","creator",Set.of()))).code());
        } finally {server.stop(0);}
    }
    private Unit unit(int id,Source source,String text,Long likes){return new Unit((source==Source.COMMENT?"C:":"D:")+id,source,""+id,text,"",false,source==Source.DANMAKU?1000L:null,"viewer"+id,WINDOW_START.plusHours(9).atZone(DanmakuTypes.ZONE).toInstant(),likes);}
}
