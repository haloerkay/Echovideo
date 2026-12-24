package com.tianmu.agent.harness;

import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.runtime.*;
import com.tianmu.agent.runtime.control.CallControl;
import io.opentelemetry.api.common.AttributeKey;
import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.*;
import org.springframework.boot.context.properties.source.MapConfigurationPropertySource;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import static org.junit.jupiter.api.Assertions.*;

class ParallelPreparationEntryTest {
    @Test void capabilitySelectionSurvivesMergeAndTaskAssemblyWithThreeCallsOnly() {
        var catalog=new IntentCandidateCatalog(new com.tianmu.agent.skill.SkillCatalog(),new com.tianmu.agent.tool.ToolCatalog());
        try(var f=new HarnessLifecycleTest.Fixture();var preparation=new PreparationService((i,c)->Optional.empty(),new PreparationFlowTest.Model(){
            @Override public IntentRecognition recognizeIntent(Input input,CallControl control) {
                assertEquals(12,input.intentCandidates().size());
                return new IntentRecognition(Intent.KNOWLEDGE,"knowledge",List.of(),input.intentCandidates());
            }
        },policy(),f.harness)) {
            org.springframework.test.util.ReflectionTestUtils.setField(preparation,"intentCandidates",catalog);
            var run=new RunState(new AccessScope("demo","alice",Set.of(1001L)),"请解释一下视频构图");
            new RequestOrchestrator(preparation,com.tianmu.agent.application.AgentRuntimeFactory.create(context->{
                assertEquals("knowledge",context.preparation().recognition().primary());
                assertEquals("conversation",context.task().specification().type());return Decision.answer("构图说明",List.of());
            },f.tools,f.harness),f.harness).execute(run);
            assertEquals(Status.SUCCEEDED,run.snapshot().status());assertEquals(3,run.snapshot().preparationCalls());
            for(String name:List.of("agent.prepare.intent","agent.prepare.merge")) {
                var span=f.recording.spans.stream().filter(s->s.getName().equals(name)).findFirst().orElseThrow();
                assertEquals("knowledge",span.getAttributes().get(AttributeKey.stringKey("preparation.intent_primary")));
                assertEquals(12,span.getAttributes().get(AttributeKey.stringArrayKey("preparation.intent_candidates")).size());
            }
        }
    }
    private PreparationPolicy policy() {
        return new Binder(new MapConfigurationPropertySource(Map.of("agent.preparation.faq-timeout","300ms")))
                .bind("agent.preparation",Bindable.of(PreparationPolicy.class)).get();
    }
    @Test void modelFirstEntryRunsAllThreeBranchesOnTheSameSnapshotBeforeAnyLoopTurn() {
        var policy = policy();
        assertFalse(policy.deterministicRouting());
        assertFalse(policy.aiFirst());
        assertTrue(policy.emotionEnabled());
        assertTrue(policy.reportRuleRouting());
        var barrier=new CyclicBarrier(3); var inputs=new ConcurrentLinkedQueue<Input>();
        try(var f=new HarnessLifecycleTest.Fixture();var preparation=new PreparationService((i,c)->Optional.empty(),new PreparationFlowTest.Model(){
            void meet(Input input){inputs.add(input);try{barrier.await(2,TimeUnit.SECONDS);}catch(Exception e){throw new IllegalStateException(e);}}
            public Intent intent(Input i,CallControl c){meet(i);return Intent.VIDEO_METRIC;}
            public Emotion emotion(Input i,CallControl c){meet(i);return Emotion.NEGATIVE;}
            @Override public Understanding clarification(Input input, Specification taskCandidate, boolean requiresClarification, CallControl control) {
                assertEquals("video.metric", taskCandidate.type());
                assertEquals(1001L, ((Number) taskCandidate.conditions().get("video_id")).longValue());
                assertFalse(requiresClarification);
                meet(input);
                return accepted(input, input.query());
            }
        },policy,f.harness,List.of(new MetricQueryReadiness()))) {
            var run=new RunState(new AccessScope("demo","alice",Set.of(1001L)),"查询视频1001昨天的弹幕数");
            var called=new AtomicInteger();
            new RequestOrchestrator(preparation,com.tianmu.agent.application.AgentRuntimeFactory.create(context->{
                called.incrementAndGet();assertEquals(3,inputs.size());assertEquals(Emotion.NEGATIVE,context.preparation().emotion());
                assertNotNull(context.task());return Decision.clarify("下一步？");
            },f.tools,f.harness),f.harness).execute(run);
            assertEquals(1,called.get());assertEquals(3,run.snapshot().preparationCalls());assertEquals(Route.HARNESS,run.snapshot().route());
            Input first=inputs.peek();assertTrue(inputs.stream().allMatch(i->i==first));
            var merge=f.recording.spans.stream().filter(s->s.getName().equals("agent.prepare.merge")).findFirst().orElseThrow();
            for(String stage:List.of("intent","emotion","clarification")) {
                var span=f.recording.spans.stream().filter(s->s.getName().equals("agent.prepare."+stage)).findFirst().orElseThrow();
                assertEquals("MODEL",span.getAttributes().get(AttributeKey.stringKey("node.type")));
                assertEquals(merge.getParentSpanId(),span.getParentSpanId());
                assertTrue(span.getEndEpochNanos()<=merge.getEndEpochNanos(),"The merge span must cover waiting for every completed branch");
            }
        }
    }
    @Test void preparationClarificationUsesRegisteredToolHooksAndNeverAssemblesATask() {
        var toolCalls=new AtomicInteger();
        var hook=HarnessLifecycleTest.hook("record-clarification",0,com.tianmu.agent.harness.hook.AgentHook.Mode.OBSERVER,
                Set.of(com.tianmu.agent.harness.hook.HookPoint.PRE_TOOL),event->toolCalls.incrementAndGet());
        try(var f=new HarnessLifecycleTest.Fixture(hook);var preparation=new PreparationService((i,c)->Optional.empty(),new PreparationFlowTest.Model(){
            public Understanding understand(Input i,CallControl c){return Understanding.clarify("你想分析哪个视频？");}
        },policy(),f.harness)) {
            var run=f.run();new RequestOrchestrator(preparation,com.tianmu.agent.application.AgentRuntimeFactory.create(c->{fail("Loop must not start");return null;},f.tools,f.harness),f.harness).execute(run);
            assertEquals(Status.NEEDS_INPUT,run.snapshot().status());assertEquals(0,run.snapshot().steps());assertNull(run.task());
            assertEquals(1,toolCalls.get());assertEquals(0,f.queries.get());assertTrue(run.execution().activeSkills().isEmpty());
            assertEquals("ask_clarification",run.execution().exchanges().get(0).call().name());
            assertEquals("你想分析哪个视频？",run.snapshot().clarification());
            assertTrue(f.recording.spans.stream().anyMatch(s->s.getName().equals("agent.tool")
                    && "ask_clarification".equals(s.getAttributes().get(AttributeKey.stringKey("tool.name")))));
        }
    }
    @Test void missingConditionsStillRunThreeRecognizersAndHostValidationWins() {
        try(var f=new HarnessLifecycleTest.Fixture();var preparation=new PreparationService((i,c)->Optional.empty(),new PreparationFlowTest.Model(){
            public Intent intent(Input i,CallControl c){return Intent.VIDEO_METRIC;}
            public Understanding understand(Input i,CallControl c){return Understanding.proceed(Map.of(),i.query());}
        },policy(),f.harness,List.of(i->Optional.of(new Clarification(true,"请补充查询日期。"))))) {
            var run=f.run();new RequestOrchestrator(preparation,com.tianmu.agent.application.AgentRuntimeFactory.create(c->{fail("Loop must not start");return null;},f.tools,f.harness),f.harness).execute(run);
            assertEquals(3,run.snapshot().preparationCalls());assertEquals("请补充查询日期。",run.snapshot().clarification());
            assertEquals(Status.NEEDS_INPUT,run.snapshot().status());assertNull(run.task());
        }
    }
    @Test void transientEmotionProviderFailureDoesNotTurnAValidRequestIntoTaskFailure() {
        try(var f=new HarnessLifecycleTest.Fixture();var preparation=new PreparationService((i,c)->Optional.empty(),new PreparationFlowTest.Model(){
            public Emotion emotion(Input i,CallControl c){throw new com.tianmu.agent.core.AgentException("MODEL_UNAVAILABLE","temporary outage");}
        },policy(),f.harness)) {
            var run=f.run();new RequestOrchestrator(preparation,com.tianmu.agent.application.AgentRuntimeFactory.create(c->{
                assertEquals(Emotion.UNKNOWN,c.preparation().emotion());return Decision.clarify("下一步？");
            },f.tools,f.harness),f.harness).execute(run);
            assertEquals(Route.HARNESS,run.snapshot().route());assertEquals(Status.NEEDS_INPUT,run.snapshot().status());
            assertTrue(run.preparedRequest().degradedStages().contains("emotion"));assertNull(run.snapshot().errorCode());
        }
    }
    @Test void selectionRequiredVideoLookupEntersHarnessWithoutAskingForLinkOrPaidCalls() {
        var f18Query = "我那期测苹果折叠屏的视频，最近一周评论区都在吐槽啥？不要看画面，帮我出个复盘报告。";
        var model = org.mockito.Mockito.mock(PreparationModelPort.class);
        var rulePolicy = policy();
        assertTrue(rulePolicy.reportRuleRouting());
        try (var f = new HarnessLifecycleTest.Fixture(); var preparation = new PreparationService((i, c) -> Optional.empty(),
                model, rulePolicy, f.harness)) {
            org.springframework.test.util.ReflectionTestUtils.setField(preparation, "contextResolver",
                    new com.tianmu.agent.application.PreparationContextResolver(null, (q, owner, control) ->
                            new com.tianmu.agent.query.VideoSearchPort.Page(List.of(), 0, false)));
            var run = new RunState(new AccessScope("demo", "101", Set.of(732001L, 732003L, 732005L)), f18Query);
            f.harness.start(run);
            var prepared = preparation.prepare(run, f18Query);
            assertEquals(Route.HARNESS, prepared.route());
            assertNull(prepared.clarification());
            assertEquals(0, run.snapshot().preparationCalls());
            assertEquals("resource.lookup", prepared.request().specification().type());
            assertEquals(Boolean.TRUE, prepared.request().specification().conditions().get("selection_required"));
            assertEquals(Boolean.TRUE, prepared.request().specification().conditions().get("semantic_video_lookup"));
            org.mockito.Mockito.verifyNoInteractions(model);
            run.cancel();
        }
    }
    @Test void selectionRequiredIsNotBlockedByUnderstandingMissingFieldsWhenRuleRoutingDisabled() {
        var f18Query = "我那期测苹果折叠屏的视频，最近一周评论区都在吐槽啥？不要看画面，帮我出个复盘报告。";
        var bound = policy();
        var disabledRulePolicy = new PreparationPolicy(bound.faqTimeout(), bound.understandingTimeout(),
                bound.emotionTimeout(), bound.intentTimeout(), false, false, false);
        try (var f = new HarnessLifecycleTest.Fixture(); var preparation = new PreparationService((i, c) -> Optional.empty(),
                new PreparationFlowTest.Model() {
                    @Override public Understanding clarification(Input i, Specification taskCandidate, boolean requiresClarification, CallControl c) {
                        return new Understanding(true, "请提供视频链接或视频 ID", Map.of(), null,
                                ClarificationIssue.MISSING_FIELDS, List.of("video_id"));
                    }
                    @Override public IntentRecognition recognizeIntent(Input i, CallControl c) {
                        return new IntentRecognition(Intent.DANMAKU_REPORT, "video-discovery", List.of(), i.intentCandidates());
                    }
                }, disabledRulePolicy, f.harness)) {
            org.springframework.test.util.ReflectionTestUtils.setField(preparation, "contextResolver",
                    new com.tianmu.agent.application.PreparationContextResolver(null, (q, owner, control) ->
                            new com.tianmu.agent.query.VideoSearchPort.Page(List.of(), 0, false)));
            var run = new RunState(new AccessScope("demo", "101", Set.of(732001L, 732003L, 732005L)), f18Query);
            f.harness.start(run);
            var prepared = preparation.prepare(run, f18Query);
            assertEquals(Route.HARNESS, prepared.route());
            assertNull(prepared.clarification());
            assertEquals("resource.lookup", prepared.request().specification().type());
            assertEquals(Boolean.TRUE, prepared.request().specification().conditions().get("selection_required"));
            run.cancel();
        }
    }
    @Test void f19ContradictoryVisualRequestClarifiesAtZeroCostWithoutReportWord() {
        var f19Query = "《如果龙真实存在——AI还原9大文明的巨兽形象》最近7天只要评论和弹幕，绝对不要看视频画面；另外顺便告诉我片尾那个橙色形象到底长什么样？";
        var model = org.mockito.Mockito.mock(PreparationModelPort.class);
        try (var f = new HarnessLifecycleTest.Fixture(); var preparation = new PreparationService((i, c) -> Optional.empty(),
                model, policy(), f.harness)) {
            org.springframework.test.util.ReflectionTestUtils.setField(preparation, "contextResolver",
                    new com.tianmu.agent.application.PreparationContextResolver(
                            (videoId, owner) -> new com.tianmu.agent.query.VideoPagePort.Page(
                                    Long.toString(videoId), "如果龙真实存在——AI还原9大文明的巨兽形象", 49_000L, null, "tester"),
                            (q, owner, control) -> new com.tianmu.agent.query.VideoSearchPort.Page(List.of(
                                    new com.tianmu.agent.query.VideoSearchPort.Candidate("732009", "如果龙真实存在——AI还原9大文明的巨兽形象", 49_000L, java.time.Instant.EPOCH)), 0, false)));
            var run = new RunState(new AccessScope("demo", "103", Set.of(732009L)), f19Query);
            f.harness.start(run);
            var prepared = preparation.prepare(run, f19Query);
            assertEquals(Route.CLARIFY, prepared.route());
            assertEquals(0, run.snapshot().preparationCalls());
            assertNotNull(prepared.clarification());
            assertTrue(prepared.clarification().contains("不要看") || prepared.clarification().contains("矛盾") || prepared.clarification().contains("冲突"));
            org.mockito.Mockito.verifyNoInteractions(model);
            run.cancel();
        }
    }
}
