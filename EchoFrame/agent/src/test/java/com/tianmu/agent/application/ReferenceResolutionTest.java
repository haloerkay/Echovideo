package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.TaskTypes.*;
import com.tianmu.agent.preparation.VideoDiscovery;
import com.tianmu.agent.runtime.spi.CompletionEvaluator;
import org.junit.jupiter.api.Test;
import java.util.*;
import java.time.*;
import static org.junit.jupiter.api.Assertions.*;

class ReferenceResolutionTest {
    @Test void priorReferencesPrecedeGeneralKnowledgeOrVideoDiscovery() {
        for(String text:List.of("再用更通俗的话解释刚才的概念，只写一句。","刚才的虚构片名是什么？只写片名。",
                "刚才查的是哪个视频，弹幕一共多少条？只复述上轮数据。","上轮弹幕数是多少？","那前天呢？"))
            assertTrue(ConversationFocus.continuation(text),text);
        assertTrue(VideoDiscovery.request("刚才查的是哪个视频，弹幕一共多少条？只复述上轮数据。",LocalDate.now()).isEmpty());
        assertTrue(VideoDiscovery.request("找一下我发布的风景视频",LocalDate.now()).isPresent());
        assertFalse(ConversationFocus.continuation("换个话题，解释刚才的概念"));
        for(String text:List.of("换个话题，上轮弹幕是多少？","刚才的视频1002弹幕有几条？","上轮弹幕数是多少，生成报告",
                "刚才的评论数是多少","查询视频1002昨天的弹幕数","上轮弹幕数是多少，今天呢？","重新查询上轮数据"))
            assertTrue(MetricReference.parse(text).isEmpty(),text);
    }

    private PreparedTask task(boolean report) {
        var spec=new Specification("resource.lookup",Map.of("selection_required",false,"report_reference_required",report),Map.of());
        return new PreparedTask(UUID.randomUUID(),"查询","查询",LocalDate.now(),"Asia/Shanghai",new AccessScope("a","b",Set.of()),
                new PreparationTypes.PreparedRequest("查询","查询",PreparationTypes.Emotion.UNKNOWN,Set.of()),spec,Map.of(),Set.of(),Instant.now(),5);
    }
    private ToolExchange page(boolean more,long next,String text) {
        return new ToolExchange(new ToolCall("read_history",Map.of()),new ToolResult("read_history",
                Map.of("more_available",more,"next_before",next,"messages",List.of(text)),null));
    }
    @Test void historyStopsOnExhaustionOrStallButPreservesProgressAndReportReading() {
        var empty=page(false,0,"没有目标");
        var first=page(true,11,"旧记录");
        var lookup=task(false);
        var context=new ModelContext("查询",lookup.businessDate(),lookup.scope(),Set.of(),List.of(first.result()),
                List.of(),2,false,"",lookup.preparation(),lookup,MemoryTypes.View.empty(),List.of(first),null);
        var guard=new BusinessTaskExecutionPolicy();
        assertTrue(guard.repeatedReadQuestion(context,first.call()).isPresent());
        assertTrue(guard.repeatedReadQuestion(context,new ToolCall("query_video_metrics",Map.of())).isEmpty());
        var policy=new BusinessCompletionEvaluator();
        var result=policy.evaluate(new CompletionEvaluator.Input(task(false),List.of(empty),Set.of()));
        assertInstanceOf(CompletionEvaluator.Clarify.class,result);
        assertTrue(ResourceSelection.exhausted(task(false),List.of(first)).isEmpty());
        assertTrue(ResourceSelection.exhausted(task(false),List.of(first,page(true,5,"更早"))).isEmpty());
        assertTrue(ResourceSelection.exhausted(task(false),List.of(first,first)).isPresent());
        assertTrue(ResourceSelection.exhausted(task(true),List.of(empty)).isEmpty());
        var link=page(false,0,"/api/agent/runs/"+UUID.randomUUID()+"/reports/rp_"+UUID.randomUUID());
        assertTrue(ResourceSelection.exhausted(task(false),List.of(link)).isEmpty());
        var receipt=new ToolExchange(new ToolCall("search_my_videos",Map.of()),new ToolResult("search_my_videos",Map.of(),"ev_1"));
        assertTrue(ResourceSelection.exhausted(task(false),List.of(receipt,empty)).isEmpty());
    }
}
