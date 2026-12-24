package com.tianmu.agent.video;

import com.tianmu.agent.core.VideoContent;
import com.tianmu.agent.core.AnalysisContract;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.evaluation.admission.EvaluationFeeGate;
import com.tianmu.agent.harness.trace.TraceUsage;
import com.tianmu.agent.runtime.control.*;
import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.context.Context;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import java.net.*;
import java.net.http.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class VideoAnalysisServiceTest {
    @Test void parallelExperimentHasSeparateCacheAndDefaultKeepsSpeechAssistance() {
        var beans=new StaticListableBeanFactory();
        beans.addBean("video",new VideoContentPort(){
            public VideoContent.Source source(long id,AccessScope scope,CallControl c){return new VideoContent.Source(id,VERSION,1000);}
            public VideoContent.Media media(long id,String v,long start,long end,AccessScope scope,CallControl c){return new VideoContent.Media(new VideoContent.Source(id,v,1000),start,end,List.of(new VideoContent.Frame(500,"/9j/")),"audio");}
        });
        var cache=new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class),JSON);
        var vision=mock(VisionModelPort.class);var audio=mock(TranscriptionPort.class);
        when(audio.transcribeTimed(anyString(),eq(0L),eq(1000L),any())).thenReturn(new com.tianmu.agent.video.content.TimedTranscript(0,1000,"口述",com.tianmu.agent.video.content.TimedTranscript.State.AVAILABLE,com.tianmu.agent.video.content.TimedTranscript.Precision.CLIP,List.of(new com.tianmu.agent.video.content.TimedTranscript.Segment(0,1000,"口述"))));
        when(vision.understand(any(),anyString(),anyString(),any())).thenReturn(JSON.createObjectNode().put("summary","板书").set("moments",JSON.createArrayNode()));
        var config=new VideoModelProperties(true,"compatible",URI.create("https://vision.example"),"key","vision","asr");
        var serial=new VideoAnalysisService(config,beans.getBeanProvider(VideoContentPort.class),cache,OpenTelemetry.noop().getTracer("test"),vision,audio,new VideoAnalysisFlights());
        serial.analyze(7,0L,1000L,"",owner("1"),control());
        try(var pipeline=new VideoUnderstanding(new VideoUnderstandingPolicy(true,2))){
            var parallel=new VideoAnalysisService(config,beans.getBeanProvider(VideoContentPort.class),cache,OpenTelemetry.noop().getTracer("test"),vision,audio,new VideoAnalysisFlights(),pipeline);
            parallel.analyze(7,0L,1000L,"",owner("1"),control());
        }
        serial.analyze(7,0L,1000L,"",owner("1"),control());
        verify(vision,times(1)).understand(any(),anyString(),eq("口述"),any());
        verify(vision,times(1)).understand(any(),anyString(),eq(""),any());
        verify(audio,times(2)).transcribeTimed(anyString(),eq(0L),eq(1000L),any());
    }
    @Test void independentAsrReceivesExactClipAndFeedsVisionEvenWithLegacyModelUnset() {
        var beans=new StaticListableBeanFactory();var port=mock(VideoContentPort.class);beans.addBean("video",port);
        var source=new VideoContent.Source(7,VERSION,300000);
        when(port.source(anyLong(),any(),any())).thenReturn(source);
        when(port.media(anyLong(),anyString(),anyLong(),anyLong(),eq(12),any(),any())).thenReturn(new VideoContent.Media(source,270000,300000,List.of(new VideoContent.Frame(280000,"jpeg")),"wav"));
        var asr=mock(TranscriptionPort.class);when(asr.modelName()).thenReturn("qwen-audio-3.0-asr-flash");
        when(asr.transcribeTimed(eq("wav"),eq(270000L),eq(300000L),any())).thenReturn(new com.tianmu.agent.video.content.TimedTranscript(270000,300000,"定义域",com.tianmu.agent.video.content.TimedTranscript.State.AVAILABLE,com.tianmu.agent.video.content.TimedTranscript.Precision.CLIP,List.of(new com.tianmu.agent.video.content.TimedTranscript.Segment(270000,300000,"定义域"))));
        var vision=mock(VisionModelPort.class);
        when(vision.understand(any(),anyString(),eq("定义域"),any())).thenReturn(JSON.createObjectNode().put("summary","板书").set("moments",JSON.createArrayNode()));
        var service=new VideoAnalysisService(new VideoModelProperties(true,"compatible",URI.create("https://vision.example"),"test-key","vision",""),beans.getBeanProvider(VideoContentPort.class),new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class),JSON),OpenTelemetry.noop().getTracer("test"),vision,asr,new VideoAnalysisFlights());
        var facts=service.analyze(7,270000L,300000L,"说明",owner("viewer"),control());
        assertEquals("定义域",facts.transcript());verify(asr).transcribeTimed(eq("wav"),eq(270000L),eq(300000L),any());
        verify(vision).understand(any(),anyString(),eq("定义域"),any());
    }
    private static final String VERSION="a".repeat(64);
    private static final ObjectMapper JSON=new ObjectMapper().findAndRegisterModules();
    private static CallControl control() { return new CallControl(Instant.now().plusSeconds(10),new CancellationToken()); }
    private static AccessScope owner(String user) { return new AccessScope("tenant",user,Set.of(7L),"auth"); }
    @SuppressWarnings({"unchecked","rawtypes"})
    private static HttpClient http(String result) {
        HttpClient http=mock(HttpClient.class); HttpResponse<byte[]> response=mock(HttpResponse.class);
        when(response.statusCode()).thenReturn(200); when(response.body()).thenReturn(result.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        doReturn(CompletableFuture.completedFuture(response)).when(http).sendAsync(any(HttpRequest.class),any(HttpResponse.BodyHandler.class)); return http;
    }
    private static VideoAnalysisService service(VideoContentPort port, HttpClient http) {
        var beans=new StaticListableBeanFactory(); beans.addBean("video",port);
        return new VideoAnalysisService(new VideoModelProperties(true,"compatible",URI.create("https://vision.example"),"test-key","vision",""),
                beans.getBeanProvider(VideoContentPort.class),new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class),JSON),JSON,OpenTelemetry.noop().getTracer("test"),http);
    }
    private static VideoContentPort port(AtomicInteger authorizations) {
        return new VideoContentPort() {
            public VideoContent.Source source(long id,AccessScope scope,CallControl c) { authorizations.incrementAndGet(); return new VideoContent.Source(id,VERSION,1000); }
            public VideoContent.Media media(long id,String v,long start,long end,AccessScope scope,CallControl c) {
                return new VideoContent.Media(new VideoContent.Source(id,v,1000),start,end,List.of(new VideoContent.Frame(500,"/9j/")),"");
            }
        };
    }
    @Test void contentIsAnchoredCachedPerOwnerAndUsageCountedWithoutInventingAudio() {
        String response="{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"content\":\"{\\\"summary\\\":\\\"角色进入画面\\\",\\\"moments\\\":[{\\\"atMs\\\":500,\\\"observation\\\":\\\"角色出现在画面左侧\\\"}]}\"}}],\"usage\":{\"prompt_tokens\":17,\"completion_tokens\":9}}";
        var auth=new AtomicInteger(); var http=http(response); var service=service(port(auth),http); var usage=new TraceUsage();
        var budget = new ModelBudget(100, 50);
        try (var ignored=Context.current().with(TraceUsage.KEY,usage).makeCurrent()) {
            var first=service.analyze(7,null,null,"",owner("1"),control().withBudget(budget));
            assertEquals("SAMPLED_FRAMES",first.coverage()); assertEquals("",first.transcript());
            assertEquals(500,first.moments().get(0).atMs());
            assertEquals(first,service.analyze(7,null,null,"",owner("1"),control().withBudget(budget)));
            assertEquals(3,auth.get(),"Reauthorize shared results and cache hits");
            assertEquals(1L,usage.totals().get("usage.reported_calls"));
            assertEquals(26L,usage.totals().get("usage.total_tokens"));
            service.analyze(7,null,null,"",owner("2"),control().withBudget(budget));
            assertEquals(2L,usage.totals().get("usage.reported_calls"),"Cache must not cross owners");
            assertEquals(52L, budget.attributes().get("budget.charged_tokens"), "Cache hit must not reserve or charge tokens");
        }
    }
    @Test void tokenBudgetRejectsBeforeVisionNetworkRequest() {
        var http = http("{}");
        var service = service(port(new AtomicInteger()), http);
        var budget = new ModelBudget(10, 50);
        try (var scope = Context.current().makeCurrent()) {
            assertEquals("MODEL_TOKEN_BUDGET_EXCEEDED", assertThrows(AgentException.class, () -> service.analyze(7, null, null, "", owner("1"), control().withBudget(budget))).code());
            verifyNoInteractions(http);
        }
    }
    @Test void publicReadGrantCanUseVideoUnderstandingButMissingReadGrantStopsBeforeModel() {
        var beans=new StaticListableBeanFactory();var authorizations=new AtomicInteger();beans.addBean("video",port(authorizations));
        var vision=mock(VisionModelPort.class);
        when(vision.understand(any(),eq(VideoAnalysisService.FACT_FOCUS),anyString(),any())).thenReturn(JSON.createObjectNode().put("summary","公开视频画面").set("moments",JSON.createArrayNode().add(JSON.createObjectNode().put("atMs",500).put("observation","场景"))));
        var service=new VideoAnalysisService(new VideoModelProperties(true,"compatible",URI.create("https://vision.example"),"key","vision",""),beans.getBeanProvider(VideoContentPort.class),new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class),JSON),OpenTelemetry.noop().getTracer("test"),vision,mock(TranscriptionPort.class),new VideoAnalysisFlights());
        var viewer=new AccessScope("tenant","viewer",Set.of(),"auth",Set.of(7L));
        assertEquals("公开视频画面",service.analyze(7,null,null,"",viewer,control()).summary());
        assertThrows(AgentException.class,()->service.analyze(7,null,null,"",new AccessScope("tenant","viewer",Set.of()),control()));
        verify(vision,times(1)).understand(any(),eq(VideoAnalysisService.FACT_FOCUS),anyString(),any());
    }
    @Test void forcedRefreshReadsTheSameRangeAgainAndReplacesTheCachedFacts() {
        var beans = new StaticListableBeanFactory();
        beans.addBean("video", port(new AtomicInteger()));
        var vision = mock(VisionModelPort.class);
        when(vision.understand(any(), anyString(), anyString(), any()))
                .thenReturn(JSON.createObjectNode().put("summary", "旧场景").set("moments", JSON.createArrayNode()))
                .thenReturn(JSON.createObjectNode().put("summary", "重看后的场景").set("moments", JSON.createArrayNode()));
        var service = new VideoAnalysisService(new VideoModelProperties(true, "compatible",
                URI.create("https://vision.example"), "test-key", "vision", ""),
                beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON),
                OpenTelemetry.noop().getTracer("test"), vision, mock(TranscriptionPort.class), new VideoAnalysisFlights());
        var caller = owner("viewer");

        assertEquals("旧场景", service.analyze(7, null, null, "", caller, control()).summary());
        var refreshed = service.refresh(7, null, null, "", caller, control());
        assertEquals("重看后的场景", refreshed.summary());
        assertEquals(refreshed, service.analyze(7, null, null, "", caller, control()));
        var outsider = new AccessScope("tenant", "viewer", Set.of());
        assertEquals("FORBIDDEN", assertThrows(AgentException.class,
                () -> service.refresh(7, null, null, "", outsider, control())).code());
        verify(vision, times(2)).understand(any(), anyString(), anyString(), any());
    }

    @Test void differentlyWordedQuestionsReuseGenericFactsAndStillReauthorize() {
        var beans=new StaticListableBeanFactory();var authorizations=new AtomicInteger();beans.addBean("video",port(authorizations));
        var vision=mock(VisionModelPort.class);
        when(vision.understand(any(),eq(VideoAnalysisService.FACT_FOCUS),anyString(),any())).thenReturn(JSON.createObjectNode().put("summary","角色在草地上").set("moments",JSON.createArrayNode().add(JSON.createObjectNode().put("atMs",500).put("observation","草地上的角色"))));
        var service=new VideoAnalysisService(new VideoModelProperties(true,"compatible",URI.create("https://vision.example"),"key","vision",""),beans.getBeanProvider(VideoContentPort.class),new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class),JSON),OpenTelemetry.noop().getTracer("test"),vision,mock(TranscriptionPort.class),new VideoAnalysisFlights());
        var first=service.analyze(7,null,null,"下一条视频给我灵感",owner("1"),control());
        assertEquals(first,service.analyze(7,null,null,"就是现在的视频，换个措辞问灵感",owner("1"),control()));
        verify(vision,times(1)).understand(any(),eq(VideoAnalysisService.FACT_FOCUS),anyString(),any());
        assertEquals(3,authorizations.get());
        assertEquals("FORBIDDEN",assertThrows(AgentException.class,()->service.analyze(7,null,null,"同一个问题",new AccessScope("tenant","1",Set.of()),control())).code());
        service.analyze(7,null,null,"另一个作者",owner("2"),control());
        service.analyze(7,0L,700L,"新片段",owner("1"),control());
        verify(vision,times(3)).understand(any(),eq(VideoAnalysisService.FACT_FOCUS),anyString(),any());
    }
    @Test void reportPicturesReuseTwelveLocalThumbnailsAndRequestOnlyExactAuthorizedFrames() throws Exception {
        var beans=new StaticListableBeanFactory();
        var port=mock(VideoContentPort.class);beans.addBean("video",port);
        var source=new VideoContent.Source(7,VERSION,300000);
        var image=new java.awt.image.BufferedImage(640,360,java.awt.image.BufferedImage.TYPE_INT_RGB);
        var jpeg=new java.io.ByteArrayOutputStream();javax.imageio.ImageIO.write(image,"jpeg",jpeg);
        var encoded=Base64.getEncoder().encodeToString(jpeg.toByteArray());
        var frames=java.util.stream.LongStream.range(0,12).mapToObj(i->new VideoContent.Frame(500+1000*i,encoded)).toList();
        var media=new VideoContent.Media(source,0,12000,frames,"");
        when(port.source(eq(7L),any(),any())).thenReturn(source);
        when(port.media(eq(7L),eq(VERSION),eq(0L),eq(12000L),eq(12),any(),any())).thenReturn(media);
        when(port.exactFrame(eq(7L),eq(VERSION),eq(1729L),any(),any())).thenReturn(new VideoContent.Frame(1729,encoded));
        when(port.exactFrame(eq(7L),eq(VERSION),eq(2501L),any(),any())).thenReturn(new VideoContent.Frame(2500,encoded));
        var vision=mock(VisionModelPort.class);
        when(vision.understand(same(media),eq(VideoAnalysisService.FACT_FOCUS),anyString(),any())).thenReturn(
                JSON.createObjectNode().put("summary","板书画面").set("moments",JSON.createArrayNode()));
        var audio=mock(TranscriptionPort.class);
        var config=new VideoModelProperties(true,"compatible",URI.create("https://vision.example"),"key","vision","");
        var service=new VideoAnalysisService(config,beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class),JSON),OpenTelemetry.noop().getTracer("test"),vision,audio,new VideoAnalysisFlights());

        var facts=service.analyze(7,0L,12_000L,"第一次报告",owner("1"),control());
        assertEquals(facts,service.analyze(7,0L,12_000L,"换个日期条件",owner("1"),control()));
        when(port.exactFrame(eq(7L),eq(VERSION),eq(1100L),any(),any()))
                .thenThrow(new IllegalStateException("missing frame",new java.io.IOException()));
        var pictures=service.reportPictures(facts,List.of(1100L,1729L,1729L,2501L,12000L),owner("1"),control());
        assertEquals(facts.sampledAtMs(),pictures.thumbnails().stream().map(VideoContent.Frame::atMs).toList());
        assertTrue(pictures.thumbnails().stream().allMatch(f->f.jpegBase64().length()<encoded.length()));
        assertEquals(Set.of(1729L),pictures.exactFrames().keySet());
        verify(port).exactFrame(eq(7L),eq(VERSION),eq(1729L),any(),any());
        verify(port,never()).exactFrame(eq(7L),eq(VERSION),eq(12000L),any(),any());
        verify(vision).understand(same(media),eq(VideoAnalysisService.FACT_FOCUS),anyString(),any());
        verify(audio,never()).transcribeTimed(anyString(),anyLong(),anyLong(),any());

        assertTrue(service.reportPictures(facts,List.of(700L),new AccessScope("tenant","1",Set.of()),control()).exactFrames().isEmpty());
        when(port.source(eq(7L),any(),any())).thenReturn(new VideoContent.Source(7,"b".repeat(64),12000));
        var stale=service.reportPictures(facts,List.of(700L),owner("1"),control());
        assertTrue(stale.exactFrames().isEmpty());assertTrue(stale.thumbnails().isEmpty());
        verify(port,never()).exactFrame(eq(7L),anyString(),eq(700L),any(),any());
    }

    @Test void transcriptionWithoutUsageRetainsBudgetAndPreventsVisionDispatch() {
        VideoContentPort port = new VideoContentPort() {
            public VideoContent.Source source(long id, AccessScope scope, CallControl c) { return new VideoContent.Source(id, VERSION, 1000); }
            public VideoContent.Media media(long id, String version, long start, long end, AccessScope scope, CallControl c) {
                return new VideoContent.Media(source(id, scope, c), start, end,
                        List.of(new VideoContent.Frame(500, "/9j/")), Base64.getEncoder().encodeToString(new byte[]{1, 2}));
            }
        };
        var beans = new StaticListableBeanFactory(); beans.addBean("video", port);
        var http = http("{\"text\":\"audio transcript\"}");
        var service = new VideoAnalysisService(new VideoModelProperties(true, "compatible", URI.create("https://vision.example"), "key", "vision", "asr"),
                beans.getBeanProvider(VideoContentPort.class), new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON), JSON,
                OpenTelemetry.noop().getTracer("test"), http);
        var budget = new ModelBudget(50, 50);
        try (var scope = Context.current().makeCurrent()) {
            assertEquals("MODEL_TOKEN_BUDGET_EXCEEDED", assertThrows(AgentException.class,
                    () -> service.analyze(7, null, null, "", owner("1"), control().withBudget(budget))).code());
            assertEquals(1L, budget.attributes().get("budget.unsettled_calls"));
            var request = org.mockito.ArgumentCaptor.forClass(HttpRequest.class);
            verify(http, times(1)).sendAsync(request.capture(), any(HttpResponse.BodyHandler.class));
            assertEquals("/audio/transcriptions", request.getValue().uri().getPath());
        }
    }
    @Test void mismatchedSourceAndHalfRangesCannotProduceEvidence() {
        var http=http("{}"); var service=service(port(new AtomicInteger()),http);
        assertEquals("INVALID_ARGUMENTS",assertThrows(AgentException.class,()->service.analyze(7,0L,null,"",owner("1"),control())).code());
        assertEquals("FORBIDDEN",assertThrows(AgentException.class,()->service.analyze(8,null,null,"",owner("1"),control())).code());
        verifyNoInteractions(http);
    }
    @Test void fabricatedTimeAnchorsAreRejected() {
        var http=http("{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"content\":\"{\\\"summary\\\":\\\"内容\\\",\\\"moments\\\":[{\\\"atMs\\\":999,\\\"observation\\\":\\\"未提供的位置\\\"}]}\"}}]}");
        var service=service(port(new AtomicInteger()),http);
        assertEquals("INVALID_VIDEO_ANALYSIS",assertThrows(AgentException.class,()->service.analyze(7,null,null,"",owner("1"),control())).code());
    }
    @Test void standaloneVideoTaskDoesNotRequireDanmakuDate() {
        var meaning=com.tianmu.agent.preparation.TaskMeaning.defaults();
        assertEquals("video.content",meaning.resolve("请分析视频7的画面内容",LocalDate.now()).type());
        assertEquals(Map.of("video_id",7L),meaning.resolve("请分析视频7的画面内容",LocalDate.now()).conditions());
        var review=meaning.resolve("视频7暂无观众反馈，能帮我看看视频怎么改善吗？",LocalDate.now());
        assertEquals("video.content",review.type());
        assertEquals(Set.of(AnalysisContract.Source.VIDEO),review.reading().sources());
        assertFalse(review.reading().reportRequired());
    }
    @Test void miniMaxUsesItsVlmEndpointAndOneTimestampedSheet() throws Exception {
        var bytes=new java.io.ByteArrayOutputStream();
        javax.imageio.ImageIO.write(new java.awt.image.BufferedImage(32,32,java.awt.image.BufferedImage.TYPE_INT_RGB),"jpeg",bytes);
        String image=Base64.getEncoder().encodeToString(bytes.toByteArray());
        var frames=java.util.stream.LongStream.range(0,12).mapToObj(i->new VideoContent.Frame(i*1000+500,image)).toList();
        VideoContentPort port=new VideoContentPort() {
            public VideoContent.Source source(long id,AccessScope scope,CallControl c) { return new VideoContent.Source(id,VERSION,12000); }
            public VideoContent.Media media(long id,String v,long start,long end,AccessScope scope,CallControl c) {
                return new VideoContent.Media(new VideoContent.Source(id,v,12000),start,end,frames,"");
            }
        };
        var beans=new StaticListableBeanFactory(); beans.addBean("video",port);
        HttpClient http=http("{\"base_resp\":{\"status_code\":0},\"content\":\"```json\\n{\\\"summary\\\":\\\"黑色画面\\\",\\\"moments\\\":[{\\\"atMs\\\":1500,\\\"observation\\\":\\\"未见明显内容\\\"}]}\\n```\"}");
        var service=new VideoAnalysisService(new VideoModelProperties(true,"minimax",URI.create("https://api.minimaxi.com"),"test-key","minimax-vlm-service",""),beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class),JSON),JSON,OpenTelemetry.noop().getTracer("test"),http);
        var facts=service.analyze(7,null,null,"",owner("1"),control());
        assertEquals("黑色画面",facts.summary());
        assertEquals(List.of(1500L,3500L,5500L,7500L,9500L,11500L),facts.sampledAtMs());
        var request=org.mockito.ArgumentCaptor.forClass(HttpRequest.class);
        verify(http).sendAsync(request.capture(),any(HttpResponse.BodyHandler.class));
        assertEquals("/v1/coding_plan/vlm",request.getValue().uri().getPath());
        var payload=publishedBody(request.getValue());
        assertTrue(payload.path("image_url").asText().startsWith("data:image/jpeg;base64,"));
        var prompt=payload.path("prompt").asText();
        assertTrue(prompt.contains("25～40字") && prompt.contains("核心动作和屏幕字幕"));
        assertTrue(prompt.contains("summary 不超过60字"));
    }

    private static com.fasterxml.jackson.databind.JsonNode publishedBody(HttpRequest request) throws Exception {
        var body=new java.util.concurrent.CompletableFuture<byte[]>();
        var bytes=new java.io.ByteArrayOutputStream();
        request.bodyPublisher().orElseThrow().subscribe(new java.util.concurrent.Flow.Subscriber<java.nio.ByteBuffer>() {
            public void onSubscribe(java.util.concurrent.Flow.Subscription subscription){subscription.request(Long.MAX_VALUE);}
            public void onNext(java.nio.ByteBuffer item){byte[] data=new byte[item.remaining()];item.get(data);bytes.writeBytes(data);}
            public void onError(Throwable error){body.completeExceptionally(error);}
            public void onComplete(){body.complete(bytes.toByteArray());}
        });
        return JSON.readTree(body.get(2,java.util.concurrent.TimeUnit.SECONDS));
    }

    @Test void captionReportPicturesUsesMiniMaxOfficialContractStripsBoilerplateAndDropsFabricatedTimes() throws Exception {
        var beans = new StaticListableBeanFactory();
        var port = port(new AtomicInteger());
        beans.addBean("video", port);
        String response = "{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"content\":\"{\\\"captions\\\":[{\\\"atMs\\\":500,\\\"caption\\\":\\\"底部字幕为：实测录制13分钟触发过热提示\\\"},{\\\"atMs\\\":999,\\\"caption\\\":\\\"不属于选中图片的图注\\\"}]}\"}}],\"usage\":{\"prompt_tokens\":120,\"completion_tokens\":24}}";
        var http = http(response);
        var config = new VideoModelProperties(true, "minimax", URI.create("https://api.minimaxi.com"), "test-key", "MiniMax-M3", "", "openai_chat_vision");
        var service = new VideoAnalysisService(config, beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON), JSON,
                OpenTelemetry.noop().getTracer("test"), http);
        var facts = new VideoContent.Facts("video-content-v1", 7L, VERSION, 0, 12000, "概要",
                List.of(new VideoContent.Moment(500L, "画面")), "", "SAMPLED_FRAMES", List.of(500L), "MiniMax-M3", Instant.EPOCH);
        var pictures = List.of(new VideoContent.Frame(500L, "/9j/"));

        var captions = service.captionReportPictures(facts, pictures, "相机续航测试", owner("1"), control());
        assertEquals(Map.of(500L, "实测录制13分钟触发过热提示"), captions);
        var request = org.mockito.ArgumentCaptor.forClass(HttpRequest.class);
        verify(http, times(1)).sendAsync(request.capture(), any(HttpResponse.BodyHandler.class));
        assertEquals("/v1/chat/completions", request.getValue().uri().getPath());
        var payload = publishedBody(request.getValue());
        assertEquals(512, payload.path("max_completion_tokens").asInt());
        assertEquals("disabled", payload.path("thinking").path("type").asText());
        var content = payload.path("messages").get(0).path("content");
        String instruction = content.get(0).path("text").asText();
        assertFalse(instruction.contains("相机续航测试"));
        assertTrue(instruction.contains("外观相近的小配件"));
        assertTrue(instruction.contains("描述必须以该帧文字为准"));
        assertFalse(instruction.contains("参考话题"));
        assertEquals("atMs=500", content.get(1).path("text").asText());
        assertEquals("low", content.get(content.size() - 1).path("image_url").path("detail").asText());
    }

    @Test void reportCaptionsSendOnlyTheImageBelongingToEachTimestamp() throws Exception {
        var response = JSON.writeValueAsString(Map.of("choices", List.of(Map.of("finish_reason", "stop",
                "message", Map.of("content", JSON.writeValueAsString(Map.of("captions", List.of(
                        Map.of("atMs", 500, "caption", "厨房台面上放了一只空玻璃碗"),
                        Map.of("atMs", 850, "caption", "窗边放了一台黑色小风扇"))))))),
                "usage", Map.of("prompt_tokens", 120, "completion_tokens", 24)));
        var http = http(response);
        var config = new VideoModelProperties(true, "minimax", URI.create("https://api.minimaxi.com"), "test-key",
                "MiniMax-M3", "", "openai_chat_vision");
        var client = new VideoModelClient(config, JSON, http);
        var pictures = List.of(new VideoContent.Frame(500L, "/9j/"), new VideoContent.Frame(850L, "/9j/aA=="));

        assertEquals(Map.of(500L, "厨房台面上放了一只空玻璃碗", 850L, "窗边放了一台黑色小风扇"),
                client.captionReportPictures(pictures, "日常记录", control()));
        var request = org.mockito.ArgumentCaptor.forClass(HttpRequest.class);
        verify(http, times(2)).sendAsync(request.capture(), any(HttpResponse.BodyHandler.class));
        for (int i = 0; i < pictures.size(); i++) {
            var content = publishedBody(request.getAllValues().get(i)).path("messages").get(0).path("content");
            assertEquals(3, content.size());
            assertEquals("atMs=" + pictures.get(i).atMs(), content.get(1).path("text").asText());
            assertEquals("data:image/jpeg;base64," + pictures.get(i).jpegBase64(),
                    content.get(2).path("image_url").path("url").asText());
        }
    }

    @Test void captionReportPicturesRescuesMalformedMiniMaxJsonAndStripsCrossFrameCoreference() throws Exception {
        var bytes = new java.io.ByteArrayOutputStream();
        javax.imageio.ImageIO.write(new java.awt.image.BufferedImage(32, 32, java.awt.image.BufferedImage.TYPE_INT_RGB), "jpeg", bytes);
        String image = Base64.getEncoder().encodeToString(bytes.toByteArray());
        var beans = new StaticListableBeanFactory();
        beans.addBean("video", port(new AtomicInteger()));
        String malformed = "{\"base_resp\":{\"status_code\":0},\"content\":\"```json\\n{\\\"captions\\\":[{\\\"atMs\\\":47000,\\\"caption\\\":同一针叶林构图中，片尾出现巨大橙色生物}]}\\n```\"}";
        var http = http(malformed);
        var config = new VideoModelProperties(true, "minimax", URI.create("https://api.minimaxi.com"), "test-key", "minimax-vlm-service", "");
        var service = new VideoAnalysisService(config, beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON), JSON,
                OpenTelemetry.noop().getTracer("test"), http);
        var facts = new VideoContent.Facts("video-content-v1", 7L, VERSION, 0, 60_000L, "概要",
                List.of(), "", "SAMPLED_FRAMES", List.of(47_000L), "minimax-vlm-service", Instant.EPOCH);
        var pictures = List.of(new VideoContent.Frame(47_000L, image));

        var captions = service.captionReportPictures(facts, pictures, "森林奇遇短片", owner("1"), control());
        assertEquals(Map.of(47_000L, "片尾出现巨大橙色生物"), captions);
        var request = org.mockito.ArgumentCaptor.forClass(HttpRequest.class);
        verify(http, times(1)).sendAsync(request.capture(), any(HttpResponse.BodyHandler.class));
        assertEquals("/v1/coding_plan/vlm", request.getValue().uri().getPath());
        String prompt = publishedBody(request.getValue()).path("prompt").asText();
        assertFalse(prompt.contains("森林奇遇短片"));
        assertTrue(prompt.contains("外观相近的小配件"));
        assertTrue(prompt.contains("描述必须以该帧文字为准"));
        assertFalse(prompt.contains("参考话题"));
    }

    @Test void captionReportPicturesFallsBackToEmptyMapOnFailureOrUnauthorizedCaller() {
        var beans = new StaticListableBeanFactory();
        beans.addBean("video", port(new AtomicInteger()));
        var vision = mock(VisionModelPort.class);
        when(vision.captionReportPictures(anyList(), anyString(), any()))
                .thenThrow(new AgentException("VIDEO_MODEL_UNAVAILABLE", "provider error"));
        var config = new VideoModelProperties(true, "compatible", URI.create("https://vision.example"), "key", "vision", "");
        var service = new VideoAnalysisService(config, beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON),
                OpenTelemetry.noop().getTracer("test"), vision, mock(TranscriptionPort.class), new VideoAnalysisFlights());
        var facts = new VideoContent.Facts("video-content-v1", 7L, VERSION, 0, 12000, "概要",
                List.of(), "", "SAMPLED_FRAMES", List.of(500L), "vision", Instant.EPOCH);
        var pictures = List.of(new VideoContent.Frame(500L, "/9j/"));

        assertTrue(service.captionReportPictures(facts, pictures, "", new AccessScope("tenant", "1", Set.of()), control()).isEmpty());
        verifyNoInteractions(vision);

        assertTrue(service.captionReportPictures(facts, pictures, "", owner("1"), control()).isEmpty());
        verify(vision, times(1)).captionReportPictures(anyList(), anyString(), any());
    }

    @Test void analyzeRepairsUnescapedInnerAsciiQuoteFromMiniMaxVisionOutput() throws Exception {
        var beans = new StaticListableBeanFactory();
        beans.addBean("video", port(new AtomicInteger()));
        String innerJson = "{\"summary\":\"生物图集概览\",\"moments\":[{\"atMs\":500,\"observation\":\"左下文字为“古希腊 / 勒拿九头蛇 / Λέωνα Λέων？\"（末尾部分不够清晰）。\"}]}";
        String response = JSON.writeValueAsString(Map.of("choices", List.of(
                Map.of("finish_reason", "stop", "message", Map.of("content", innerJson)))));
        var config = new VideoModelProperties(true, "minimax", URI.create("https://api.minimaxi.com"), "test-key", "MiniMax-M3", "", "openai_chat_vision");
        var service = new VideoAnalysisService(config, beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON), JSON,
                OpenTelemetry.noop().getTracer("test"), http(response));
        var facts = service.analyze(7, null, null, "", owner("1"), control());
        assertEquals("生物图集概览", facts.summary());
        assertEquals(1, facts.moments().size());
        assertEquals("左下文字为“古希腊 / 勒拿九头蛇 / Λέωνα Λέων？”（末尾部分不够清晰）。".replace("？”", "？\""), facts.moments().get(0).observation());
    }

    @Test void selectDanmakuPicturesUsesMiniMaxOfficialContractPicksValidFrameDropsNullAndIgnoresFabricatedTime()
            throws Exception {
        var beans = new StaticListableBeanFactory();
        beans.addBean("video", port(new AtomicInteger()));
        String picks = """
                {"picks":[{"topicId":"T1","atMs":1133000,"caption":"串入弹幕的说法"},
                          {"topicId":"T2","atMs":null,"caption":"弃选也忽略"},
                          {"topicId":"T3","atMs":999999}]}
                """;
        String response = JSON.writeValueAsString(Map.of("choices", List.of(
                Map.of("finish_reason", "stop", "message", Map.of("content", picks))),
                "usage", Map.of("prompt_tokens", 620, "completion_tokens", 40)));
        var http = http(response);
        var config = new VideoModelProperties(true, "minimax", URI.create("https://api.minimaxi.com"),
                "test-key", "MiniMax-M3", "", "openai_chat_vision");
        var service = new VideoAnalysisService(config, beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON), JSON,
                OpenTelemetry.noop().getTracer("test"), http);
        var facts = new VideoContent.Facts("video-content-v1", 7L, VERSION, 0, 1_200_000L, "概要",
                List.of(), "", "SAMPLED_FRAMES", List.of(500L), "MiniMax-M3", Instant.EPOCH);
        var groups = List.of(
                new VisionModelPort.DanmakuPictureCandidates("T1", "菜单参数讨论", "观众关心设置页", List.of("这里暂停看"),
                        List.of(new VideoContent.Frame(1_133_000L, "/9j/"),
                                new VideoContent.Frame(1_136_000L, "/9j/"),
                                new VideoContent.Frame(1_138_000L, "/9j/"))),
                new VisionModelPort.DanmakuPictureCandidates("T2", "杂谈吐槽", "纯玩笑弹幕", List.of("哈哈哈"),
                        List.of(new VideoContent.Frame(500L, "/9j/"))),
                new VisionModelPort.DanmakuPictureCandidates("T3", "续航反馈", "讨论机身温度", List.of("发热明显"),
                        List.of(new VideoContent.Frame(20_000L, "/9j/"))));

        var selection = service.selectDanmakuPictures(facts, groups, "相机续航实测", owner("1"), control());
        assertEquals(Map.of("T1", 1_133_000L), selection.chosen());
        assertEquals(Set.of("T2"), selection.dropped());

        var request = org.mockito.ArgumentCaptor.forClass(HttpRequest.class);
        verify(http, times(1)).sendAsync(request.capture(), any(HttpResponse.BodyHandler.class));
        assertEquals("/v1/chat/completions", request.getValue().uri().getPath());
        var payload = publishedBody(request.getValue());
        assertEquals(512, payload.path("max_completion_tokens").asInt());
        assertEquals("disabled", payload.path("thinking").path("type").asText());
        var content = payload.path("messages").get(0).path("content");
        int promptChars = 0;
        int lowImages = 0;
        for (var part : content) {
            if ("text".equals(part.path("type").asText())) {
                String text = part.path("text").asText();
                assertFalse(text.contains("caption") || text.contains("图注"));
                promptChars += text.length();
            }
            if ("image_url".equals(part.path("type").asText())
                    && "low".equals(part.path("image_url").path("detail").asText())) lowImages++;
        }
        assertTrue(promptChars < 1000, "Prompt chars exceeded ceiling: " + promptChars);
        assertEquals(5, lowImages);
    }

    @Test void selectDanmakuPicturesFallsBackToEmptyOnFailureOrUnauthorizedCaller() {
        var beans = new StaticListableBeanFactory();
        beans.addBean("video", port(new AtomicInteger()));
        var vision = mock(VisionModelPort.class);
        when(vision.selectDanmakuPictures(anyList(), anyString(), any()))
                .thenThrow(new AgentException("VIDEO_MODEL_UNAVAILABLE", "provider error"));
        var config = new VideoModelProperties(true, "compatible", URI.create("https://vision.example"),
                "key", "vision", "");
        var service = new VideoAnalysisService(config, beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON),
                OpenTelemetry.noop().getTracer("test"), vision, mock(TranscriptionPort.class), new VideoAnalysisFlights());
        var facts = new VideoContent.Facts("video-content-v1", 7L, VERSION, 0, 60_000L, "概要",
                List.of(), "", "SAMPLED_FRAMES", List.of(500L), "vision", Instant.EPOCH);
        var groups = List.of(new VisionModelPort.DanmakuPictureCandidates("T1", "标题", "要点", List.of("弹幕"),
                List.of(new VideoContent.Frame(500L, "/9j/"))));

        assertTrue(service.selectDanmakuPictures(facts, groups, "", new AccessScope("tenant", "1", Set.of()), control())
                .isEmpty());
        verifyNoInteractions(vision);

        assertTrue(service.selectDanmakuPictures(facts, groups, "", owner("1"), control()).isEmpty());
        verify(vision, times(1)).selectDanmakuPictures(anyList(), anyString(), any());
    }

    @Test void dedicatedMiniMaxPickReturnsOnlyChosenAndDroppedAndKeepsItsBudget() throws Exception {
        var beans = new StaticListableBeanFactory();
        beans.addBean("video", port(new AtomicInteger()));
        var facts = new VideoContent.Facts("video-content-v1", 7L, VERSION, 0, 60_000L, "概要",
                List.of(), "", "SAMPLED_FRAMES", List.of(500L), "minimax-vlm-service", Instant.EPOCH);
        var bytes = new java.io.ByteArrayOutputStream();
        javax.imageio.ImageIO.write(new java.awt.image.BufferedImage(32, 32, java.awt.image.BufferedImage.TYPE_INT_RGB),
                "jpeg", bytes);
        String image = Base64.getEncoder().encodeToString(bytes.toByteArray());
        String picks = """
                {"picks":[{"topicId":"T1","atMs":47000,"caption":"串入参考话题"},
                          {"topicId":"T2","atMs":null,"caption":"弃选也忽略"}]}
                """;
        var sheetHttp = http(JSON.writeValueAsString(
                Map.of("base_resp", Map.of("status_code", 0), "content", picks)));
        var miniMaxService = new VideoAnalysisService(
                new VideoModelProperties(true, "minimax", URI.create("https://api.minimaxi.com"),
                        "test-key", "minimax-vlm-service", "", "vlm_dedicated"),
                beans.getBeanProvider(VideoContentPort.class),
                new VideoContentCache(beans.getBeanProvider(javax.sql.DataSource.class), JSON),
                JSON, OpenTelemetry.noop().getTracer("test"), sheetHttp);
        var sheetGroups = List.of(new VisionModelPort.DanmakuPictureCandidates("T1", "奇遇片段", "画面出现生物",
                        List.of("哇塞"), List.of(new VideoContent.Frame(47_000L, image))),
                new VisionModelPort.DanmakuPictureCandidates("T2", "片尾杂谈", "",
                        List.of("哈哈"), List.of(new VideoContent.Frame(52_000L, image))));
        var admission = mock(EvaluationFeeGate.Admission.class);
        VisionModelPort.DanmakuPictureSelection sheetSelection;
        EvaluationFeeGate.install(admission);
        try {
            sheetSelection = miniMaxService.selectDanmakuPictures(facts, sheetGroups, "森林奇遇", owner("1"), control());
        } finally {
            EvaluationFeeGate.clear();
        }
        assertEquals(Map.of("T1", 47_000L), sheetSelection.chosen());
        assertEquals(Set.of("T2"), sheetSelection.dropped());
        verify(admission).admitVision(eq("minimax"), eq("vlm_dedicated"), eq("/v1/coding_plan/vlm"),
                eq("minimax-vlm-service"), eq(1), anyLong(), eq(512));
        var request = org.mockito.ArgumentCaptor.forClass(HttpRequest.class);
        verify(sheetHttp).sendAsync(request.capture(), any(HttpResponse.BodyHandler.class));
        String prompt = publishedBody(request.getValue()).path("prompt").asText();
        assertTrue(prompt.contains("候选atMs=47000"));
        assertTrue(prompt.contains("不贴合或为黑屏/转场"));
        assertFalse(prompt.contains("caption") || prompt.contains("图注"));
        assertTrue(prompt.length() < 1000, "Prompt chars exceeded ceiling: " + prompt.length());
    }
}
