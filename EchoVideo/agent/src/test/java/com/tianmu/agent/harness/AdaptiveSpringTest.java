package com.tianmu.agent.harness;

import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.harness.trace.TraceSemantics;
import com.tianmu.agent.runtime.RequestOrchestrator;
import com.tianmu.agent.runtime.store.RunRepository;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.annotation.DirtiesContext;
import static org.junit.jupiter.api.Assertions.*;

@SpringBootTest(properties={
        "agent.preparation.routing-mode=ADAPTIVE", "agent.preparation.adaptive-percent=100",
        "agent.context.scope-mode=ENFORCE", "agent.context.projection-mode=SCOPED",
        "agent.policy-snapshot.enabled=true", "harness.trace.directory=./target/test-traces/adaptive"})
@DirtiesContext(classMode=DirtiesContext.ClassMode.AFTER_CLASS)
class AdaptiveSpringTest {
    @Autowired RunRepository repository;
    @Autowired RequestOrchestrator orchestrator;
    final AccessScope owner=new AccessScope("demo","alice",Set.of(1001L,1002L));

    @Test void explicitExclusionsDoNotCreateAReportOrSendTask() {
        for(String query:List.of("查一下视频1001昨天的弹幕数，不要生成报告也不要发弹幕。",
                "统计视频1001昨天的弹幕数量，不需要生成报告。","查询视频1001昨天的弹幕数，不要发送评论")) {
            var run=ask(query,null);
            assertEquals(Status.SUCCEEDED,run.snapshot().status(),run.snapshot().errorCode());
            assertEquals("video.metric",run.task().specification().type());
            assertEquals(query,run.preparedRequest().originalQuery());
            assertEquals(Strategy.BOUND_TASK,run.preparedRequest().decision().strategy());
            assertEquals(0,run.snapshot().preparationCalls());
            assertTrue(run.snapshot().answer().text().contains("128"));
            assertFalse(run.snapshot().answer().evidenceIds().isEmpty());
        }
    }
    @Test void metricStillUsesBusinessEvidenceAndIdempotentRun() {
        String key=UUID.randomUUID().toString();
        String query="查询视频1001昨天的弹幕数";
        var run=repository.create(query,owner,null,key,null).run();
        orchestrator.execute(run);
        assertEquals(Status.SUCCEEDED,run.snapshot().status(),run.snapshot().errorCode());
        assertEquals(0,run.snapshot().preparationCalls());
        assertEquals(Strategy.BOUND_TASK,run.preparedRequest().decision().strategy());
        assertTrue(run.snapshot().answer().text().contains("128"));
        assertFalse(run.snapshot().answer().evidenceIds().isEmpty());
        assertEquals("SNAPSHOT_V2",TraceSemantics.identity(run).get("policy.source"));
        var duplicate=repository.create(query,owner,null,key,null);
        assertFalse(duplicate.fresh());
        assertEquals(run.id,duplicate.run().id);
    }
    @Test void hardBlockerClarifiesWithoutBindingOrInference() {
        var run=repository.create("查询视频1001和视频1002昨天的弹幕数",owner,null,null,null).run();
        orchestrator.execute(run);
        assertEquals(Status.NEEDS_INPUT,run.snapshot().status(),run.snapshot().errorCode());
        assertEquals(Strategy.ASK,run.preparedRequest().decision().strategy());
        assertEquals(0,run.snapshot().totalModelCalls());
        assertNull(run.task());
    }
    @Test void demoCanRequestClarificationInsideTheLightCapabilityBoundary() {
        var run=repository.create("什么是长镜头？",owner,null,null,null).run();
        orchestrator.execute(run);
        assertEquals(Status.NEEDS_INPUT,run.snapshot().status(),run.snapshot().errorCode());
        assertEquals(1,run.snapshot().totalModelCalls());
        assertTrue(run.preparedRequest().light());
    }

    private static final String RECALL="刚才查的是哪个视频，弹幕一共多少条？只复述上轮数据。";
    private com.tianmu.agent.runtime.RunState ask(String message, UUID session) {
        var run=repository.create(message,owner,session,null,null).run();
        orchestrator.execute(run);
        return run;
    }

    @Test void repeatUsesFreshOwnedReceiptWithoutAnyModelOrToolLoop() {
        var initial=ask("查询视频1001昨天的弹幕数",null);
        var repeat=ask(RECALL,initial.sessionId);
        var snapshot=repeat.snapshot();
        assertEquals(Status.SUCCEEDED,snapshot.status(),snapshot.errorCode());
        assertEquals(Strategy.REUSE,snapshot.preparation().decision().strategy());
        assertEquals(initial.id,snapshot.preparation().decision().scope().anchorRunId());
        assertEquals(0,snapshot.totalModelCalls());
        assertEquals(0,snapshot.steps());
        assertTrue(repeat.execution().exchanges().isEmpty());
        assertTrue(snapshot.answer().text().contains("1001"));
        assertTrue(snapshot.answer().text().contains("128"));
        assertTrue(snapshot.answer().text().contains("模拟"));
        String source=initial.snapshot().answer().evidenceIds().get(0);
        String id=snapshot.answer().evidenceIds().get(0);
        assertNotEquals(source,id);
        assertEquals(source,snapshot.task().specification().provenance().get("source_evidence"));
        assertEquals(repeat.id,repeat.evidenceStore().get(id).runId());
        assertEquals(initial.evidenceStore().get(source).data(),repeat.evidenceStore().get(id).data());
        var again=ask("再说一遍刚才的结果",initial.sessionId);
        assertEquals(Status.SUCCEEDED,again.snapshot().status(),again.snapshot().errorCode());
        assertEquals(repeat.id,again.preparedRequest().decision().scope().anchorRunId());
        assertEquals(0,again.snapshot().totalModelCalls());
    }

    @Test void missingOrInterveningTurnCannotSupplyMetricFacts() {
        var initial=ask("查询视频1001昨天的弹幕数",null);
        var other=ask(RECALL,null);
        assertEquals(Status.NEEDS_INPUT,other.snapshot().status());
        assertEquals(0,other.snapshot().totalModelCalls());
        ask("你能做什么",initial.sessionId);
        var stale=ask(RECALL,initial.sessionId);
        assertEquals(Status.NEEDS_INPUT,stale.snapshot().status());
        assertTrue(stale.evidenceStore().isEmpty());
    }

    @Test void differentPageAndRevokedGrantCannotReuse() {
        var initial=ask("查询视频1001昨天的弹幕数",null);
        var page=repository.create(RECALL,owner,initial.sessionId,null,null,new com.tianmu.agent.core.RequestContext("1002")).run();
        orchestrator.execute(page);
        assertEquals(Status.NEEDS_INPUT,page.snapshot().status(),page.snapshot().errorCode());
        assertTrue(page.evidenceStore().isEmpty());
        var second=ask("查询视频1001昨天的弹幕数",null);
        var denied=repository.create(RECALL,new AccessScope("demo","alice",Set.of()),second.sessionId,null,null).run();
        orchestrator.execute(denied);
        assertNotEquals(Status.SUCCEEDED,denied.snapshot().status());
        assertTrue(denied.evidenceStore().isEmpty());
    }

    @Test void changingDateInheritsOnlyTheTargetAndChecksRange() {
        var initial=ask("查询视频1001昨天的弹幕数",null);
        var other=ask("那前天呢？",initial.sessionId);
        assertEquals(Strategy.BOUND_TASK,other.preparedRequest().decision().strategy());
        var metric=(com.tianmu.agent.core.TaskConditions.Metric)other.task().specification().typed();
        assertEquals(1001L,metric.videoId());
        assertEquals(other.businessDate.minusDays(2),metric.date());
        assertEquals(Status.SUCCEEDED,other.snapshot().status(),other.snapshot().errorCode());
        assertTrue(other.snapshot().modelCalls()>0);
        assertFalse(other.evidenceStore().isEmpty());
        assertTrue(other.evidenceStore().snapshot().values().stream().allMatch(e->metric.date().equals(e.data().date())));
        var second=ask("查询视频1001昨天的弹幕数",null);
        var invalid=ask("那今天呢？",second.sessionId);
        assertEquals(Status.NEEDS_INPUT,invalid.snapshot().status());
        assertEquals(0,invalid.snapshot().totalModelCalls());
    }
}
