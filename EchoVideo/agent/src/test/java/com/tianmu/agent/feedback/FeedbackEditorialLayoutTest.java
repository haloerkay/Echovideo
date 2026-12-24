package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.FeedbackAnalysis.Source;
import com.tianmu.agent.core.VideoContent;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.video.VideoAnalysisService;
import com.tianmu.agent.video.VisionModelPort.DanmakuPictureSelection;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class FeedbackEditorialLayoutTest {
    @Test void attachesExistingCaptionWithoutMakingABlindCaptionCall() {
        long at = 2_000L;
        var frame = new VideoContent.Frame(at, "Zm9v");
        var moments = List.of(new VideoContent.Moment(at, "  画面中可见反光拨轮。  "));
        var facts = new VideoContent.Facts("video-content-v1", 7, "v1", 0, 8_000, "概览", moments,
                "", "SAMPLED_FRAMES", List.of(at), "vision", Instant.EPOCH);
        var topic = new FeedbackReportJson.TopicView("T1", "反光", "观众讨论反光。", "",
                1, 0, List.of(), List.of(at));
        var report = captionReport(topic, facts.sampledAtMs(), moments);
        var analysis = mock(VideoAnalysisService.class);
        var owner = new AccessScope("tenant", "viewer", Set.of(7L));
        var control = mock(CallControl.class);
        when(analysis.reportPictures(facts, report.corePictureCandidateTimes(), owner, control))
                .thenReturn(new VideoAnalysisService.ReportPictures(List.of(frame), Map.of()));

        var output = report.attachVideoPictures(analysis, facts, owner, control);

        assertEquals(frame, output.topics().get(0).picture());
        assertEquals("画面中可见反光拨轮。", output.topics().get(0).pictureCaption());
        verify(analysis, never()).captionReportPictures(any(), anyList(), anyString(), any(), any());
    }

    @Test void captionsTheNewFrameChosenForADanmakuTopic() {
        long anchorAt = 4_000L;
        long chosenAt = 6_000L;
        var anchor = new VideoContent.Frame(anchorAt, "Zm9v");
        var chosen = new VideoContent.Frame(chosenAt, "YmFy");
        var facts = new VideoContent.Facts("video-content-v1", 7, "v1", 0, 8_000, "概览", List.of(),
                "", "SAMPLED_FRAMES", List.of(2_000L), "vision", Instant.EPOCH);
        var quote = new FeedbackCompression.Representative("D:1", Source.DANMAKU, "讨论对白断句", "",
                anchorAt, 1L, 1, false, null, null, List.of(), Instant.EPOCH);
        var topic = new FeedbackReportJson.TopicView("T1", "语音", "观众讨论断句。", "", 0, 1, List.of(quote));
        var report = captionReport(topic, facts.sampledAtMs(), facts.moments());
        var exactFrames = Map.of(anchorAt, anchor, chosenAt, chosen);
        var analysis = mock(VideoAnalysisService.class);
        var owner = new AccessScope("tenant", "viewer", Set.of(7L));
        var control = mock(CallControl.class);
        when(analysis.reportPictures(facts, report.corePictureCandidateTimes(), owner, control))
                .thenReturn(new VideoAnalysisService.ReportPictures(List.of(), exactFrames));
        when(analysis.selectDanmakuPictures(facts, report.danmakuPictureCandidates(exactFrames),
                report.videoTitle(), owner, control))
                .thenReturn(new DanmakuPictureSelection(Map.of("T1", chosenAt), Set.of()));
        when(analysis.captionReportPictures(facts, List.of(chosen), report.videoTitle(), owner, control))
                .thenReturn(Map.of(chosenAt, "画面里两人站在桌旁。"));

        var output = report.attachVideoPictures(analysis, facts, owner, control);

        assertEquals(chosen, output.topics().get(0).picture());
        assertEquals("画面里两人站在桌旁。", output.topics().get(0).pictureCaption());
        verify(analysis).captionReportPictures(facts, List.of(chosen), report.videoTitle(), owner, control);
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {"00:02 画面右侧的小屏幕据称列出 25 档、30 档、40 档和 50 档。原片使用另一台设备展示手动拨轮。"})
    void captionsSampledFramesWithoutAUsableObservation(String observation) {
        long at = 2_000L;
        var frame = new VideoContent.Frame(at, "Zm9v");
        var facts = mock(VideoContent.Facts.class);
        when(facts.sampledAtMs()).thenReturn(List.of(at));
        when(facts.moments()).thenReturn(observation == null
                ? List.of() : List.of(new VideoContent.Moment(at, observation)));
        var topic = new FeedbackReportJson.TopicView("T1", "拨轮", "观众讨论设置。", "",
                1, 0, List.of(), List.of(at));
        var report = captionReport(topic, facts.sampledAtMs(), List.of());
        var analysis = mock(VideoAnalysisService.class);
        var owner = new AccessScope("tenant", "viewer", Set.of(7L));
        var control = mock(CallControl.class);
        when(analysis.reportPictures(facts, report.corePictureCandidateTimes(), owner, control))
                .thenReturn(new VideoAnalysisService.ReportPictures(List.of(frame), Map.of()));
        when(analysis.captionReportPictures(facts, List.of(frame), report.videoTitle(), owner, control))
                .thenReturn(Map.of(at, "拨轮位于手指下方。"));

        var output = report.attachVideoPictures(analysis, facts, owner, control);

        assertEquals(frame, output.topics().get(0).picture());
        assertEquals("拨轮位于手指下方。", output.topics().get(0).pictureCaption());
        verify(analysis).captionReportPictures(facts, List.of(frame), report.videoTitle(), owner, control);
    }

    private static FeedbackReportJson captionReport(FeedbackReportJson.TopicView topic, List<Long> sampled,
            List<VideoContent.Moment> moments) {
        var video = new FeedbackReportJson.VideoDetails(0, 8_000, sampled, moments, false, 5_000);
        return new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要", List.of(topic), List.of(),
                Map.of("eligible_comments", topic.commentCount(), "eligible_danmaku", topic.danmakuCount()),
                null, Map.of("video_id", "7"), Instant.EPOCH, null, List.of(), Map.of(), null, video);
    }

    @Test void onlyTopicsWithAnExactPositionOrAnExplicitPictureUseAnImage() {
        var sent=Instant.parse("2026-11-07T01:02:03Z");
        var danmaku=new FeedbackCompression.Representative("D:7",Source.DANMAKU,"转动拨轮时画面有反光。","",1729L,12L,1,false,null,null,List.of(),sent);
        var comment=new FeedbackCompression.Representative("C:1",Source.COMMENT,"希望把设置写在简介里。","",null,2L,1,false,null,null);
        var topics=List.of(new FeedbackReportJson.TopicView("T1","反光","观众提到了反光。","",0,1,List.of(danmaku),List.of(2000L)),
                new FeedbackReportJson.TopicView("T2","设置","观众想看设置。","",1,0,List.of(comment)),
                new FeedbackReportJson.TopicView("T3","镜头画面","有可见的画面参考。","",1,0,List.of(comment),List.of(2000L)));
        var video=new FeedbackReportJson.VideoDetails(0,3000,List.of(1700L,1729L,2000L),
                List.of(new VideoContent.Moment(1700L,"镜头正对反光拨轮。")),false,5000);
        var report=new FeedbackReportJson("feedback-report-json-v1","观众反馈报告","反馈摘要",topics,List.of(),
                Map.of("eligible_comments",2,"eligible_danmaku",1,"topics",3,"raw",99,"route","VECTOR_RERANK","excluded",96),
                null,Map.of("video_id","1001"),sent,null,List.of(),Map.of(),null,video);
        assertEquals(List.of(1729L),report.corePictureTimes());
        var sampled=List.of(new VideoContent.Frame(1700,"eWVz"),new VideoContent.Frame(1729,"eWVz"),new VideoContent.Frame(2000,"Zm9v"));
        assertNull(report.withPictures(sampled,Map.of()).topics().get(0).picture(),"A cached sample must not silently replace a failed exact capture");
        assertNull(report.withPictures(sampled,Map.of()).topics().get(1).picture(),"A comment without a selected sample must not get a picture");
        assertNull(report.withPictures(sampled.subList(0,2),Map.of()).topics().get(2).picture(),"A selected sample must actually exist in the cache");
        var output=report.withPictures(sampled,Map.of(1729L,new VideoContent.Frame(1729,"LzlqLw==")));
        assertEquals(1729,output.topics().get(0).picture().atMs());
        assertNull(output.topics().get(1).picture());
        assertEquals(2000,output.topics().get(2).picture().atMs());
        String html=new String(output.html(),StandardCharsets.UTF_8);
        assertTrue(html.contains("视频 1.729 秒处的画面"));assertTrue(html.contains("▶ 00:01"));
        assertTrue(html.contains("2 条评论 / 1 条弹幕"));
        assertTrue(html.contains("<strong class='ts-tag'>00:01</strong>观众热议「反光」时的视频画面"));
        assertFalse(html.contains("邻近抽帧"));
        assertFalse(html.contains("镜头正对反光拨轮。"));
        assertFalse(html.contains("VECTOR_RERANK"));assertFalse(html.contains("水贴"));assertFalse(html.contains("共采集 99"));
    }

    @Test void emptyPictureCaptionDoesNotFallBackToRawMomentsAndPrefersMatchedFrameOverLaggedDanmaku() {
        long at = 456000L;
        var topic = new FeedbackReportJson.TopicView("T1","过热表现","观众关心持续录制时长。","",
                1,0,List.of(),List.of(at),new VideoContent.Frame(at,"Zm9v"),"纠结","","",
                "07:36 字幕提示约13分钟过热自动关机");
        String subtitle = "底部字幕为“13分钟左右它就会因为过热自动关机”。";
        String leakedMomentsText = "同一针叶林构图中左下人物仍手持发光物；"+subtitle;
        var video = new FeedbackReportJson.VideoDetails(0,500000,List.of(33000L,at),
                List.of(new VideoContent.Moment(at,leakedMomentsText)),false,500000);
        var report = new FeedbackReportJson("feedback-report-json-v1","观众反馈报告","反馈摘要",
                List.of(topic),List.of(),Map.of("eligible_comments",1),null,Map.of("video_id","730013"),
                Instant.EPOCH,null,List.of(),Map.of(),null,video);
        String html = new String(report.html(), StandardCharsets.UTF_8);
        String marker = "<strong class='ts-tag'>07:36</strong>";
        assertTrue(html.contains(marker));
        int start = html.indexOf(marker)+marker.length();
        String caption = html.substring(start,html.indexOf("</figcaption>",start));
        assertEquals("观众热议「过热表现」时的视频画面",caption);
        assertFalse(html.contains(subtitle));
        assertFalse(html.contains("同一针叶林构图"));
        assertTrue(html.contains("<div class='video-compare'><span class='video-compare-tag'>片中对照</span><p>07:36 字幕提示约13分钟过热自动关机</p></div>"));
        int mediaColStart = html.indexOf("<aside class='cluster-media-col'>");
        int figureEnd = html.indexOf("</figure>", mediaColStart);
        int compareInMedia = html.indexOf("<div class='video-compare'>", mediaColStart);
        int mediaColEnd = html.indexOf("</aside>", mediaColStart);
        assertTrue(mediaColStart > html.indexOf("<div class='cluster-text-col'>"));
        assertTrue(figureEnd > mediaColStart && compareInMedia > figureEnd && mediaColEnd > compareInMedia);
        assertTrue(html.contains(".cluster-media-col") && html.contains("grid-row: 1 / span 2;"));
        assertTrue(html.contains(".video-compare-tag::before") && html.contains("border-block-start: 1px solid var(--border);"));
        assertFalse(html.contains("border-inline-start: 2.5px solid var(--teal);"));
        assertFalse(html.contains(".cluster-grid.no-picture .evidence-stream"));

        var sent = Instant.parse("2026-11-06T12:00:00Z");
        var laggedDanmaku = new FeedbackCompression.Representative("D:9", Source.DANMAKU, "看起来不错",
                "", 56_000L, 5L, 1, false, null, null, List.of(), sent);
        var laggedTopic = new FeedbackReportJson.TopicView("T2", "调味步骤", "观众讨论分步调味。", "",
                0, 1, List.of(laggedDanmaku), List.of(33_000L));
        var unpicturedComparison = new FeedbackReportJson.TopicView("T3", "调料配比", "观众追问克数。", "",
                1, 0, List.of(), List.of(), null, "纠结", "", "", "00:12 字幕只列了6种调料名，未标克数。");
        var laggedReport = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "反馈摘要",
                List.of(laggedTopic, unpicturedComparison), List.of(), Map.of("eligible_danmaku", 1), null, Map.of("video_id", "730014"),
                sent, null, List.of(), Map.of(), null, video);
        assertEquals(List.of(), laggedReport.corePictureTimes());
        var pictured = laggedReport.withPictures(
                List.of(new VideoContent.Frame(33_000L, "Zm9v")),
                Map.of(56_000L, new VideoContent.Frame(56_000L, "LzlqLw==")));
        assertEquals(33_000L, pictured.topics().get(0).picture().atMs());
        String laggedHtml = new String(pictured.html(), StandardCharsets.UTF_8);
        String t1Slice = laggedHtml.substring(laggedHtml.indexOf("<article id='topic-1'"), laggedHtml.indexOf("</article>"));
        assertFalse(t1Slice.contains("class='video-compare'"));
        String t2Slice = laggedHtml.substring(laggedHtml.indexOf("<article id='topic-2'"));
        assertTrue(t2Slice.contains("<div class='cluster-grid no-picture'><div class='cluster-head'>"));
        assertTrue(t2Slice.contains("<div class='video-compare'><span class='video-compare-tag'>片中对照</span><p>00:12 字幕只列了6种调料名，未标克数。</p></div>"));
        assertFalse(t2Slice.contains("cluster-media-col"));

        var panFryDanmaku = new FeedbackCompression.Representative("D:10", Source.DANMAKU, "不裹粉也可以",
                "", 33_560L, 1L, 1, false, null, null, List.of(), sent);
        var coatingComparisonTopic = new FeedbackReportJson.TopicView("T4", "裹粉煎制争议", "观众讨论玉米淀粉。", "",
                0, 1, List.of(panFryDanmaku), List.of(22_864L), null, "纠结", "", "", "00:22 字幕写“每面裹上玉米淀粉 防止爆油”。");
        var eightSecondLagTopic = new FeedbackReportJson.TopicView("T5", "步骤衔接", "观众讨论步骤。", "",
                0, 1, List.of(new FeedbackCompression.Representative("D:11", Source.DANMAKU, "下一步",
                        "", 30_864L, 1L, 1, false, null, null, List.of(), sent)),
                List.of(22_864L));
        var stepVideo = new FeedbackReportJson.VideoDetails(0, 65_000L, List.of(22_864L, 33_560L),
                List.of(), false, 5000);
        var stepReport = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "反馈摘要",
                List.of(coatingComparisonTopic, eightSecondLagTopic), List.of(), Map.of("eligible_danmaku", 2), null, Map.of("video_id", "730014"),
                sent, null, List.of(), Map.of(), null, stepVideo);
        assertEquals(List.of(), stepReport.corePictureTimes());
        var lockedPictures = stepReport.withPictures(
                List.of(new VideoContent.Frame(22_864L, "Zm9v"), new VideoContent.Frame(33_560L, "LzlqLw==")),
                Map.of(33_560L, new VideoContent.Frame(33_560L, "LzlqLw=="), 30_864L, new VideoContent.Frame(30_864L, "LzlqLw==")));
        assertEquals(22_864L, lockedPictures.topics().get(0).picture().atMs());
        assertEquals(22_864L, lockedPictures.topics().get(1).picture().atMs());
    }

    @Test void summaryToneAndDraftSurvivePresentationCopiesAndLegacyJson() throws Exception {
        var instant=Instant.parse("2026-11-07T01:02:03Z");
        var topic=new FeedbackReportJson.TopicView("T1","字幕设置","有观众询问字幕如何开启。","",1,0,List.of(),
                List.of(2000L),null,"实操追问","可以在播放器里开启字幕。","","00:02 屏幕出现字幕调节提示。");
        var video=new FeedbackReportJson.VideoDetails(0,3000,List.of(2000L),List.of(),false,5000);
        var points=List.of("有观众问到 <字幕> 开关。");
        var report=new FeedbackReportJson("feedback-report-json-v1","观众反馈报告","反馈摘要",List.of(topic),List.of(),
                Map.of("eligible_comments",1,"eligible_danmaku",0,"topics",1),null,Map.of("video_id","1001"),instant,
                null,List.of(),Map.of(),null,video,List.of(),List.of(),points)
                .withVideoTitle("教程").withPictures(List.of(new VideoContent.Frame(2000L,"Zm9v")),Map.of()).forCreator(List.of());
        var json=new ObjectMapper().findAndRegisterModules();
        var tree=json.valueToTree(report);
        assertEquals("有观众问到 <字幕> 开关。",tree.path("overallSummary").get(0).asText());
        assertEquals("实操追问",tree.path("topics").get(0).path("tone").asText());
        assertEquals("可以在播放器里开启字幕。",tree.path("topics").get(0).path("replyDraft").asText());
        assertEquals("00:02 屏幕出现字幕调节提示。",tree.path("topics").get(0).path("videoComparison").asText());
        assertEquals(2000,tree.path("topics").get(0).path("picture").path("atMs").asInt());
        String html=new String(report.html(),StandardCharsets.UTF_8);
        assertTrue(html.contains("<li>有观众问到 &lt;字幕&gt; 开关。</li>"));
        assertTrue(html.contains(".verdict-list:has(> li:only-child)"));
        assertTrue(html.contains("<div class='video-compare'><span class='video-compare-tag'>片中对照</span><p>00:02 屏幕出现字幕调节提示。</p></div>"));
        ((com.fasterxml.jackson.databind.node.ObjectNode)tree).remove("overallSummary");
        ((com.fasterxml.jackson.databind.node.ObjectNode)tree.path("topics").get(0)).remove(List.of("tone","replyDraft","videoComparison"));
        var old=json.treeToValue(tree,FeedbackReportJson.class);
        assertEquals(List.of(),old.overallSummary());
        assertEquals("",old.topics().get(0).tone());
        assertEquals("",old.topics().get(0).replyDraft());
        assertEquals("",old.topics().get(0).videoComparison());
    }
    @Test void rendersNavigableReportWithoutRequiringAdviceForEveryTopic() throws Exception {
        var quote=new FeedbackCompression.Representative("C:1",Source.COMMENT,"人声很清晰，副歌这一段尤其好听。","",null,12L,1,false,null,null);
        var second=new FeedbackCompression.Representative("C:3",Source.COMMENT,"演唱情绪很自然。","",null,null,1,false,null,null);
        var third=new FeedbackCompression.Representative("C:4",Source.COMMENT,"歌词清楚。","",null,null,1,false,null,null);
        var topic=new FeedbackReportJson.TopicView("T1","演唱获得认可","观众具体提到了副歌和人声的清晰度。","下一条作品可延续目前的人声与伴奏比例。",3,0,List.of(quote,second,third));
        var reaction=new FeedbackCompression.Representative("C:2",Source.COMMENT,"一开口就惊到了，反差太大了。","",null,null,1,false,null,null);
        var observation=new FeedbackReportJson.TopicView("T2","声音与形象形成反差","部分观众表达了听到歌声之后的惊讶。","",1,0,List.of(reaction));
        var report=new FeedbackReportJson("feedback-report-json-v1","观众反馈报告","主要反馈涉及演唱表现与声音反差。",List.of(topic,observation),List.of(),
                Map.of("raw",6179L,"eligible",3419L,"eligible_comments",3419L,"eligible_danmaku",0L,"topics",2L),"一段在麦克风前的现场演唱。",Map.of("video_id","1001","start","1970-01-01T00:00","end","2026-11-11T22:25"),Instant.parse("2026-11-11T14:25:00Z"),null,List.of(),Map.of(),null,null)
                .withVideoTitle("一身肌肉之下，藏着碇真嗣 · One Last Kiss");
        String cover="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jC1sAAAAASUVORK5CYII=";
        String picture=System.getProperty("report.preview.cover");
        if(picture!=null){
            var source=javax.imageio.ImageIO.read(Path.of(picture).toFile());
            var resized=new java.awt.image.BufferedImage(640,360,java.awt.image.BufferedImage.TYPE_INT_RGB);
            var g=resized.createGraphics();g.drawImage(source,0,0,640,360,null);g.dispose();
            var bytes=new java.io.ByteArrayOutputStream();javax.imageio.ImageIO.write(resized,"jpg",bytes);
            cover="data:image/jpeg;base64,"+Base64.getEncoder().encodeToString(bytes.toByteArray());
        }
        var html=new String(report.withVideoMetadata("一身肌肉之下，藏着碇真嗣 · One Last Kiss",cover).html(),StandardCharsets.UTF_8);
        assertFalse(html.contains("class='coverage'"));assertFalse(html.contains("筛选后材料"));
        assertFalse(html.contains("6,179"));
        assertFalse(html.contains("class='video-cover'"));
        assertFalse(html.contains(cover));
        assertTrue(html.contains("<div class='hero-byline'"));
        assertFalse(new String(report.withVideoMetadata("标题","javascript:alert(1)").html(),StandardCharsets.UTF_8).contains("<figure"));
        assertTrue(html.contains("data-report-layout='editorial-v3'"));
        assertTrue(html.contains("<nav class='switch-group'"));
        assertFalse(html.contains("本期内容"));assertTrue(html.contains("<article id='topic-2'"));
        assertTrue(html.contains("<section class='doc-section' id='creation'>"));assertFalse(html.contains("<div class='action'>"));
        assertEquals(1,html.split(topic.recommendation(),-1).length-1);
        assertFalse(html.contains("更多原话与片段依据"));
        assertFalse(html.contains("关于本次分析"));
        String topicHtml=html.substring(html.indexOf("<article id='topic-1'"),html.indexOf("</article>"));
        assertTrue(topicHtml.contains(quote.text()));assertTrue(topicHtml.contains(second.text()));assertTrue(topicHtml.contains(third.text()));
        assertTrue(topicHtml.indexOf(second.text())<topicHtml.indexOf("<details class='quote-fold'>"));
        assertTrue(topicHtml.indexOf(third.text())>topicHtml.indexOf("展开其余 1 条真实原话"));
        assertTrue(html.contains("一身肌肉之下，藏着碇真嗣"));
        Files.createDirectories(Path.of("target"));Files.writeString(Path.of("target/report-editorial-quality-preview.html"),html,StandardCharsets.UTF_8);
    }

    @Test void isolatesUntrustedTextAndUsesTheSameFixedScriptInTheDocumentAndResponse() throws Exception {
        String hostile = "报价 & '引文' \"双引号\" </script><img src=x> \u2028";
        var reply = new FeedbackModels.Reply("C:2", "C:1", hostile, 3L, false);
        var comment = new FeedbackCompression.Representative("C:1", Source.COMMENT, hostile, "", null, 5L, 1,
                false, null, null, List.of(reply), Instant.parse("2026-11-07T01:02:03Z"));
        var topic = new FeedbackReportJson.TopicView("T1", hostile, hostile, "把常见问题写进简介。", 1, 0,
                List.of(comment), List.of(), null, "实操追问", hostile);
        var original = new FeedbackReportJson.Original(hostile, Source.COMMENT, null, 5L, null, "昵称 <测试>", true);
        var report = searchReport(List.of(topic), List.of(original), null, "报价").withVideoTitle(hostile);
        String html = new String(report.html(), StandardCharsets.UTF_8);

        for (String heading : List.of("一、整体概览", "二、核心焦点拆解", "三、顺手可做与下期备忘", "四、翻看观众原话")) {
            assertTrue(html.contains("<h2 class='sec-title'>" + heading + "</h2>"));
        }
        assertTrue(html.contains("href='#topic-1'"));
        assertTrue(html.contains("class='action-grid'"));
        assertTrue(html.contains("class='cm-avatar'"));
        assertTrue(html.contains("<summary>展开 1 条回复</summary>"));
        assertTrue(html.contains("data-copy='draft-1'"));
        assertTrue(html.contains("class='action-next-text' id='advice-1'"));
        assertFalse(html.contains("data-copy='advice-"));
        assertFalse(html.contains("复制备忘"));
        assertTrue(html.contains("&lt;/script&gt;&lt;img src=x&gt;"));
        assertTrue(html.contains("\\u003c/script\\u003e\\u003cimg"));
        for (String unwanted : List.of("</script><img", "class='badge'", "聚类", "直读", "剔除水贴数", "按词与时间轴查原话")) {
            assertFalse(html.contains(unwanted), unwanted);
        }
        var row = searchData(html).path("originalSearchPool").get(0);
        assertEquals(hostile, row.path("text").asText());
        assertEquals("昵称 <测试>", row.path("authorNickname").asText());
        assertTrue(row.path("reply").asBoolean());
        var legacy = new ObjectMapper().readValue("{\"text\":\"旧评论\",\"source\":\"COMMENT\"}", FeedbackReportJson.Original.class);
        assertEquals("", legacy.authorNickname());
        assertFalse(legacy.reply());
        var script = java.util.regex.Pattern.compile("<script>(.*?)</script>", java.util.regex.Pattern.DOTALL).matcher(html);
        assertTrue(script.find());
        String hash = Base64.getEncoder().encodeToString(java.security.MessageDigest.getInstance("SHA-256")
                .digest(script.group(1).getBytes(StandardCharsets.UTF_8)));
        assertFalse(script.find());
        assertTrue(html.contains("script-src 'sha256-" + hash + "'"));
        assertTrue(FeedbackReportSecurity.responsePolicy().startsWith("sandbox allow-scripts; default-src 'none';"));
        assertTrue(FeedbackReportSecurity.responsePolicy().contains("script-src 'sha256-" + hash + "'"));
        assertFalse(FeedbackReportSecurity.responsePolicy().contains("allow-same-origin"));
    }

    @Test void largePoolKeepsRepresentativeHighLikeAndFilterCoverageWithinStorageBudget() throws Exception {
        var rows = new ArrayList<FeedbackReportJson.Original>();
        String longText = "<>&'字幕".repeat(230);
        for (int i = 0; i < 3000; i++) {
            rows.add(new FeedbackReportJson.Original(longText + i, Source.COMMENT, null, (long) i, null));
        }
        String lowLikeRepresentative = "画面出现反光时会不会对焦？";
        rows.add(new FeedbackReportJson.Original(lowLikeRepresentative, Source.COMMENT, null, 1L, null));
        rows.add(new FeedbackReportJson.Original("唯一提到罕见热词的评论", Source.COMMENT, null, null, null));
        rows.add(new FeedbackReportJson.Original("在第二段的唯一弹幕", Source.DANMAKU, 1500L, 0L, null));
        var rep = new FeedbackCompression.Representative("C:1", Source.COMMENT, lowLikeRepresentative, "",
                null, 1L, 1, false, null, null);
        var topic = new FeedbackReportJson.TopicView("T1", "对焦", "有观众问到反光时怎么对焦。", "",
                1, 0, List.of(rep));
        var report = searchReport(List.of(topic), rows, new FeedbackPlaybackTrend(0, 2000, 1000, List.of(0L, 1L), 0, true), "罕见热词");
        String cover = "data:image/jpeg;base64," + "A".repeat(349_944);
        byte[] bytes = report.withVideoMetadata("对焦", cover).html();
        assertTrue(bytes.length <= com.tianmu.agent.runtime.store.ReportStore.MAX_REPORT_BYTES);
        var store=new com.tianmu.agent.adapters.storage.MemoryRunRepository();
        var owner=new com.tianmu.agent.core.AgentTypes.AccessScope("demo","creator",Set.of(1001L));
        var run=store.create("保存观众反馈报告",owner,null,null,null,null).run();
        var range=new com.tianmu.agent.core.DanmakuTypes.Query(1001,java.time.LocalDateTime.parse("2026-11-06T00:00"),
                java.time.LocalDateTime.parse("2026-11-07T00:00"));
        var request=new com.tianmu.agent.core.FeedbackAnalysis.Request(range,Set.of(Source.COMMENT,Source.DANMAKU),
                com.tianmu.agent.core.FeedbackAnalysis.Grounding.FEEDBACK_ONLY,null,null,"feedback-analysis-v1");
        var binding=new com.tianmu.agent.core.FeedbackAnalysis.Binding(UUID.randomUUID(),request,
                new com.tianmu.agent.core.FeedbackAnalysis.Counts(3002,1,0,0,1),Instant.now(),"a".repeat(64),"demo","test");
        var evidence=new com.tianmu.agent.core.AgentTypes.Evidence("ev_"+UUID.randomUUID(),run.id,owner,null,null,null,null,null,binding);
        run.execution().evidence().put(evidence);
        var artifact=store.saveReport(run.id,owner,evidence.id(),bytes);
        assertArrayEquals(bytes,store.report(run.id,owner,artifact.artifactId()));
        var pool = unpack(searchData(new String(bytes, StandardCharsets.UTF_8)).path("packedOriginals").asText());
        assertEquals(rows.size(),pool.size());
        for(int i=0;i<rows.size();i++){
            assertEquals(rows.get(i).text(),pool.get(i).get(0).asText());
            assertEquals(rows.get(i).source().name(),pool.get(i).get(1).asText());
        }
    }

    @Test void smallScatteredReportOpensAllOriginalsWithoutAnalysis(){
        var rows=java.util.stream.IntStream.range(0,9).mapToObj(i->new FeedbackReportJson.Original(
                "<".repeat(4090)+i+" 我看到了",Source.COMMENT,null,null,null)).toList();
        var report=new FeedbackReportJson("feedback-report-json-v1","观众反馈报告","",List.of(),List.of(),
                Map.of("eligible_comments",9,"eligible_danmaku",0),null,Map.of(),null,null,
                List.of(),Map.of(),null,null,List.of(),rows);
        var bytes=report.html();
        assertTrue(bytes.length<=com.tianmu.agent.runtime.store.ReportStore.MAX_REPORT_BYTES);
        var html=new String(bytes,StandardCharsets.UTF_8);
        assertTrue(html.contains("<details class='raw-drawer' open>"));
        assertTrue(html.contains("查看全部 9 条原始留言"));
        assertTrue(html.contains("有效留言较少且较分散，暂未形成集中话题。"));
        assertFalse(html.contains("<section class='doc-section' id='focus'>"));
        assertFalse(html.contains("<svg class='wc-svg word-cloud'"));
        assertDoesNotThrow(()->assertEquals(rows.stream().map(FeedbackReportJson.Original::text).toList(),
                searchData(html).path("originalSearchPool").findValuesAsText("text")));
    }

    @Test void curatedPoolKeepsFocusPeaksAndWholeMetadataWithinItsByteBudget() throws Exception {
        var at=Instant.parse("2026-11-07T01:02:03Z");
        var rep=new FeedbackCompression.Representative("C:1",Source.COMMENT,"焦点原话", "",null,0L,1,false,null,null,List.of(),at,"原署名",true);
        var topic=new FeedbackReportJson.TopicView("T1","屏幕反光","讨论了反光。","",1,0,List.of(rep));
        var trend=new FeedbackPlaybackTrend(0,3000,1000,List.of(20L,1L,18L),0,true);
        var report=searchReport(List.of(topic),List.of(),trend,"全量热词");
        var search=new FeedbackReportSearch(report);
        search.acceptUnit(new com.tianmu.agent.core.FeedbackAnalysis.Unit("C:1",Source.COMMENT,"1","焦点原话",
                "[{\"id\":\"3\"}]",false,null,"u1",at,0L,"原署名",true));
        search.acceptUnit(new com.tianmu.agent.core.FeedbackAnalysis.Unit("C:2",Source.COMMENT,"2","高赞主评",
                "",false,null,"u2",at,1000L,"高赞署名",false));
        search.acceptUnit(new com.tianmu.agent.core.FeedbackAnalysis.Unit("C:3",Source.COMMENT,"3","热门讨论的主评",
                "",false,null,"u3",at,0L,"楼主署名",false));
        search.acceptUnit(new com.tianmu.agent.core.FeedbackAnalysis.Unit("C:4",Source.COMMENT,"4","热门子回复",
                "[{\"id\":\"3\"}]",false,null,"u4",at,3000L,"回复署名",true));
        search.accept(new FeedbackReportJson.Original("波峰一",Source.DANMAKU,200L,null,at));
        search.accept(new FeedbackReportJson.Original("波峰二",Source.DANMAKU,2300L,null,at));
        for(int i=0;i<250;i++)search.accept(new FeedbackReportJson.Original(
                new UUID(i,Long.reverse(i)).toString().repeat(4),Source.COMMENT,null,0L,at,"其他观众"+i,false));
        int budget=1700;
        assertNull(search.payload(budget,null,false,false));
        String payload=search.payload(budget,null,false,true);
        assertTrue(FeedbackReportSearch.utf8(payload)<=budget);
        var data=new ObjectMapper().readTree(payload);
        assertEquals(256,data.path("originalTotal").asInt());
        assertEquals("全量热词",data.path("keywords").get(0).path("word").asText());
        assertEquals(20,data.path("playback").path("counts").get(0).asInt());
        assertFalse(data.has("packedTextPool"));
        var pool=unpack(data.path("packedOriginals").asText());
        assertTrue(pool.size()<256);
        var texts=new ArrayList<String>();
        pool.forEach(row->texts.add(row.get(0).asText()));
        assertEquals(List.of("焦点原话","波峰一","波峰二","高赞主评","热门讨论的主评"),texts.subList(0,5));
        var first=pool.get(0);
        assertEquals(at.toString(),first.get(4).asText());
        assertEquals("原署名",first.get(5).asText());
        assertEquals(0,first.get(3).asInt());
        assertTrue(first.get(6).asBoolean());
    }

    private static FeedbackReportJson searchReport(List<FeedbackReportJson.TopicView> topics,
            List<FeedbackReportJson.Original> originals, FeedbackPlaybackTrend playback, String keyword) {
        return new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "反馈摘要", topics, List.of(),
                Map.of("eligible_comments", Math.max(10,originals.stream().filter(row->row.source()==Source.COMMENT).count()),
                        "eligible_danmaku",originals.stream().filter(row->row.source()==Source.DANMAKU).count()), null, Map.of(), null, null,
                List.of(), Map.of(), playback, null, List.of(new FeedbackReportJson.Keyword(keyword, 1)),
                originals, List.of("这一条是整体概览。"));
    }

    static com.fasterxml.jackson.databind.JsonNode searchData(String html) throws Exception {
        var payload = java.util.regex.Pattern.compile("<script type='application/json' id='report-search'>(.*?)</script>",
                java.util.regex.Pattern.DOTALL).matcher(html);
        assertTrue(payload.find());
        return new ObjectMapper().readTree(payload.group(1));
    }
    private static com.fasterxml.jackson.databind.JsonNode unpack(String packed) throws Exception {
        String alphabet="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%()*+,-.:;=?@[]^_{|}";
        var bytes=java.nio.ByteBuffer.allocate((packed.length()-1)/5*4);
        for(int offset=1;offset<packed.length();offset+=5){
            long group=0;
            for(int n=0;n<5;n++)group=group*85+alphabet.indexOf(packed.charAt(offset+n));
            bytes.putInt((int)group);
        }
        try(var zip=new java.util.zip.GZIPInputStream(new java.io.ByteArrayInputStream(bytes.array(),0,bytes.position()-(packed.charAt(0)-'0')))){
            return new ObjectMapper().readTree(new String(zip.readAllBytes(),java.nio.charset.Charset.forName("GB18030")));
        }
    }

    @Test void displaysOnlyQueriedSourcesAndNamesUnreadVideo() {
        for(var source:Source.values()){
            boolean comments=source==Source.COMMENT;
            var report=new FeedbackReportJson("feedback-report-json-v1","观众反馈报告","",List.of(),List.of(),
                    Map.of("eligible_comments",comments?1:0,"eligible_danmaku",comments?0:1,
                            "raw_comments",comments?5:0,"raw_danmaku",comments?0:5,"raw_unique_audience",3),
                    null,Map.of("sources",List.of(source.name())),null,null,List.of(),Map.of(),null,null);
            String html=new String(report.html(),StandardCharsets.UTF_8);
            assertTrue(html.contains("5 条"+(comments?"评论":"弹幕")));
            assertTrue(html.contains("3 位观众留言"));
            assertFalse(html.contains("0 条"+(comments?"弹幕":"评论")));
            assertFalse(html.contains("0 条有效"+(comments?"弹幕":"评论")));
            assertTrue(html.contains("本次未读取"+(comments?"弹幕":"评论")+"与视频画面"));
            assertTrue(html.contains("<span class='byline-note'>按本次要求未读取视频画面，未附视频截图</span>"));
        }
    }

    @Test void dedicatedPictureCaptionsMixedCommentFramesAndAdaptiveFollowUpLayoutWork() {
        var sent = Instant.parse("2026-11-06T12:00:00Z");
        var commentRep = new FeedbackCompression.Representative("C:10", Source.COMMENT, "配方步骤看起来不难",
                "", null, 12L, 1, false, null, null, List.of(), sent);
        var danmakuNoTime = new FeedbackCompression.Representative("D:11", Source.DANMAKU, "看着好香",
                "", null, null, 1, false, null, null, List.of(), sent);
        var topics = List.of(
                new FeedbackReportJson.TopicView("T1", "调味步骤太实用", "观众都在收藏做法。", "下期补充具体比例",
                        3, 2, List.of(commentRep, danmakuNoTime), List.of(67000L, 80000L), null, "买账",
                        "针对「调味步骤」：感谢喜欢，配料表【请补充比例】！"),
                new FeedbackReportJson.TopicView("T2", "画面配图验证", "讨论画质细节。", "补拍暗光片段",
                        2, 0, List.of(commentRep), List.of(90000L)),
                new FeedbackReportJson.TopicView("T3", "续航反馈", "希望拍长时间续航。", "补测高规格录制", 1, 0, List.of(commentRep)),
                new FeedbackReportJson.TopicView("T4", "收音效果", "人声清晰度反馈。", "对比机内与外接麦克风", 1, 0, List.of(commentRep)),
                new FeedbackReportJson.TopicView("T5", "配件兼容性", "配件能否通用。", "整理兼容配件清单", 1, 0, List.of(commentRep))
        );
        var sampled = List.of(
                new VideoContent.Frame(67000L, "Zm9v"),
                new VideoContent.Frame(80000L, "Zm9v"),
                new VideoContent.Frame(90000L, "Zm9v"));
        var video = new FeedbackReportJson.VideoDetails(0, 120_000L, List.of(67000L, 80000L, 90000L),
                List.of(new VideoContent.Moment(66000L, "底部字幕为：巨下饭的肥牛抱蛋")), false, 5000);
        var report = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要", topics, List.of(),
                Map.of("eligible_comments", 8, "eligible_danmaku", 2, "topics", 5),
                null, Map.of("video_id", "1001"), sent, null, List.of(), Map.of(), null, video);

        var pictured = report.withPictures(sampled, Map.of());
        assertEquals(List.of(), pictured.corePictureTimes());
        assertEquals(67000L, pictured.topics().get(0).picture().atMs());
        assertEquals(90000L, pictured.topics().get(1).picture().atMs());
        assertEquals(2, pictured.finalPictures().size());
        assertEquals("肥牛抱蛋教程", pictured.withVideoTitle("肥牛抱蛋教程").videoTitle());

        var captioned = pictured.withPictureCaptions(Map.of(67000L, "锅中翻炒肥牛并标出有手就会字幕"));
        String html = new String(captioned.html(), StandardCharsets.UTF_8);
        assertTrue(html.contains("<strong class='ts-tag'>01:07</strong>锅中翻炒肥牛并标出有手就会字幕"));
        assertFalse(html.contains("邻近抽帧"));
        assertFalse(html.contains("巨下饭的肥牛抱蛋"));
        assertTrue(html.contains("class='action-grid is-stacked'"));
        assertFalse(html.contains("class='byline-note'"));

        var adviceOnlyTopics = List.of(
                new FeedbackReportJson.TopicView("T1", "单栏建议一", "观察一。", "建议一", 1, 0, List.of(commentRep)),
                new FeedbackReportJson.TopicView("T2", "单栏建议二", "观察二。", "建议二", 1, 0, List.of(commentRep)));
        var adviceOnlyReport = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要", adviceOnlyTopics, List.of(),
                Map.of("eligible_comments", 20, "eligible_danmaku", 0, "topics", 2),
                null, Map.of("video_id", "1001"), sent, null, List.of(), Map.of(), null, video);
        String adviceOnlyHtml = new String(adviceOnlyReport.html(), StandardCharsets.UTF_8);
        assertTrue(adviceOnlyHtml.contains("<h2 class='sec-title'>三、下期视频参考</h2>"));
        assertTrue(adviceOnlyHtml.contains("class='action-grid is-single'"));
        assertFalse(adviceOnlyHtml.contains("<h3 class='action-col-head"));
    }

    @Test void comparisonLockAndPlacementProtectAgainstMismatchedDanmakuPictures() {
        var sent = Instant.parse("2026-11-06T12:00:00Z");
        var video = new FeedbackReportJson.VideoDetails(0, 120_000L, List.of(17_000L, 22_864L, 31_000L, 56_000L),
                List.of(), false, 5000);
        // Guard 1a: selectedFrameMs empty, danmaku at 56s, but videoComparison cites single sampled 00:17 -> lock to 17_000L
        var t1Danmaku = new FeedbackCompression.Representative("D:21", Source.DANMAKU, "这比例记住了", "", 56_000L,
                3L, 1, false, null, null, List.of(), sent);
        var t1 = new FeedbackReportJson.TopicView("T1", "调味比例", "讨论料汁配方。", "", 0, 1, List.of(t1Danmaku),
                List.of(), null, "纠结", "", "", "00:17 字幕列出详细调料比例。");
        // Guard 1b: selectedFrameMs has [12_000, 22_864] and videoComparison cites 00:22 -> lock to 22_864L
        var t2 = new FeedbackReportJson.TopicView("T2", "裹粉环节", "讨论玉米淀粉。", "", 1, 0, List.of(),
                List.of(12_000L, 22_864L), null, "纠结", "", "", "00:22 字幕提示裹玉米淀粉。");
        var guardReport = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要",
                List.of(t1, t2), List.of(), Map.of("eligible_comments", 1, "eligible_danmaku", 1),
                null, Map.of("video_id", "730014"), sent, null, List.of(), Map.of(), null, video);
        assertEquals(List.of(), guardReport.corePictureTimes());
        assertEquals(List.of(), guardReport.corePictureCandidateTimes());
        var locked = guardReport.withPictures(
                List.of(new VideoContent.Frame(17_000L, "Zm9v"), new VideoContent.Frame(12_000L, "Zm9v"),
                        new VideoContent.Frame(22_864L, "Lzlq")),
                Map.of(56_000L, new VideoContent.Frame(56_000L, "LzlqLw==")));
        assertEquals(17_000L, locked.topics().get(0).picture().atMs());
        assertEquals(22_864L, locked.topics().get(1).picture().atMs());

        // Guard 2: picture at 00:56, multi-time videoComparison "00:17 与 00:31" does not match 00:56 -> moves to text col;
        // matching "00:56" and no-timestamp comparison stay inside media col under the picture.
        var multiMismatch = new FeedbackReportJson.TopicView("T1", "配料对照", "多处对照。", "", 1, 0, List.of(),
                List.of(56_000L), new VideoContent.Frame(56_000L, "Zm9v"), "纠结", "", "",
                "00:17 出现配料表，00:31 又补了一句。");
        var exactMatch = new FeedbackReportJson.TopicView("T2", "锅中画面", "画面对照。", "", 1, 0, List.of(),
                List.of(56_000L), new VideoContent.Frame(56_000L, "Zm9v"), "实操追问", "", "",
                "00:56 锅内正在翻拌豆腐。");
        var timeless = new FeedbackReportJson.TopicView("T3", "全景说明", "无时间戳对照。", "", 1, 0, List.of(),
                List.of(56_000L), new VideoContent.Frame(56_000L, "Zm9v"), "纠结", "", "",
                "全片未展示具体克数。");
        var htmlReport = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要",
                List.of(multiMismatch, exactMatch, timeless), List.of(), Map.of("eligible_comments", 3),
                null, Map.of("video_id", "730014"), sent, null, List.of(), Map.of(), null, video);
        String html = new String(htmlReport.html(), StandardCharsets.UTF_8);

        String a1 = html.substring(html.indexOf("<article id='topic-1'"), html.indexOf("<article id='topic-2'"));
        String a1Text = a1.substring(0, a1.indexOf("<aside class='cluster-media-col'>"));
        String a1Media = a1.substring(a1.indexOf("<aside class='cluster-media-col'>"));
        assertTrue(a1Text.contains("<div class='video-compare'><span class='video-compare-tag'>片中对照</span><p>00:17 出现配料表，00:31 又补了一句。</p></div>"));
        assertFalse(a1Media.contains("video-compare"));

        String a2 = html.substring(html.indexOf("<article id='topic-2'"), html.indexOf("<article id='topic-3'"));
        assertTrue(a2.substring(a2.indexOf("<aside class='cluster-media-col'>")).contains("00:56 锅内正在翻拌豆腐。"));
        String a3 = html.substring(html.indexOf("<article id='topic-3'"));
        assertTrue(a3.substring(a3.indexOf("<aside class='cluster-media-col'>")).contains("全片未展示具体克数。"));
    }

    @Test void danmakuMedianCandidateExpansionSupportsPickingDroppingAndBoundaryClamping() {
        var sent = Instant.parse("2026-11-06T12:00:00Z");
        long t1852 = 1_132_000L, t1856 = 1_136_000L, t1858 = 1_138_000L;
        var repsMedian = List.of(
                new FeedbackCompression.Representative("D:1", Source.DANMAKU, "前一句", "", t1858, 1L, 1, false, null, null, List.of(), sent),
                new FeedbackCompression.Representative("D:2", Source.DANMAKU, "中间这句最准", "", t1852, 2L, 1, false, null, null, List.of(), sent),
                new FeedbackCompression.Representative("D:3", Source.DANMAKU, "关键屏", "", t1856, 3L, 1, false, null, null, List.of(), sent));
        var topicMedian = new FeedbackReportJson.TopicView("T1", "参数屏热议", "观众讨论设置。", "", 0, 3, repsMedian);
        var topicStartEdge = new FeedbackReportJson.TopicView("T2", "开场画面", "开场反馈。", "", 0, 1,
                List.of(new FeedbackCompression.Representative("D:4", Source.DANMAKU, "开头", "", 500L, 1L, 1, false, null, null, List.of(), sent)));
        var video = new FeedbackReportJson.VideoDetails(0, 1_200_000L, List.of(), List.of(), false, 5000);
        var report = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要",
                List.of(topicMedian, topicStartEdge), List.of(), Map.of("eligible_danmaku", 4),
                null, Map.of("video_id", "730013"), sent, null, List.of(), Map.of(), null, video);

        assertEquals(List.of(t1856, 500L), report.corePictureTimes());
        assertEquals(List.of(1_133_000L, t1856, 1_138_000L, 500L, 2_500L), report.corePictureCandidateTimes());

        var exact = Map.of(
                1_133_000L, new VideoContent.Frame(1_133_000L, "Zm9v"),
                t1856, new VideoContent.Frame(t1856, "Zm9v"),
                1_138_000L, new VideoContent.Frame(1_138_000L, "Zm9v"),
                500L, new VideoContent.Frame(500L, "Zm9v"),
                2_500L, new VideoContent.Frame(2_500L, "Zm9v"));
        assertEquals(2, report.danmakuPictureCandidates(exact).size());

        var picked = report.withPictures(List.of(), exact, Map.of("T1", 1_133_000L), Set.of("T2"));
        assertEquals(1_133_000L, picked.topics().get(0).picture().atMs());
        assertNull(picked.topics().get(1).picture());
        String html = new String(picked.html(), StandardCharsets.UTF_8);
        String droppedSlice = html.substring(html.indexOf("<article id='topic-2'"));
        assertTrue(droppedSlice.contains("class='cluster-grid no-picture'"));

        // Fabricated picked timestamp outside candidates must be ignored and fall back to anchor
        var fabricated = report.withPictures(List.of(), exact, Map.of("T1", 999_999L), Set.of());
        assertEquals(t1856, fabricated.topics().get(0).picture().atMs());
    }

    @Test void polish7ItemsWordCloudBylinePeakSamplesEmptyFollowUpAndNaturalSummaryWork() throws Exception {
        var sent = Instant.parse("2026-11-08T10:00:00Z");
        var rows = new ArrayList<FeedbackReportJson.Original>();
        // Peak bucket 0 [0, 60000): 80x short spam A, 60x short spam B, 40x short spam C, plus 4 distinct substantive danmaku
        for (int i = 0; i < 80; i++) rows.add(new FeedbackReportJson.Original("冒泡", Source.DANMAKU, 10_000L + i * 10L, 0L, sent));
        for (int i = 0; i < 60; i++) rows.add(new FeedbackReportJson.Original("中", Source.DANMAKU, 15_000L + i * 10L, 0L, sent));
        for (int i = 0; i < 40; i++) rows.add(new FeedbackReportJson.Original("抽我", Source.DANMAKU, 20_000L + i * 10L, 0L, sent));
        for (int i = 0; i < 5; i++) rows.add(new FeedbackReportJson.Original("折痕在强光下挺明显", Source.DANMAKU, 25_000L + i * 10L, 2L, sent));
        for (int i = 0; i < 3; i++) rows.add(new FeedbackReportJson.Original("铰链阻尼听起来很清脆", Source.DANMAKU, 30_000L + i * 10L, 5L, sent));
        rows.add(new FeedbackReportJson.Original("外屏比例用起来比想象中顺手", Source.DANMAKU, 35_000L, 8L, sent));
        rows.add(new FeedbackReportJson.Original("如果单手握持会不会容易打滑", Source.DANMAKU, 40_000L, 4L, sent));
        // Add 3500 comments to trigger sampling compression and verify <= 256 KiB budget
        for (int i = 0; i < 3500; i++) {
            rows.add(new FeedbackReportJson.Original("评论样本内容编号" + i + "关于折叠铰链和屏幕折痕的讨论", Source.COMMENT, null, (long) (i % 50), sent, "观众" + i, false));
        }
        var rep = new FeedbackCompression.Representative("C:1", Source.COMMENT, "折痕在强光下挺明显，想知道用久了会不会加深。", "", null, 12L, 1, false, null, null, List.of(), sent, "测试观众", false);
        var topic = new FeedbackReportJson.TopicView("T1", "折痕与铰链手感", "机身折叠处折痕和铰链阻尼引发集中讨论。", "", 12, 190, List.of(rep));
        var trend = new FeedbackPlaybackTrend(0, 120_000L, 60_000L, List.of(190L, 2L), 0, true);
        var keywords = List.of(
                new FeedbackReportJson.Keyword("折痕", 120),
                new FeedbackReportJson.Keyword("铰链", 90),
                new FeedbackReportJson.Keyword("手感", 70),
                new FeedbackReportJson.Keyword("外屏", 30),
                new FeedbackReportJson.Keyword("比例", 15),
                new FeedbackReportJson.Keyword("续航", 5)
        );
        var summaryPoints = List.of(
                "大家整体对折叠设计挺买账，讨论焦点集中在强光下的折痕可见度和铰链手感。",
                "评论区更纠结长期耐用性，弹幕前段则夹杂大量低信息玩梗刷屏。",
                "本次未读取视频画面，阅读重点建议优先看下方真实体验评论。"
        );
        var fullReport = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要",
                List.of(topic), List.of(), Map.of("eligible_comments", 3500, "eligible_danmaku", 190, "raw_comments", 3500, "raw_danmaku", 190, "raw_unique_audience", 3000),
                null, Map.of("video_id", "730099", "sources", List.of("COMMENT", "DANMAKU")), sent, null, List.of(), Map.of(), trend, null, keywords, rows, summaryPoints)
                .withVideoMetadata("折叠屏体验测试", 120_000L, "测评君");

        byte[] fullBytes = fullReport.html();
        assertTrue(fullBytes.length <= com.tianmu.agent.runtime.store.ReportStore.MAX_REPORT_BYTES);
        String fullHtml = new String(fullBytes, StandardCharsets.UTF_8);

        // 1. Word cloud opacity variable --wc-op and CSS hover/selected preservation
        assertTrue(fullHtml.contains("--wc-op"));
        assertTrue(fullHtml.contains(".wc-node"));
        // 2. Hero byline CSS excludes .byline-note from dot separator
        assertTrue(fullHtml.contains(".hero-byline span + span:not(.byline-note)::before"));
        assertFalse(fullHtml.contains(".hero-byline span + span::before"));
        assertTrue(fullHtml.contains("<span class='byline-note'>"));
        // 3. Peak samples deduplication, low-info cap <= 2, substantive preserved, count badge JS/CSS present
        var search = searchData(fullHtml);
        var peak0 = search.path("peakSamples").path("0");
        assertEquals(6, peak0.size());
        var peakTexts = new ArrayList<String>();
        var peakCounts = new HashMap<String, Integer>();
        for (var node : peak0) {
            String text = node.path("text").asText();
            peakTexts.add(text);
            peakCounts.put(text, node.path("count").asInt());
        }
        assertEquals(6, new HashSet<>(peakTexts).size(), "Peak samples must be deduplicated");
        assertEquals(80, peakCounts.get("冒泡"));
        assertEquals(60, peakCounts.get("中"));
        assertFalse(peakCounts.containsKey("抽我"), "Low-info filler must be capped at 2 slots when substantive danmaku exist");
        assertEquals(5, peakCounts.get("折痕在强光下挺明显"));
        assertEquals(3, peakCounts.get("铰链阻尼听起来很清脆"));
        assertTrue(peakCounts.containsKey("外屏比例用起来比想象中顺手"));
        assertTrue(peakCounts.containsKey("如果单手握持会不会容易打滑"));
        assertTrue(fullHtml.contains("dm-count"));
        // Also verify waveExamples in sampled originals do not repeat the same filler text
        var compactSearch = new FeedbackReportSearch(fullReport);
        rows.forEach(compactSearch);
        int baseBudget = 800;
        String basePayload = null;
        while (baseBudget <= 8000 && (basePayload = compactSearch.payload(baseBudget, null, false, true)) == null) {
            baseBudget += 150;
        }
        assertNotNull(basePayload);
        String sampledPayload = compactSearch.payload(FeedbackReportSearch.utf8(basePayload) + 260, null, false, true);
        assertNotNull(sampledPayload);
        var sampledTree = new ObjectMapper().readTree(sampledPayload);
        var pool = unpack(sampledTree.path("packedOriginals").asText());
        assertTrue(pool.size() >= 7 && pool.size() < 100, "Tight budget should sample waveExamples without dumping raw duplicates: " + pool.size());
        var poolDanmakuTexts = new ArrayList<String>();
        for (var item : pool) {
            if ("DANMAKU".equals(item.get(1).asText())) poolDanmakuTexts.add(item.get(0).asText());
        }
        assertEquals(1, Collections.frequency(poolDanmakuTexts, "冒泡"));
        assertEquals(1, Collections.frequency(poolDanmakuTexts, "中"));
        // 4. Empty follow-up warm copy (full)
        assertTrue(fullHtml.contains("这期留言以玩梗、闲聊和看法交流为主，暂无需要专门回复或调整的事项。"));
        assertFalse(fullHtml.contains("本次暂无回复草稿或下期备忘。"));
        // 6. Natural overallSummary without mechanical comma bolding, while colon prefix bolding remains
        assertTrue(fullHtml.contains("<li>大家整体对折叠设计挺买账，讨论焦点集中在强光下的折痕可见度和铰链手感。</li>"));
        assertFalse(fullHtml.contains("<li><strong>大家整体对折叠设计挺买账</strong>"));

        var colonReport = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要",
                List.of(topic), List.of(), Map.of("eligible_comments", 12, "eligible_danmaku", 0),
                null, Map.of("video_id", "730099"), sent, null, List.of(), Map.of(), null, null, List.of(), List.of(),
                List.of("整体氛围：大家买账。"));
        String colonHtml = new String(colonReport.html(), StandardCharsets.UTF_8);
        assertTrue(colonHtml.contains("<li><strong>整体氛围：</strong>大家买账。</li>"));

        // Brief edition warm copy
        var briefReport = new FeedbackReportJson("feedback-report-json-v1", "观众反馈报告", "摘要",
                List.of(topic), List.of(), Map.of("eligible_comments", 5, "eligible_danmaku", 0),
                null, Map.of("video_id", "730099"), sent, null, List.of(), Map.of(), null, null, List.of(),
                List.of(new FeedbackReportJson.Original("就一句评论", Source.COMMENT, null, 1L, sent)), List.of("样本偏少。"));
        String briefHtml = new String(briefReport.html(), StandardCharsets.UTF_8);
        assertTrue(briefHtml.contains("这期有效留言不多，暂无需要专门调整的事项。"));
        assertFalse(briefHtml.contains("本次暂无明确的下期建议。"));

        Files.createDirectories(Path.of("target"));
        Files.writeString(Path.of("target/report-polish5-preview.html"), fullHtml, StandardCharsets.UTF_8);
        String outProp = System.getProperty("stage6a.output");
        if (outProp != null && !outProp.isBlank()) {
            Path outDir = Path.of(outProp);
            Files.createDirectories(outDir);
            Files.write(outDir.resolve("polish5-preview.html"), fullBytes);
            Files.writeString(outDir.resolve("polish5-brief-preview.html"), briefHtml, StandardCharsets.UTF_8);
        }
    }

    @Test void trailingCandidateMustNotBeClampedToAnUndecodableLastMillisecond() {
        var sent = Instant.EPOCH;
        var rep = new FeedbackCompression.Representative("D:1", Source.DANMAKU, "细节", "", 18_500L,
                1L, 1, false, null, null, List.of(), sent);
        var topic = new FeedbackReportJson.TopicView("T1", "近景", "讨论细节。", "", 0, 1, List.of(rep));
        var video = new FeedbackReportJson.VideoDetails(0, 20_000L, List.of(), List.of(), false, 5000);
        var report = new FeedbackReportJson("feedback-report-json-v1", "报告", "摘要", List.of(topic), List.of(),
                Map.of("eligible_danmaku", 1), null, Map.of("video_id", "21"), sent, null, List.of(), Map.of(), null, video);
        assertEquals(List.of(15_500L, 18_500L), report.corePictureCandidateTimes());
    }
}
