package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.DanmakuTypes;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.CancellationToken;
import com.tianmu.agent.runtime.store.ReportStore;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.*;
import java.util.*;
import java.util.stream.Collectors;

import static org.junit.jupiter.api.Assertions.*;

@EnabledIfSystemProperty(named="stage6a.output",matches=".+")
class Stage6aReportLoadTest {
    private static final ObjectMapper JSON=new ObjectMapper().findAndRegisterModules();

    @ParameterizedTest(name="{0} {1} 条")
    @CsvSource({"b55,5270","b56,1098","b57,6","b58,149"})
    void realFrozenRowsFitProductionHtml(String id,int total) throws Exception {
        var output=Path.of(System.getProperty("stage6a.output"));
        var input=JSON.readTree(output.resolve(id+"-input.json").toFile());
        List<Unit> rows=JSON.readerForListOf(Unit.class).readValue(input.path("units"));
        long comments=rows.stream().filter(row -> row.source()==Source.COMMENT).count();
        long danmaku=rows.size()-comments;
        assertEquals(input.path("comments").asLong(),comments);
        assertEquals(input.path("danmaku").asLong(),danmaku);
        assertEquals(total,rows.stream().map(Unit::id).distinct().count());
        var start=LocalDateTime.parse(input.path("start").asText());
        var end=LocalDateTime.parse(input.path("end").asText());
        long video=735000+Integer.parseInt(id.substring(1));
        var sources=Set.of(Source.COMMENT,Source.DANMAKU);
        var query=new DanmakuTypes.Query(video,start,end);
        var now=end.atZone(DanmakuTypes.ZONE).toInstant();
        assertTrue(rows.stream().allMatch(row -> !row.createdAt().isBefore(start.atZone(DanmakuTypes.ZONE).toInstant())
                && row.createdAt().isBefore(now)));
        var control=new CallControl(Instant.now().plusSeconds(90),new CancellationToken());
        var eligible=rows.stream().filter(row -> FeedbackTextQuality.exclusion(FeedbackTextQuality.normalized(row.text()),
                false,FeedbackCompressionProperties.defaults().minEffectiveChars())==null).toList();
        long eligibleComments=eligible.stream().filter(row -> row.source()==Source.COMMENT).count();
        var asset=new Asset(UUID.randomUUID(),UUID.randomUUID(),"offline","fixture",
                new Request(query,sources,Grounding.FEEDBACK_ONLY,null,null,FeedbackCompression.RERANK_VERSION),
                new Snapshot("feedback-snapshot-v1",now,new Counts(comments,danmaku,0,0,
                        rows.stream().map(Unit::userId).distinct().count()),List.of(),"c".repeat(64)),
                List.of(),"fixture","stage6a",null);
        var byDay=rows.stream().collect(Collectors.groupingBy(row -> row.createdAt().atZone(DanmakuTypes.ZONE)
                .toLocalDate().toString(),Collectors.counting()));
        var positions=rows.stream().filter(row -> row.source()==Source.DANMAKU)
                .collect(Collectors.groupingBy(Unit::playbackMs,Collectors.counting()));
        var trend=FeedbackPlaybackTrend.buildCounts(asset,positions,0,danmaku);
        assertEquals(danmaku,trend.plotted());
        var keywords=FeedbackReportKeywords.count(sink -> rows.forEach(row -> sink.accept(row.text())),control);
        String keyword=input.path("keyword").asText();
        var matched=eligible.stream().filter(row -> row.text().contains(keyword)).toList();
        List<FeedbackReportJson.TopicView> topics=List.of();
        if (total>=10) {
            assertFalse(matched.isEmpty(),keyword);
            var reps=matched.stream().limit(3).map(row -> new FeedbackCompression.Representative(row.id(),row.source(),
                    row.text(),"",row.playbackMs(),row.likeCount(),1,false,null,null,List.of(),row.createdAt(),
                    row.authorNickname(),row.reply())).toList();
            long commentMentions=matched.stream().filter(row -> row.source()==Source.COMMENT).count();
            topics=List.of(new FeedbackReportJson.TopicView("T1","含「"+keyword+"」的反馈",
                    "这张卡用于检查原话、时间和来源在页面里的呈现。","",commentMentions,matched.size()-commentMentions,reps));
        } else {
            assertTrue(eligible.size()>0 && eligible.size()<10);
        }
        var method=Map.<String,Object>of("raw_comments",comments,"raw_danmaku",danmaku,
                "eligible_comments",eligibleComments,"eligible_danmaku",eligible.size()-eligibleComments,
                "raw_unique_audience",asset.snapshot().counts().uniqueAudience());
        var scope=Map.<String,Object>of("video_id",Long.toString(video),"start",start.toString(),"end",end.toString(),
                "sources",List.of("COMMENT","DANMAKU"),"grounding","FEEDBACK_ONLY");
        var report=new FeedbackReportJson("feedback-report-json-v1","观众反馈报告","本机固定样例",topics,List.of(),
                method,null,scope,now,null,List.of(),byDay,trend,null,keywords,List.of())
                .withVideoMetadata(input.path("title").asText(),input.path("duration").asLong(),input.path("creator").asText());
        byte[] bytes=FeedbackReportHtml.renderSnapshot(report,rows::forEach);
        assertTrue(bytes.length<=ReportStore.MAX_REPORT_BYTES);
        String html=new String(bytes,StandardCharsets.UTF_8);
        assertEquals(total<10,html.contains("data-report-edition='brief'"));
        assertEquals(total,FeedbackEditorialLayoutTest.searchData(html).path("originalTotal").asInt());
        Files.write(output.resolve(id+"-"+input.path("video").asText()+".html"),bytes);
        System.out.println("STAGE6A "+id.toUpperCase(Locale.ROOT)+" "+total+" 条，HTML "+bytes.length+" 字节");
    }
}

