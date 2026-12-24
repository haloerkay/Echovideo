package com.tianmu.agent.model;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AdaptivePolicy.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.ResponsePlan.*;
import com.tianmu.agent.preparation.ResponsePlanner;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class ResponsePlannerTest {
    private final UUID id=UUID.randomUUID();
    private MemoryTypes.View pair(String question,String answer){
        return new MemoryTypes.View(2,"",List.of(
            new MemoryTypes.Message(UUID.randomUUID(),id,1,"user",question,Instant.EPOCH),
            new MemoryTypes.Message(UUID.randomUUID(),id,2,"assistant",answer,Instant.EPOCH)),false);
    }
    private PreparedRequest request(String q, MemoryTypes.View memory, boolean independent){
        var scope=new TurnScope(independent?TurnScope.Topic.NEW:TurnScope.Topic.CONTINUE,TurnScope.Resource.NONE,
                0,2,independent?null:id,false);
        var strategy=independent?Strategy.KNOWLEDGE:Strategy.RECOGNIZE;
        var req=new PreparedRequest(q,q,Emotion.NEUTRAL,Set.of(),Set.of(),Intent.KNOWLEDGE,
                new TaskTypes.Specification("conversation",Map.of(),Map.of()),null,null,new DecisionRecord(strategy,"TEST",scope));
        return req.decided(new DecisionRecord(strategy,"TEST",scope,ResponsePlanner.plan(req,memory)));
    }
    private ResponsePlan simple(String q){return ResponsePlan.of(request(q,pair("",""),true));}
    @Test void comparisonOfTechniquesDoesNotRequestVideoId() {
        for(String q:List.of("请用表格详细对比长镜头与蒙太奇，再给我三组剪辑建议。",
                "用表格详细对比定焦镜头与变焦镜头，再给我三组选择建议。","长镜头和蒙太奇的区别是什么？")) {
            assertTrue(ConversationTopics.general(q));
            assertFalse(com.tianmu.agent.preparation.VideoContentTask.requested(q));
        }
        for(String q:List.of("对比视频1001的长镜头与蒙太奇","对比长镜头与蒙太奇，结合当前片段","比较这段画面的镜头"))
            assertTrue(com.tianmu.agent.preparation.VideoContentTask.requested(q));
    }

    @Test void strictRewriteDoesNotObeyNestedVolume() {
        var q="请只改写这句话让它更礼貌：“给我三组详细表格”。";
        var policy=new CallPolicy(Dynamic.ENFORCE,Dynamic.OFF,Dynamic.OFF,Dynamic.OFF,Reasoning.INHERIT,4096,0);
        var guarded=new Performance(Dynamic.OFF,Directive.GUARDED,Reasoning.INHERIT,Diagnostics.CURRENT,policy);
        var plan=ResponsePlan.of(request(q,pair("",""),false));
        assertTrue(plan.directive(guarded,q).startsWith("只输出一个"));
        assertFalse(plan.directive(guarded,"请只改写这句话：“你好”，再给三个版本。").startsWith("只输出一个"));
    }

    @Test void volumeIndependentOfFormat() {
        for(String q:List.of("用表格详细对比浅景深和深景深，再给我三组拍摄建议。","请写至少2000字的文章"))
            assertTrue(com.tianmu.agent.preparation.AnswerDemand.from(q,simple(q)).needsSpace());
        for(String q:List.of("详细对比，表格，最多60字","不要详细，列出三组","原样输出“详细表格，给我三组”。","给我三组建议，只用两句话"))
            assertFalse(com.tianmu.agent.preparation.AnswerDemand.from(q,simple(q)).needsSpace());
    }
    @Test void lengthConstraintsDoNotApplyToQuotedOrNegatedText(){
        var plan=simple("请用一句话解释电影中的长镜头，控制在40字以内。");
        assertEquals(1,plan.sentences());assertEquals(40,plan.characters());
        assertEquals(Mode.BRIEF,plan.mode());assertTrue(plan.simpleDefinition());
        assertEquals("MATCH",plan.outcome("是一个连续拍摄的镜头。").get("answer.constraint_result"));
        assertEquals("MISMATCH",plan.outcome("第一句。第二句！").get("answer.constraint_result"));
        assertEquals("MATCH",simple("最多两句话").outcome("一。").get("answer.constraint_result"));
        assertEquals(0,simple("至少两句").sentences());
        assertEquals(0,simple("把“只写一句话”改得委婉，不要只写两句。").sentences());
        assertEquals(Mode.EXACT_TEXT,simple("请只回复片名。").mode());
        assertEquals(Mode.EXPLAIN,simple("什么是蒙太奇？").mode());
        assertFalse(simple("请详细介绍摄影史。").simpleDefinition());
        assertEquals(3,simple("用表格对比，再给我三组建议。").items());
    }
    @Test void followUpCarriesSubjectWithoutObsoleteInstructions(){
        var previous=pair("请用一句话解释电影中的长镜头，控制在40字以内。","连续拍摄。");
        var req=request("再用更通俗的话解释刚才的概念，只写一句。",previous,false);
        assertEquals("电影中的长镜头",ContextSelector.select(req,previous).topic());
        String projected=project(req,previous,Dynamic.ENFORCE);
        assertTrue(projected.contains("长镜头"));assertFalse(projected.contains("40字"));
        assertTrue(projected.contains("连续拍摄。"));
        assertFalse(projected.contains("olderHistoryAvailable"));
        assertFalse(projected.contains("historyBefore"));
        var truncated=new MemoryTypes.View(2,"",previous.recent(),true);
        assertTrue(project(req,truncated,Dynamic.ENFORCE).contains("olderHistoryAvailable"));
        assertNull(ResponsePlanner.subject("请解释这个概念"));
        assertEquals("景深",ResponsePlanner.subject("景深是什么意思？"));
    }
    @Test void inheritOnlyWhenExplicit(){
        var previous=pair("用一句话解释电影中的长镜头，控制在40字以内。","长镜头。");
        assertEquals(Source.CONTINUATION,ResponsePlan.of(request("同样要求，蒙太奇呢？",previous,false)).source());
        assertEquals(0,ResponsePlan.of(request("蒙太奇呢？",previous,false)).characters());
        assertEquals(2,ResponsePlan.of(request("同样要求，只写两句。",previous,false)).sentences());
    }
    private String project(PreparedRequest req,MemoryTypes.View memory,Dynamic mode){
        var context=new ModelContext(req.query(),LocalDate.now(),new AccessScope("t","u",Set.of(1001L)),
                Set.of(),List.of(),List.of(),6,false,"",req,null,memory,List.of());
        return new HarnessContextBuilder(new ObjectMapper(),ContextPolicy.defaults()).build("system",context,"",ExecutionPolicySnapshot.Context.PLANNED_PROJECTION,
                null,false,new Response(Dynamic.OFF,mode,Reasoning.INHERIT,Dynamic.OFF,Descriptions.FULL)).toString();
    }
    @Test void fixedHistoryKeepsPriorExampleAndDropsOnlyUnrelatedProse(){
        String example="例如，空镜与人脸交替表现思乡之情。";
        var previous=pair("换个话题，什么是蒙太奇？","前论。".repeat(280)+"\n\n"+example);
        String q="再举一个这种剪辑手法的例子，只用两句话。";
        var req=request(q,previous,false);
        assertEquals("TOPIC_AND_EXAMPLE",ContextSelector.select(req,previous).reason());
        String before=project(req,previous,Dynamic.OFF),after=project(req,previous,Dynamic.ENFORCE);
        assertEquals(before,project(req,previous,Dynamic.OBSERVE));
        assertTrue(before.contains("前论"));assertFalse(after.contains("前论"));
        assertTrue(after.contains("蒙太奇") && after.contains(example));
        assertTrue(after.length()<before.length());
        assertEquals("TOPIC_ONLY",ContextSelector.select(request("这个概念有什么用？",previous,false),previous).reason());
        var ambiguous=pair("什么是蒙太奇？",example+"\n"+example);
        assertTrue(ContextSelector.select(request(q,ambiguous,false),ambiguous).pinned());
    }
    @Test void revokedFloorAndOversizeSourcesCannotBeSilentlySubstituted(){
        var mem=pair("什么是蒙太奇？","原文".repeat(1550));
        var req=request("改写上段。",mem,false);
        var cut=new MemoryTypes.View(3,"",mem.recent(),false,null,null,List.of(),List.of(),3);
        assertThrows(AgentException.class,()->project(req,cut,Dynamic.ENFORCE));
        assertThrows(AgentException.class,()->project(req,mem,Dynamic.ENFORCE));
        assertDoesNotThrow(()->project(req,mem,Dynamic.OBSERVE));
        var topic=request("这个概念有什么用？",mem,false);
        assertThrows(AgentException.class,()->project(topic,cut,Dynamic.ENFORCE));
        assertFalse(project(topic,mem,Dynamic.ENFORCE).contains("原文原文"));
    }
    @Test void rewritingAndQuotingProtectSourcesAndObserveNeverBlocks(){
        var mem=pair("什么是蒙太奇？","例如，空镜与人脸交替表现思乡之情。");
        for(String q:List.of("改写上段。","逐字复述片名","更正一下片名。")){
            var req=request(q,mem,false);
            assertTrue(project(req,mem,Dynamic.ENFORCE).contains("思乡"));
            var lost=mem.withRecent(List.of());
            assertEquals(project(req,lost,Dynamic.OFF),project(req,lost,Dynamic.OBSERVE));
            assertThrows(AgentException.class,()->project(req,lost,Dynamic.ENFORCE));
        }
        assertEquals("KEEP_WINDOW",ContextSelector.select(request("再说一点",mem,false),mem).reason());
    }

    private ModelContext followup(PreparedRequest req,MemoryTypes.View memory) {
        return new ModelContext(req.query(),LocalDate.now(),new AccessScope("t","u",Set.of(1001L)),
                Set.of(),List.of(),List.of(new ToolDefinition("read_skill","技能",Map.of()),
                new ToolDefinition("ask_clarification","澄清",Map.of())),6,false,"",req,null,memory,List.of());
    }
    @Test void onlyCompleteAnswersCanNarrowCapabilities() {
        var previous=pair("什么是蒙太奇？","蒙太奇通过镜头的组合创造新意义。");
        var business=new com.tianmu.agent.application.BusinessTaskExecutionPolicy();
        var enabled=new Performance(Dynamic.ENFORCE,Directive.MINIMAL,Reasoning.DISABLED,Diagnostics.SEGMENTS);
        var observer=new Performance(Dynamic.OBSERVE,Directive.CURRENT,Reasoning.INHERIT,Diagnostics.CURRENT);
        for(String q:List.of("再用更通俗的话解释刚才的概念，只写一句。","把刚才那段改写得更通俗，只写一句。")){
            var req=request(q,previous,false);
            var ctx=followup(req,previous);
            assertEquals(ContextAssessment.Coverage.FULL,ContextAssessment.evaluate(ctx).coverage());
            assertFalse(business.clarificationOnly(ctx,observer));
            assertTrue(business.clarificationOnly(ctx,enabled));
            var limited=ctx.restrictTo("ask_clarification",ctx.instructions().withReasoning(Reasoning.DISABLED));
            assertEquals(1,limited.availableTools().size());
            assertTrue(limited.capabilities().skills().isEmpty());
            var messages=new HarnessContextBuilder(new ObjectMapper(),ContextPolicy.defaults()).build("system",limited,"",
                    ExecutionPolicySnapshot.Context.OPTIMIZED_PROJECTION,null,false,
                    new Response(Dynamic.ENFORCE,Dynamic.ENFORCE,Reasoning.INHERIT,Dynamic.ENFORCE,Descriptions.FULL,enabled));
            assertTrue(messages.toString().contains("创造新意义"));
            assertFalse(messages.toString().contains("read_skill"));
            assertFalse(business.clarificationOnly(followup(req,previous.withRecent(List.of())),enabled));
            assertFalse(business.clarificationOnly(followup(req,new MemoryTypes.View(3,"",previous.recent(),false)),enabled));
            assertFalse(business.clarificationOnly(followup(request(q,MemoryTypes.View.empty(),false),MemoryTypes.View.empty()),enabled));
        }
        for(String q:List.of("逐字复述片名","再举一个例子，只用两句话。","更正片名。","请查一下历史。"))
            assertFalse(business.clarificationOnly(followup(request(q,previous,false),previous),enabled));
    }
    @Test void optionalBriefDirectivesNeverDropInheritedBoundsOrNovelty(){
        var policy=new Performance(Dynamic.OFF,Directive.USER_ONLY,Reasoning.INHERIT,Diagnostics.CURRENT);
        assertEquals("",simple("只写一句话。").directive(policy));
        var previous=pair("只写一句话。","镜头。");
        assertTrue(ResponsePlan.of(request("同样要求",previous,false)).directive(policy).contains("恰好1句"));
        assertTrue(ResponsePlan.of(request("再举一个例子，只用两句话。",previous,false)).directive(policy).contains("重复"));
        assertThrows(IllegalArgumentException.class,()->new Performance(Dynamic.OFF,Directive.CURRENT,Reasoning.DISABLED,Diagnostics.CURRENT));
    }


    @Test void decisionUsesAssembledTypeWhileCheckingTheActualAnchor(){
        var mem=pair("什么是蒙太奇？","蒙太奇通过镜头组接创造意义。");
        var req=request("再用更通俗的话解释刚才的概念，只写一句。",mem,false);
        var provisional=new PreparedRequest(req.query(),req.query(),Emotion.NEUTRAL,Set.of(),Set.of(),Intent.OTHER,
                new TaskTypes.Specification("unclassified",Map.of(),Map.of()),null,null,req.decision());
        var c=followup(provisional,mem);
        assertNotEquals(ContextAssessment.Action.ANSWER_READY,ContextAssessment.evaluate(c).action());
        for(String type:List.of("conversation","resource.lookup")){
            var task=new TaskTypes.PreparedTask(UUID.randomUUID(),req.query(),req.query(),c.businessDate(),"Asia/Shanghai",
                    c.scope(),provisional,new TaskTypes.Specification(type,Map.of(),Map.of()),Map.of(),Set.of(),Instant.now(),6);
            var assembled=new ModelContext(req.query(),c.businessDate(),c.scope(),Set.of(),List.of(),c.availableTools(),
                    6,false,"",provisional,task,mem,List.of());
            assertEquals(type.equals("conversation")?ContextAssessment.Action.ANSWER_READY:ContextAssessment.Action.MUST_LOOKUP,
                    ContextAssessment.evaluate(assembled).action());
        }
    }

    @Test void keepWholeLiteralPairAndNeverDiscardCorrection(){
        for(String old:List.of("材料。".repeat(350),"片名更正为《冬天》。")){
            UUID previous=UUID.randomUUID();
            var m=new MemoryTypes.View(2,"",List.of(new MemoryTypes.Message(UUID.randomUUID(),previous,1,"user",old,Instant.EPOCH),
                    new MemoryTypes.Message(UUID.randomUUID(),previous,2,"assistant","已读。",Instant.EPOCH),
                    new MemoryTypes.Message(UUID.randomUUID(),id,3,"user","我们给一部虚构电影起名《清晨》。请只回复片名。",Instant.EPOCH),
                    new MemoryTypes.Message(UUID.randomUUID(),id,4,"assistant","《清晨》",Instant.EPOCH)),false);
            var req=request("刚才的虚构片名是什么？只写片名。",m,false);
            assertEquals(old.startsWith("材料")?2:4,ContextSelector.select(req,m,true).history().size());
            assertEquals(4,ContextSelector.select(req,m,false).history().size());
        }
    }

    @Test void guardedResponsePreservesCountAndOneExample(){
        var perf=new Performance(Dynamic.OFF,Directive.GUARDED,Reasoning.INHERIT,Diagnostics.CURRENT);
        var q="再举一个这种剪辑手法的例子，只用两句话。";
        var plan=ResponsePlan.of(request(q,pair("什么是蒙太奇？","剪辑。"),false));
        assertTrue(plan.directive(perf,q).contains("一个新例子"));
        assertTrue(plan.directive(perf,q).contains("恰好2句"));
        assertTrue(simple("最多两句话，不超过60字。").directive(perf,"").contains("最多2句"));
        assertTrue(simple("给我三组建议。").directive(perf,"给我三组建议。").contains("逐组"));
    }

    @Test void historyDeduplicationRequiresSameRunExhaustionAndMatchingFilter(){
        var mem=pair("选视频","编号？");
        var p=request("找一下历史。",mem,false);
        var c=followup(p,mem);
        var policy=new com.tianmu.agent.application.BusinessTaskExecutionPolicy();
        var task=new TaskTypes.PreparedTask(UUID.randomUUID(),p.query(),p.query(),c.businessDate(),"Asia/Shanghai",
                c.scope(),p,new TaskTypes.Specification("resource.lookup",Map.of(),Map.of()),Map.of(),Set.of(),Instant.now(),6);
        for(boolean more:List.of(true,false)){
            var call=new ToolCall("read_history",Map.of("before",10,"query","标题"));
            var result=new ToolResult("read_history",Map.of("messages",List.of(),"more_available",more),null);
            var ctx=new ModelContext(p.query(),c.businessDate(),c.scope(),Set.of(),List.of(result),c.availableTools(),
                    6,false,"",p,task,mem,List.of(new ToolExchange(call,result)));
            assertEquals(!more,policy.coveredRead(ctx,new ToolCall("read_history",Map.of("before",9,"query","标题"))));
            assertFalse(policy.coveredRead(ctx,new ToolCall("read_history",Map.of("before",11,"query","标题"))));
            assertFalse(policy.coveredRead(ctx,new ToolCall("read_history",Map.of("before",9,"query","其他"))));
        }
    }
}
