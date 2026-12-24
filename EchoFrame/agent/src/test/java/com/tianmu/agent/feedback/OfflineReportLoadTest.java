package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.DanmakuTypes;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.VideoContent;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.CancellationToken;
import com.tianmu.agent.runtime.store.ReportStore;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.LocalDateTime;
import java.util.*;
import java.util.stream.Collectors;
import java.util.stream.StreamSupport;

import static org.junit.jupiter.api.Assertions.*;

/** B10 reads a local input assembled from the approved CSVs and MP4. */
@EnabledIfSystemProperty(named="stage2a.output",matches=".+")
class OfflineReportLoadTest {
    @Test void e1B10RealSnapshotFitsWithAllFocusImages() throws Exception {
        var out=Path.of(System.getProperty("stage2a.output"));
        var json=new ObjectMapper().findAndRegisterModules();
        var input=json.readTree(out.resolve("b10-input.json").toFile());
        var metadata=input.path("metadata");
        var rows=json.readerForListOf(Unit.class).<List<Unit>>readValue(input.path("units"));
        long comments=rows.stream().filter(row->row.source()==Source.COMMENT).count();
        long danmaku=rows.stream().filter(row->row.source()==Source.DANMAKU).count();
        assertEquals(10858,comments);
        assertEquals(1558,danmaku);
        assertEquals(12416,rows.stream().map(Unit::id).distinct().count());
        int minimum=FeedbackCompressionProperties.defaults().minEffectiveChars();
        var eligible=rows.stream().filter(row->FeedbackTextQuality.exclusion(
                FeedbackTextQuality.normalized(row.text()),row.author(),minimum)==null).toList();
        long eligibleComments=eligible.stream().filter(row->row.source()==Source.COMMENT).count();
        long eligibleDanmaku=eligible.size()-eligibleComments;
        assertTrue(eligibleComments<comments && eligibleDanmaku<danmaku);
        long unique=rows.stream().map(Unit::userId).filter(id->!id.isBlank()).distinct().count();
        long duration=metadata.path("duration_ms").longValue(),videoId=metadata.path("video_id").longValue();
        var start=LocalDateTime.parse(metadata.path("start").asText());
        var end=LocalDateTime.parse(metadata.path("end").asText());
        var freeze=end.atZone(DanmakuTypes.ZONE).toInstant();
        var query=new DanmakuTypes.Query(videoId,start,end);
        var request=new Request(query,Set.of(Source.COMMENT,Source.DANMAKU),Grounding.VIDEO_GROUNDED,null,null,
                FeedbackCompression.RERANK_VERSION);
        var topicFrames=new ArrayList<VideoContent.Frame>();
        var peakFrames=new ArrayList<VideoContent.Frame>();
        var cards=new ArrayList<FeedbackReportJson.TopicView>();
        var byId=rows.stream().collect(Collectors.toMap(Unit::id,row->row));
        for(var topic:metadata.path("topics")){
            var frame=frame(topic.path("frame"));topicFrames.add(frame);
            var representatives=new ArrayList<FeedbackCompression.Representative>();
            for(var id:topic.path("quotes")){
                var row=Objects.requireNonNull(byId.get(id.asText()));
                representatives.add(new FeedbackCompression.Representative(row.id(),row.source(),row.text(),"",
                        row.playbackMs(),row.likeCount(),1,row.author(),null,null,List.of(),row.createdAt(),"",row.reply()));
            }
            assertFalse(representatives.isEmpty());
            String word=topic.path("keyword").asText();
            long count=eligible.stream().filter(row->row.source()==Source.COMMENT && row.text().contains(word)).count();
            assertTrue(count>0);
            cards.add(new FeedbackReportJson.TopicView("T"+topicFrames.size(),topic.path("title").asText(),
                    topic.path("observation").asText(),"",count,0,representatives,List.of(frame.atMs()),frame,
                    "","",topic.path("caption").asText()));
        }
        for(var peak:metadata.path("peak_frames"))peakFrames.add(frame(peak));
        var samples=java.util.stream.Stream.concat(topicFrames.stream(),peakFrames.stream()).map(VideoContent.Frame::atMs)
                .distinct().sorted().toList();
        var video=new VideoContent.Facts("video-content-v1",videoId,metadata.path("source_hash").asText(),0,duration,
                "视频包含折叠屏手机的实际使用和折叠测试。",List.of(),"","SAMPLED_FRAMES",samples,"local-fixture",freeze);
        var asset=new Asset(UUID.randomUUID(),UUID.randomUUID(),"offline","creator",request,
                new Snapshot("feedback-snapshot-v1",freeze,new Counts(comments,danmaku,0,0,unique),List.of(),
                        metadata.path("source_hash").asText()),List.of(),"local-fixture","stage2a",video);
        var positions=rows.stream().filter(row->row.source()==Source.DANMAKU).collect(
                Collectors.groupingBy(Unit::playbackMs,Collectors.counting()));
        var playback=FeedbackPlaybackTrend.buildCounts(asset,positions,0,danmaku);
        assertEquals(danmaku,playback.plotted());
        assertEquals(0,playback.omitted());
        assertEquals(peakFrames,FeedbackReportTimeline.frames(playback,peakFrames));
        var daily=rows.stream().collect(Collectors.groupingBy(row->row.createdAt().atZone(DanmakuTypes.ZONE).toLocalDate().toString(),Collectors.counting()));
        var visited=new java.util.concurrent.atomic.AtomicInteger();
        var keywords=FeedbackReportKeywords.count(sink->rows.forEach(row->{
            visited.incrementAndGet();
            sink.accept(row.text());
        }),new CallControl(Instant.now().plusSeconds(120),new CancellationToken()));
        assertEquals(12416,visited.get());
        assertEquals(20,keywords.size());
        var stats=Map.<String,Object>of("raw_comments",comments,"raw_danmaku",danmaku,"raw_unique_audience",unique,
                "eligible_comments",eligibleComments,"eligible_danmaku",eligibleDanmaku);
        var scope=Map.<String,Object>of("start",start.toString(),"end",end.toString(),"video_id",Long.toString(videoId),
                "sources",List.of("COMMENT","DANMAKU"),"grounding","VIDEO_GROUNDED");
        var details=new FeedbackReportJson.VideoDetails(0,duration,samples,List.of(),false,3000,peakFrames);
        var summary=List.of("这份离线样页展示铰链耐用性、应用布局与折叠测试三组公开讨论。");
        var report=new FeedbackReportJson("feedback-report-json-v1","观众反馈报告",summary.get(0),cards,List.of(),stats,
                video.summary(),scope,freeze,video.coverage(),List.of(),daily,playback,details,keywords,List.of(),summary)
                .withVideoMetadata(metadata.path("title").asText(),duration,metadata.path("creator").asText());
        byte[] page=FeedbackReportHtml.renderSnapshot(report,rows::forEach);
        assertTrue(page.length<=ReportStore.MAX_REPORT_BYTES);
        String html=new String(page,StandardCharsets.UTF_8);
        assertTrue(html.contains("12,416 条留言"));
        assertTrue(html.contains("10,858") && html.contains("1,558"));
        var payload=FeedbackEditorialLayoutTest.searchData(html);
        assertEquals(12416,payload.path("originalTotal").intValue());
        assertEquals(keywords,json.readerForListOf(FeedbackReportJson.Keyword.class).readValue(payload.path("keywords")));
        long embeddedDanmaku=StreamSupport.stream(payload.path("playback").path("counts").spliterator(),false)
                .mapToLong(JsonNode::longValue).sum();
        assertEquals(danmaku,embeddedDanmaku);
        assertEquals(3,topicFrames.stream().filter(frame->html.contains(frame.jpegBase64())).count(),
                "All focus photos must be present at their original export resolution");
        Files.write(out.resolve("e1-b10-ysjf-fold.html"),page);
        json.writerWithDefaultPrettyPrinter().writeValue(out.resolve("e1-b10-render.json").toFile(),Map.ofEntries(
                Map.entry("bytes",page.length),Map.entry("comments",comments),Map.entry("danmaku",danmaku),
                Map.entry("eligible_comments",eligibleComments),Map.entry("eligible_danmaku",eligibleDanmaku),
                Map.entry("timeline_count",embeddedDanmaku),Map.entry("keywords_input",visited.get()),
                Map.entry("keywords",keywords),Map.entry("focus_photos",topicFrames.size()),
                Map.entry("timeline_photos_input",peakFrames.size()),Map.entry("timeline_photos_embedded",payload.path("peakFrames").size())));
    }

    private static VideoContent.Frame frame(JsonNode node) throws Exception {
        return new VideoContent.Frame(node.path("at_ms").longValue(),
                Base64.getEncoder().encodeToString(Files.readAllBytes(Path.of(node.path("path").asText()))));
    }
}
