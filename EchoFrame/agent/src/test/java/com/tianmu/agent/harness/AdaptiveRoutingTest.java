package com.tianmu.agent.harness;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.application.*;
import com.tianmu.agent.config.*;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AdaptivePolicy.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.model.*;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.runtime.*;
import com.tianmu.agent.runtime.control.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.junit.jupiter.api.Assertions.*;

class AdaptiveRoutingTest {
    private final ObjectMapper json=new ObjectMapper().findAndRegisterModules();
    private final String question="请用一句话解释电影中的长镜头，控制在40字以内。";
    private final AccessScope owner=new AccessScope("demo","alice",Set.of(1001L,1002L));
    private record Sample(int prep,int total,int bytes,int tools,String answer) {}
    private PreparationPolicy settings(Routing mode,int percent) {
        var timeout=Duration.ofSeconds(4);
        return new PreparationPolicy(timeout,timeout,timeout,timeout,false,true,mode,percent,false);
    }
    private ExecutionPolicyFactory factory(PreparationPolicy prep,TaskAssembler assembler,PreparationModelPort model) {
        var context=prep.routingMode()==Routing.LEGACY ? ContextPolicy.defaults() :
                new ContextPolicy(98304,16384,4,8192,true,Scope.ENFORCE,Projection.SCOPED,Window.OBSERVE,0,512);
        return new ExecutionPolicyFactory(new PolicySnapshotProperties(true),LoopPolicy.defaults(),context,prep,
                com.tianmu.agent.feedback.FeedbackPolicy.defaults(),assembler,model);
    }

    private Sample execute(Routing mode,String input) throws Exception {
        try(var f=new HarnessLifecycleTest.Fixture()) {
            var small=new PreparationFlowTest.Model();
            var config=settings(mode,100);
            var prompts=new com.tianmu.agent.prompt.PromptCatalog();
            var assembler=new TaskAssembler(new com.tianmu.agent.skill.SkillCatalog(),prompts,new com.tianmu.agent.tool.ToolCatalog());
            var run=new RunState(owner,input);
            var policy=factory(config,assembler,small).capture(run.createdAt,null,run.sessionId);
            run.initializePolicy(policy);
            AtomicReference<ModelContext> seen=new AtomicReference<>();
            ModelPort model=c->{seen.set(c);return Decision.answer("长镜头是一次连续拍摄、持续较长时间的镜头。",List.of());};
            try(var prep=new PreparationService((i,c)->Optional.empty(),small,config,f.harness,List.of(new MetricQueryReadiness()))) {
                new RequestOrchestrator(prep,AgentRuntimeFactory.create(model,f.tools,f.harness),f.harness,
                        new DeliveryService(f.harness),assembler).execute(run);
            }
            var snapshot=run.snapshot();
            assertEquals(Status.SUCCEEDED,snapshot.status(),snapshot.errorCode());
            assertEquals("conversation",run.task().specification().type());
            assertEquals(1,snapshot.modelCalls());
            var context=seen.get();
            if(mode==Routing.ADAPTIVE) {
                assertTrue(context.preparation().light());
                assertEquals(List.of("ask_clarification"),context.availableTools().stream().map(ToolDefinition::name).toList());
                assertTrue(context.capabilities().skills().isEmpty());
                assertFalse(context.instructions().parallelToolCalls());
            }
            var messages=new HarnessContextBuilder(json,ContextPolicy.defaults()).build(
                    prompts.text("harness.system"),context,"",policy.context().projectionVersion());
            int bytes=json.writeValueAsBytes(messages).length;
            var restored=json.readValue(json.writeValueAsBytes(snapshot),Snapshot.class);
            restored.executionPolicy().verify();
            assertEquals(run.task().preparation().decision(),restored.task().preparation().decision());
            return new Sample(snapshot.preparationCalls(),snapshot.totalModelCalls(),bytes,context.availableTools().size(),snapshot.answer().text());
        }
    }

    @Test void shadowPinsTheRemotePlannerRevision() {
        var timeout=Duration.ofSeconds(4);
        var policy=new PreparationPolicy(timeout,timeout,timeout,timeout,false,false,true,
                PreparationPolicy.Mode.AI_FIRST,true,Routing.SHADOW,0,false,Recognition.COMPAT,0,false,false,100);
        var model=new PreparationFlowTest.Model() {
            @Override public String revision(String projection,boolean aiFirst) {
                return aiFirst ? "planner-pinned" : "split";
            }
        };
        var assembler=new TaskAssembler(new com.tianmu.agent.skill.SkillCatalog(),
                new com.tianmu.agent.prompt.PromptCatalog(),new com.tianmu.agent.tool.ToolCatalog());
        var snapshot=factory(policy,assembler,model).capture(Instant.now(),null,UUID.randomUUID());
        snapshot.verify();
        assertEquals("planner-pinned",snapshot.model().preparationRevision());
    }

    @Test void realHarnessWithScriptedModelsMeasuresBothPaths() throws Exception {
        var before=execute(Routing.LEGACY,question);
        var shadow=execute(Routing.SHADOW,question);
        var after=execute(Routing.ADAPTIVE,question);
        System.out.println("ROUTING_COMPARISON legacy="+before+" shadow="+shadow+" adaptive="+after);
        assertEquals(3,before.prep());assertEquals(4,before.total());
        assertEquals(before.total(),shadow.total());
        assertEquals(0,after.prep());assertEquals(1,after.total());
        assertEquals(before.answer(),after.answer());assertTrue(after.bytes()<before.bytes());
    }

    @ParameterizedTest
    @ValueSource(strings={"什么是长镜头？","解释一下构图","什么是蒙太奇","景深是什么意思","用一句话解释运镜",
            "请介绍一下分镜","特写是什么","什么是帧率","科普一下焦距","请解释一下电影中的跳切。"})
    void knowledge(String text) throws Exception {
        assertEquals(1,execute(Routing.ADAPTIVE,text).total());
    }
    @ParameterizedTest
    @ValueSource(strings={"解释一下这里的长镜头","这个视频用了多少个长镜头","解释一下我的视频怎么改善",
            "什么是长镜头，再生成报告","我的视频构图怎么样","解释一下当前片段","再解释一下","只看评论，日期不变",
            "请查一下视频1001的评论","什么是长镜头，和上一个比较","我是谁","换个话题，解释这里",
            "把这个记住","再详细一点","我上次看了什么","查询视频1001昨天和昨天的弹幕数","查询视频1001昨天的弹幕数并分析评论"})
    void referencesAndMixedIntentsRetainRecognition(String text) {
        var scope=PreparationContextResolver.scope(text,2,MemoryTypes.View.empty(),null,false);
        var facts=new PreparationPlanner.RoutingFacts(text,text,"unclassified",scope,new MetricQueryReadiness()
                .assess(new Input(text,LocalDate.now(),owner,MemoryTypes.View.empty())),false);
        assertEquals(Strategy.RECOGNIZE,new PreparationPlanner().plan(facts).strategy());
    }

    @ParameterizedTest
    @ValueSource(strings={"查询视频1001昨天的弹幕数","统计视频1002昨天弹幕数量","查一下视频1001昨天的弹幕数",
            "查询视频1001和视频1002昨天的弹幕数","查询视频1001昨天和2025-01-01的弹幕数",
            "查询视频1001昨天和2025-06-01的弹幕数","查询视频1001和视频1002昨天弹幕数量","统计视频1001昨天和2025-03-01的弹幕数"})
    void metricAndHardBlockers(String text) {
        var config=settings(Routing.ADAPTIVE,100);
        var model=new PreparationFlowTest.Model();
        var run=new RunState(owner,text);
        run.initializePolicy(factory(config,null,model).capture(run.createdAt,null));
        try(var f=new HarnessLifecycleTest.Fixture();var prep=new PreparationService((i,c)->Optional.empty(),
                model,config,f.harness,List.of(new MetricQueryReadiness()))) {
            f.harness.start(run);
            var result=prep.prepare(run,text);
            assertEquals(0,run.snapshot().preparationCalls());
            boolean blocked=text.contains("和");
            assertEquals(blocked?Route.CLARIFY:Route.HARNESS,result.route());
            assertEquals(blocked?Strategy.ASK:Strategy.BOUND_TASK,result.request().decision().strategy());
            if(!blocked)assertEquals("video.metric",result.request().specification().type());
            run.cancel();
        }
    }

    @ParameterizedTest
    @ValueSource(strings={"不要查询视频1001昨天的弹幕数，不要生成报告","查询视频1001昨天的弹幕数，不要生成报告，分析评论",
            "查询视频1001昨天的弹幕数，不要不生成报告","查询视频1001昨天的弹幕数，不要生成报告也要发弹幕",
            "查询视频1001昨天的弹幕数，不要读取弹幕","查询视频1001昨天的弹幕数，生成报告"})
    void mixedGoalsAndNegatedMetricNeverTakeTheFastPath(String text) {
        var scope=PreparationContextResolver.scope(text,1,MemoryTypes.View.empty(),null,false);
        var ready=new QueryReadinessPolicy.Readiness(QueryReadinessPolicy.State.APPLIES_READY,"CHECKED",Optional.empty());
        var plan=new PreparationPlanner().plan(new PreparationPlanner.RoutingFacts(text,text,"video.metric",scope,ready,false));
        assertEquals(Strategy.RECOGNIZE,plan.strategy());
    }
    @Test void wrongOwnerCannotFallThroughToConversation() {
        var config=settings(Routing.ADAPTIVE,100);
        var model=new PreparationFlowTest.Model();
        var run=new RunState(owner,"查询视频1003昨天的弹幕数");
        run.initializePolicy(factory(config,null,model).capture(run.createdAt,null));
        try(var f=new HarnessLifecycleTest.Fixture();var prep=new PreparationService((i,c)->Optional.empty(),
                model,config,f.harness,List.of(new MetricQueryReadiness()))) {
            f.harness.start(run);
            assertEquals("FORBIDDEN",assertThrows(AgentException.class,()->prep.prepare(run,run.message)).code());
            assertEquals(0,run.snapshot().preparationCalls());
            run.cancel();
        }
    }
    @ParameterizedTest @ValueSource(ints={0,100})
    void jointCohortSurvivesRoundTrip(int percent) throws Exception {
        var t=Duration.ofSeconds(4);
        var config=new PreparationPolicy(t,t,t,t,false,true,Routing.ADAPTIVE,100,false,Recognition.JOINT_V2,1,true,true,percent);
        var source=factory(config,null,null).capture(Instant.now(),null,UUID.randomUUID());
        var restored=json.readValue(json.writeValueAsBytes(source),ExecutionPolicySnapshot.class);
        restored.verify();
        assertEquals(percent==100?"3":"2",restored.schemaVersion());
        assertEquals(percent==100,restored.context().adaptive().jointV2());
        assertEquals(source,restored);
    }
    @ParameterizedTest @ValueSource(ints={0,1})
    void retryOnlyMalformedCompletedJointAndNeverDispatchSeparateEmotion(int limit) {
        var t=Duration.ofSeconds(5);
        var config=new PreparationPolicy(t,t,t,t,false,true,Routing.ADAPTIVE,100,false,Recognition.JOINT_V2,limit,true,true,100);
        var calls=new java.util.concurrent.atomic.AtomicInteger();
        var small=new PreparationFlowTest.Model() {
            @Override public boolean supportsJointV2(){return true;}
            @Override public Joint jointV2(Input i,TaskTypes.Specification task,boolean required,boolean emotion,TurnScope scope,CallControl c) {
                if(calls.incrementAndGet()==1)throw new MalformedJoint();
                return new Joint(new IntentRecognition(Intent.OTHER,"conversation",List.of(),i.intentCandidates()),
                        Understanding.proceed(Map.of(),null),Emotion.POSITIVE,false);
            }
        };
        var run=new RunState(owner,"写一段关于春天的短诗");
        run.initializePolicy(factory(config,null,small).capture(run.createdAt,null,run.sessionId));
        var pool=new org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor();
        pool.initialize();
        var catalog=new IntentCandidateCatalog(new com.tianmu.agent.skill.SkillCatalog(),new com.tianmu.agent.tool.ToolCatalog());
        try(var f=new HarnessLifecycleTest.Fixture();var prep=new PreparationService((i,c)->Optional.empty(),small,
                config,f.harness,List.of(),TaskMeaning.defaults(),null,pool,catalog)) {
            f.harness.start(run);
            if(limit==0)assertThrows(AgentException.class,()->prep.prepare(run,run.message));
            else assertEquals(Emotion.POSITIVE,prep.prepare(run,run.message).request().emotion());
            assertEquals(1+limit,calls.get());
            assertEquals(1+limit,run.snapshot().preparationCalls());
            run.cancel();
        } finally {pool.shutdown();}
    }
    @Test void sessionCohortAndVersionArePinned() throws Exception {
        var session=new UUID(0,60);
        for(int pct:List.of(0,60,61,100)){
            var factory=factory(settings(Routing.ADAPTIVE,pct),null,null);
            var p=factory.capture(Instant.now(),null,session);
            p.verify();
            var restored=json.readValue(json.writeValueAsBytes(p),ExecutionPolicySnapshot.class);
            restored.verify();
            assertEquals("2",restored.schemaVersion());
            assertEquals(pct>60,restored.context().adaptive().adaptive());
        }
        var old=factory(settings(Routing.LEGACY,0),null,null).capture(Instant.now(),null);
        assertFalse(json.writeValueAsString(old).contains("adaptive"));
        old.verify();
    }

    @ParameterizedTest @ValueSource(ints={0,100})
    void responseRolloutIsFrozen(int percent) throws Exception {
        var context=new ContextPolicy(98304,16384,4,8192,true,Scope.ENFORCE,Projection.SCOPED,Window.OFF,0,512,
                Dynamic.ENFORCE,70,85,false,Dynamic.ENFORCE,Dynamic.ENFORCE,Reasoning.LOW,Dynamic.ENFORCE,Descriptions.FULL,percent);
        var factory=new ExecutionPolicyFactory(new PolicySnapshotProperties(true),LoopPolicy.defaults(),context,
                settings(Routing.ADAPTIVE,100),com.tianmu.agent.feedback.FeedbackPolicy.defaults(),null,null);
        var source=factory.capture(Instant.now(),null,UUID.randomUUID());
        var restored=json.readValue(json.writeValueAsBytes(source),ExecutionPolicySnapshot.class);
        restored.verify();assertEquals(source,restored);
        assertEquals(percent==100?"4":"3",restored.schemaVersion());
        assertEquals(percent==100,restored.context().adaptive().response()!=null);
    }
    @ParameterizedTest @ValueSource(ints={0,100})
    void performanceRolloutIsFrozen(int percent) throws Exception {
        var context=new ContextPolicy(98304,16384,4,8192,true,Scope.ENFORCE,Projection.SCOPED,Window.OFF,0,512,
                Dynamic.ENFORCE,70,85,false,Dynamic.ENFORCE,Dynamic.ENFORCE,Reasoning.LOW,Dynamic.ENFORCE,Descriptions.FULL,percent,
                Dynamic.ENFORCE,Directive.MINIMAL,Reasoning.DISABLED,Diagnostics.SEGMENTS);
        var factory=new ExecutionPolicyFactory(new PolicySnapshotProperties(true),LoopPolicy.defaults(),context,
                settings(Routing.ADAPTIVE,100),com.tianmu.agent.feedback.FeedbackPolicy.defaults(),null,null);
        var source=factory.capture(Instant.now(),null,UUID.randomUUID());
        var restored=json.readValue(json.writeValueAsBytes(source),ExecutionPolicySnapshot.class);
        restored.verify();assertEquals(source,restored);
        assertEquals(percent==100?"5":"3",restored.schemaVersion());
        assertEquals(percent==100,restored.context().adaptive().response()!=null);
    }

}
