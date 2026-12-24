package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.*;
import com.tianmu.agent.core.AdaptivePolicy.*;
import com.tianmu.agent.runtime.spi.CompletionEvaluator;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class BoundDateTest {
    private final LocalDate date=LocalDate.of(2026,12,17);
    private final UUID id=UUID.randomUUID();
    private final AccessScope owner=new AccessScope("tenant","user",Set.of(1001L));
    private final Specification spec=new Specification("video.metric",
            Map.of("video_id",1001L,"metric","bullet_count","date",date.toString()), Map.of(),
            AnalysisContract.legacy("video.metric"));
    private final TurnScope scope=new TurnScope(TurnScope.Topic.CONTINUE,TurnScope.Resource.INHERITED,
            0,2,UUID.randomUUID(),false);
    private final PreparedRequest req=new PreparedRequest("那前天呢？","那前天呢？",Emotion.NEUTRAL,Set.of(),Set.of(),
            Intent.VIDEO_METRIC,spec,null,null,new DecisionRecord(Strategy.BOUND_TASK,"INHERITED_VIDEO_NEW_DATE",scope));
    private final PreparedTask task=new PreparedTask(id,req.query(),req.query(),date.plusDays(2),"Asia/Shanghai",
            owner,req,spec,Map.of(),Set.of("query_video_metrics"),Instant.now().plusSeconds(30),8);

    private CompletionEvaluator.Input input(Dynamic mode,UUID run,LocalDate day) {
        var data=new MetricData(1001L,day,"bullet_count",128L,"1","demo",Instant.EPOCH,"Asia/Shanghai",true,true);
        var evidence=new Evidence("e1",run,owner,data);
        var policy=new CallPolicy(Dynamic.OFF,Dynamic.OFF,Dynamic.OBSERVE,Dynamic.OFF,Reasoning.INHERIT,4096,0,mode);
        var call=new ToolCall("query_video_metrics",spec.conditions());
        var result=new ToolResult(call.name(),Map.of("value",128),"e1");
        return new CompletionEvaluator.Input(task,List.of(new ToolExchange(call,result)),Set.of(),null,null,
                StopReason.ANSWER,Map.of("e1",evidence),policy);
    }

    @Test void onlyFreshEvidenceCanSettleChangedDate() {
        var decision=MetricFollowUp.completion(input(Dynamic.ENFORCE,id,date)).orElseThrow();
        var answer=assertInstanceOf(CompletionEvaluator.Deliver.class,decision).draft();
        assertEquals(List.of("e1"),answer.evidenceIds());
        assertEquals("视频 1001 在 2026-12-17 的弹幕数为 128 条。（演示模拟数据）",answer.text());
        assertInstanceOf(CompletionEvaluator.Reject.class,MetricFollowUp.completion(
                input(Dynamic.ENFORCE,id,date.plusDays(1))).orElseThrow());
        assertInstanceOf(CompletionEvaluator.Reject.class,MetricFollowUp.completion(
                input(Dynamic.ENFORCE,UUID.randomUUID(),date)).orElseThrow());
    }

    @Test void observationAndMissingReceiptNeverDeliver() {
        assertTrue(MetricFollowUp.completion(input(Dynamic.OBSERVE,id,date)).isEmpty());
        var in=input(Dynamic.ENFORCE,id,date);
        assertTrue(MetricFollowUp.completion(new CompletionEvaluator.Input(task,List.of(),Set.of(),null,null,
                StopReason.ANSWER,in.evidence(),in.policy())).isEmpty());
    }
}
