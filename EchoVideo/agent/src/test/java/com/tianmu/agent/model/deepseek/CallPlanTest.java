package com.tianmu.agent.model.deepseek;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AdaptivePolicy.*;
import com.tianmu.agent.runtime.control.*;
import org.junit.jupiter.api.Test;

import java.net.URI;
import java.time.*;
import static org.junit.jupiter.api.Assertions.*;

class CallPlanTest {
    private CallControl control(CallIntent intent, Dynamic mode) {
        var calls=new CallPolicy(mode,mode,mode,Dynamic.OFF,Reasoning.LOW,4096,0);
        var perf=new Performance(Dynamic.ENFORCE,Directive.GUARDED,Reasoning.INHERIT,Diagnostics.CURRENT,calls);
        var response=new Response(Dynamic.ENFORCE,Dynamic.ENFORCE,Reasoning.INHERIT,Dynamic.OFF,Descriptions.FULL,perf);
        var adaptive=new AdaptivePolicy(Routing.ADAPTIVE,Scope.ENFORCE,Projection.SCOPED,Window.ENFORCE,
                16384,512,"utf8-upper-v1",true,new Tuning(true,true,true,0,Dynamic.ENFORCE,70,85,false,response));
        return new CallControl(Instant.now().plusSeconds(30),new CancellationToken()).withContextPolicy(
                new ExecutionPolicySnapshot.Context(98304,16384,4,8192,"1.0","chat_native_v11","slots-v6",null,adaptive))
                .withIntent(intent);
    }
    private DeepSeekProperties model(int cap) {
        return new DeepSeekProperties(URI.create("https://api.deepseek.com"),"test","deepseek-flash","deepseek-flash",
                Duration.ofSeconds(3),384,3072,"deepseek-flash",true,"high","low",16384,"auto",cap);
    }
    @Test void observationPreservesWireAndOldPolicies() throws Exception {
        var old=new Performance(Dynamic.OFF,Directive.GUARDED,Reasoning.INHERIT,Diagnostics.CURRENT);
        var mapper=new ObjectMapper();
        assertFalse(mapper.writeValueAsString(old).contains("calls"));
        var c=control(CallIntent.LONG_ANSWER,Dynamic.OBSERVE);
        var options=ModelInstructions.automatic();
        var plan=ResolvedCallPlan.choose(c,model(4096),options);
        assertSame(options,plan.instructions());
        assertEquals(3072,plan.tokens());
        assertEquals(Reasoning.LOW,plan.proposed());
        var frozen=c.frozenContext();
        assertEquals(frozen,mapper.readValue(mapper.writeValueAsBytes(frozen),ExecutionPolicySnapshot.Context.class));
        assertEquals(c.intent(),c.withBudget(c.budget()).withDispatchBarrier(()->{}).withTextOutput(x->{}).intent());
    }
    @Test void onlyEligibleTasksCanChangeReasoning() {
        var c=control(CallIntent.DEFINITION,Dynamic.ENFORCE);
        var base=ModelInstructions.automatic();
        assertEquals(Reasoning.DISABLED,ResolvedCallPlan.choose(c,model(0),base).instructions().reasoning());
        assertEquals(Reasoning.LOW,ResolvedCallPlan.choose(c.withIntent(CallIntent.REWRITE),model(0),base).instructions().reasoning());
        assertSame(base,ResolvedCallPlan.choose(c.withIntent(CallIntent.PROTECTED),model(4096),base).instructions());
        var mandatory=ModelInstructions.requireAny();
        assertSame(mandatory,ResolvedCallPlan.choose(c,model(4096),mandatory).instructions());
    }
    @Test void outputReservationIsConservativeAndDry() {
        var c=control(CallIntent.LONG_ANSWER,Dynamic.ENFORCE);
        var base=ModelInstructions.automatic();
        assertEquals("CAP_BLOCKED",ResolvedCallPlan.choose(c,model(0),base).limit());
        var p=ResolvedCallPlan.choose(c,model(4096),base);
        assertEquals(4096,p.constrain(c,3072,6686,false).tokens());
        assertEquals("WINDOW",p.constrain(c,3072,12000,false).limit());
        assertEquals("PRESSURE",p.constrain(c,3072,6686,true).limit());
        var budget=new ModelBudget(11805,8192);
        assertEquals("BUDGET",p.constrain(c.withBudget(budget),3072,6686,false).limit());
        assertEquals(0,budget.snapshot().charged());
        assertThrows(IllegalArgumentException.class,()->model(1024));
        assertThrows(IllegalArgumentException.class,()->new CallPolicy(Dynamic.OFF,Dynamic.OFF,Dynamic.OBSERVE,
                Dynamic.OFF,Reasoning.INHERIT,4096,10000));
    }
    @Test void missingUsageNeverAllowsOptionalExpansion() {
        var c=control(CallIntent.LONG_ANSWER,Dynamic.ENFORCE);
        ModelBudget.execute(c,"test",false,8192,()->new ObjectMapper().createObjectNode());
        assertFalse(c.budget().canExpand(12000));
    }
    @Test void delayedHeadersAndIdleAreSeparate() {
        var t=new StreamTiming(0);
        t.headers(21519_000_000L);
        t.progress("reasoning",21693_000_000L);
        t.progress("content",25432_000_000L);
        var end=t.metrics(29971_000_000L,true,"DEADLINE");
        assertEquals(true,end.get("time.slow_headers"));
        assertEquals(false,end.get("time.slow_reasoning"));
        assertEquals("CONTENT",end.get("time.deadline_phase"));
        assertEquals(4539L,end.get("time.max_idle_ms"));
        assertEquals(true,t.metrics(32000_000_000L,true,"DEADLINE").get("time.slow_idle"));
    }
    @Test void emptyRoleAndWhitespaceDoNotStartTheSemanticClock() {
        var t=new StreamTiming(System.nanoTime());
        t.headers(System.nanoTime());
        var parser=new NativeSseResponse(new ObjectMapper(),x->{}).timeline(t);
        parser.accept("{\"choices\":[{\"delta\":{\"role\":\"assistant\",\"content\":\"  \"}}]}");
        assertFalse(t.metrics(System.nanoTime(),false,"WAIT").containsKey("time.first_semantic_ms"));
        parser.accept("{\"choices\":[{\"delta\":{\"content\":\"正文\"}}]}");
        assertEquals("CONTENT",t.metrics(System.nanoTime(),false,"OK").get("time.deadline_phase"));
    }
}
