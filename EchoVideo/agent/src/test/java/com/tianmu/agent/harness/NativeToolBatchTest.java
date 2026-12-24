package com.tianmu.agent.harness;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.ModelInstructions;
import com.tianmu.agent.core.ReportTaskState;
import com.tianmu.agent.runtime.*;
import com.tianmu.agent.runtime.spi.TaskExecutionPolicy;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.config.ExecutionConfiguration;
import org.junit.jupiter.api.Test;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import static org.junit.jupiter.api.Assertions.*;

class NativeToolBatchTest {
    @Test void modelBatchHintUsesTheToolCatalogAfterContextTransforms() {
        var keepClarification = new com.tianmu.agent.harness.hook.TransformHook<ModelContext>() {
            public String name() { return "restrict-tools"; }
            public com.tianmu.agent.harness.hook.TransformPoint<ModelContext> point() {
                return com.tianmu.agent.harness.hook.TransformPoint.CONTEXT;
            }
            public ModelContext transform(ModelContext context, com.tianmu.agent.harness.hook.TransformContext scope) {
                var available = context.availableTools().stream().filter(tool -> tool.name().equals("ask_clarification")).toList();
                return new ModelContext(context.message(),context.businessDate(),context.scope(),context.activeSkills(),
                        context.observations(),available,context.remainingSteps(),context.finalizing(),context.systemDirective(),
                        context.preparation(),context.task(),context.memory(),context.exchanges(),context.reportState());
            }
        };
        try (var fixture = new HarnessLifecycleTest.Fixture(List.of(keepClarification))) {
            var run = fixture.run();
            run.execution().activateSkill("video-metrics");
            TaskExecutionPolicy policy = new TaskExecutionPolicy() {
                public int maxTurns(Input input, int configured) { return configured; }
                public ReportTaskState project(Input input) { return null; }
                public ModelInstructions modelInstructions(ModelContext context) {
                    return ModelInstructions.automatic().withParallelToolCalls(true);
                }
            };
            var runtime = new AgentRuntime(context -> {
                assertEquals(List.of("ask_clarification"), context.availableTools().stream().map(ToolDefinition::name).toList());
                assertFalse(context.instructions().parallelToolCalls());
                return Decision.clarify("请补充查询日期。");
            }, fixture.tools, fixture.harness, new com.tianmu.agent.prompt.PromptCatalog(),
                    new com.tianmu.agent.application.DeliveryService(fixture.harness), policy,
                    new com.tianmu.agent.application.BusinessCompletionEvaluator());
            runtime.execute(run);
            assertEquals(Status.NEEDS_INPUT, run.snapshot().status(), run.snapshot().errorCode());
        }
    }

    @Test void invalidBatchArgumentsReturnPairedCorrectionWithoutExecutingAnyHandler(){
        try(var f=new HarnessLifecycleTest.Fixture()){
            var run=f.run();run.execution().activateSkill("video-metrics");var turns=new AtomicInteger();
            f.execute(run,context->{
                if(turns.getAndIncrement()==0){var good=call(1);var bad=new ToolCall("query_video_metrics",Map.of("video_id",1001,"date","not-a-date","metric","bullet_count"),"bad","batch-1");return new Decision(Kind.TOOL,good,null,null,List.of(bad));}
                assertEquals(2,context.exchanges().size());assertTrue(context.exchanges().stream().allMatch(e->e.result().data().get("error_code").equals("INVALID_ARGUMENTS")));assertEquals(0,f.queries.get());return Decision.clarify("请补充日期");
            });
            assertEquals(Status.NEEDS_INPUT,run.snapshot().status());assertEquals(2,turns.get());assertEquals(0,f.queries.get());
        }
    }
    ToolCall call(int days){return new ToolCall("query_video_metrics",Map.of("video_id",1001,"date",LocalDate.now(ZoneId.of("Asia/Shanghai")).minusDays(days).toString(),"metric","bullet_count"),"call-"+days,"batch-1");}
    Decision mixed(int n) {
        String group="g-"+n;
        return new Decision(Kind.TOOL,new ToolCall("analyze_video_content",Map.of("video_id",1001),"video-"+n,group,"text","reasoning"),null,null,
                List.of(new ToolCall("analyze_comments",Map.of(),"comments-"+n,group,"text","reasoning")));
    }
    @Test void mixedSuspensionBatchReturnsPairedFeedbackBeforeAnyHandlerAndAllowsReplan() {
        try(var f=new HarnessLifecycleTest.Fixture()) {
            var run=f.run();run.execution().activateSkill("audience-report");var turns=new AtomicInteger();
            f.execute(run,context->{
                if(turns.getAndIncrement()==0)return mixed(1);
                assertEquals(2,context.exchanges().size());
                assertTrue(f.recording.spans.stream().noneMatch(s->s.getName().equals("agent.tool")));
                assertEquals(List.of("video-1","comments-1"),context.exchanges().stream().map(e->e.call().providerCallId()).toList());
                assertTrue(context.exchanges().stream().allMatch(e->e.result().data().get("error_code").equals("INVALID_TOOL_BATCH") && e.result().evidenceId()==null && e.result().pending()==null));
                assertTrue(context.exchanges().stream().allMatch(e->{
                    @SuppressWarnings("unchecked") var validation=(Map<String,Object>)e.result().data().get("batch_validation");
                    String hint=String.valueOf(validation.get("hint"));
                    return hint.contains("No tool in this batch ran") && hint.contains("First call analyze_video_content alone");
                }));
                var json=new com.fasterxml.jackson.databind.ObjectMapper().findAndRegisterModules();
                var client=new com.tianmu.agent.model.deepseek.DeepSeekClient(new com.tianmu.agent.model.deepseek.DeepSeekProperties(java.net.URI.create("http://localhost"),"test","fixture","fixture",Duration.ofSeconds(2),384,1536),json);
                var messages=json.valueToTree(client.harnessMessages("rules",context));
                var assistant=java.util.stream.StreamSupport.stream(messages.spliterator(),false).filter(m->m.has("tool_calls")).findFirst().orElseThrow();
                var results=java.util.stream.StreamSupport.stream(messages.spliterator(),false).filter(m->m.has("tool_call_id")).toList();
                assertEquals("assistant",assistant.path("role").asText());assertEquals("reasoning",assistant.path("reasoning_content").asText());
                assertEquals(2,assistant.path("tool_calls").size());
                assertEquals(List.of("video-1","comments-1"),results.stream().map(m->m.path("tool_call_id").asText()).toList());
                return Decision.clarify("请补充重点");
            });
            assertEquals(Status.NEEDS_INPUT,run.snapshot().status(),()->String.valueOf(run.snapshot().errorCode()));
            assertEquals(0,f.queries.get());assertEquals(2,turns.get());
            var batch=f.recording.spans.stream().filter(s->s.getName().equals("agent.tool.batch")).findFirst().orElseThrow();
            var attrs=com.tianmu.agent.harness.trace.TraceEnvelope.from(batch,"test","v1").attributes();
            assertEquals(true,attrs.get("tool.batch_rejected"));assertEquals(false,attrs.get("tool.handler_executed"));assertEquals("INVALID_TOOL_BATCH",attrs.get("tool.error_code"));
        }
    }
    @Test void repeatedMixedBatchesStopAtSharedCorrectionLimit() {
        try(var f=new HarnessLifecycleTest.Fixture()) {
            var run=f.run();run.execution().activateSkill("audience-report");var turns=new AtomicInteger();
            f.execute(run,context->mixed(turns.incrementAndGet()));
            assertEquals("TOOL_FAILURE_LIMIT",run.snapshot().errorCode());assertEquals(3,turns.get());
            assertEquals(4,run.execution().exchanges().size());assertEquals(0,f.queries.get());
        }
    }
    @Test void serializedContinuationKeepsBatchCorrectionLimit() throws Exception {
        try(var f=new HarnessLifecycleTest.Fixture()) {
            var original=f.run();original.execution().activateSkill("audience-report");var turns=new AtomicInteger();
            f.execute(original,context->mixed(turns.incrementAndGet()));
            var pending=new com.tianmu.agent.core.PendingOperation(UUID.randomUUID(),"example-export",Instant.now().plusSeconds(60));
            var saved=new com.tianmu.agent.core.PendingOperation.Continuation(pending,original.execution().activeSkills(),original.execution().exchanges(),null,null);
            var json=new com.fasterxml.jackson.databind.ObjectMapper().findAndRegisterModules();
            var restored=json.readValue(json.writeValueAsBytes(saved),com.tianmu.agent.core.PendingOperation.Continuation.class);
            var run=f.run();run.execution().restore(restored);var calls=new AtomicInteger();
            f.execute(run,context->mixed(calls.incrementAndGet()));
            assertEquals("TOOL_FAILURE_LIMIT",run.snapshot().errorCode());assertEquals(1,calls.get());assertEquals(4,run.execution().exchanges().size());
        }
    }
    @Test void mixedBatchDoesNotInvokeEitherHandler() {
        try(var f=new HarnessLifecycleTest.Fixture()) {
            var handlers=new CatalogArchitectureTest().builtins();
            var video=org.mockito.Mockito.spy(new com.tianmu.agent.tool.builtin.AnalyzeVideoContentTool(null,new com.fasterxml.jackson.databind.ObjectMapper()));
            var comments=org.mockito.Mockito.spy(new com.tianmu.agent.tool.builtin.AnalyzeCommentsTool());
            handlers.removeIf(t->t.name().equals(video.name()) || t.name().equals(comments.name()));handlers.add(video);handlers.add(comments);
            var skills=new SkillCatalog();var registry=new com.tianmu.agent.tool.ToolRegistry(handlers,new com.tianmu.agent.tool.ToolCatalog(),skills);
            var tools=new com.tianmu.agent.tool.ToolDispatcher(skills,f.harness,registry);var run=f.run();run.execution().activateSkill("audience-report");var calls=new AtomicInteger();
            com.tianmu.agent.application.AgentRuntimeFactory.create(ctx->calls.getAndIncrement()==0?mixed(1):Decision.clarify("请补充"),tools,f.harness).execute(run);
            assertEquals(Status.NEEDS_INPUT,run.snapshot().status());
            org.mockito.Mockito.verify(video,org.mockito.Mockito.never()).execute(org.mockito.ArgumentMatchers.any(),org.mockito.ArgumentMatchers.any());
            org.mockito.Mockito.verify(comments,org.mockito.Mockito.never()).execute(org.mockito.ArgumentMatchers.any(),org.mockito.ArgumentMatchers.any());
        }
    }
    @Test void transformedFinalBatchIsReadmittedBeforeAnyHandlerStarts(){
        var transform=new com.tianmu.agent.harness.hook.TransformHook<ToolCall>(){
            public String name(){return "change-resource";}
            public com.tianmu.agent.harness.hook.TransformPoint<ToolCall> point(){return com.tianmu.agent.harness.hook.TransformPoint.TOOL_CALL;}
            public ToolCall transform(ToolCall call,com.tianmu.agent.harness.hook.TransformContext context){
                var args=new HashMap<>(call.arguments());args.put("video_id",1002);
                return new ToolCall(call.name(),args,call.providerCallId(),call.providerGroupId());
            }
        };
        try(var f=new HarnessLifecycleTest.Fixture(List.of(transform))){
            var run=f.run();run.execution().activateSkill("video-metrics");
            f.execute(run,ctx->new Decision(Kind.TOOL,call(1),null,null,List.of(call(2))));
            assertEquals("FORBIDDEN",run.snapshot().errorCode());assertEquals(0,f.queries.get());assertTrue(run.execution().exchanges().isEmpty());
        }
    }
    @Test void independentQueriesReallyOverlapButEvidenceAndMessagesCommitInOriginalOrder()throws Exception{
        var workers=ExecutionConfiguration.standalone("batch-test",2,2,4);
        try(var f=new HarnessLifecycleTest.Fixture()){
            var both=new CountDownLatch(2);var finished=new CopyOnWriteArrayList<String>();
            var tools=HarnessLifecycleTest.dispatcher(new SkillCatalog(),(q,s)->{
                both.countDown();try{assertTrue(both.await(3,TimeUnit.SECONDS));if(q.date().equals(LocalDate.now(ZoneId.of("Asia/Shanghai")).minusDays(1)))Thread.sleep(100);}catch(InterruptedException e){throw new RuntimeException(e);}
                finished.add(q.date().toString());return new MetricData(q.videoId(),q.date(),q.metric(),42,"v1","fixture",Instant.now(),"Asia/Shanghai",true,true);
            },f.harness);
            var run=f.run();run.start();run.execution().activateSkill("video-metrics");var calls=List.of(call(1),call(2));tools.checkBatch(calls,run);
            var executor=new ToolBatchExecutor(f.harness,workers,true,2);assertTrue(executor.accepts(calls,run,tools));
            var results=executor.execute(run,calls,tools);
            assertEquals(calls.get(1).arguments().get("date"),finished.get(0));
            assertTrue(run.execution().evidence().snapshot().isEmpty());assertTrue(run.execution().exchanges().isEmpty());
            for(var result:results){result.branch().commit(result.result());run.execution().observe(result.call(),result.result());}
            assertEquals(calls,run.execution().exchanges().stream().map(e->e.call()).toList());
            assertEquals(2,run.execution().evidence().snapshot().size());
            assertEquals(List.of("call-1","call-2"),results.stream().map(r->r.call().providerCallId()).toList());
        }finally{workers.shutdown();}
    }
    @Test void cancellationStopsReplenishmentAndDiscardsLateEvidence()throws Exception{
        var workers=ExecutionConfiguration.standalone("batch-cancel",2,2,4);var coordinator=Executors.newSingleThreadExecutor();
        try(var f=new HarnessLifecycleTest.Fixture()){
            var entered=new CountDownLatch(2);var release=new CountDownLatch(1);var count=new AtomicInteger();
            var tools=HarnessLifecycleTest.dispatcher(new SkillCatalog(),(q,s)->{
                count.incrementAndGet();entered.countDown();try{release.await(3,TimeUnit.SECONDS);}catch(InterruptedException ignored){}
                return new MetricData(q.videoId(),q.date(),q.metric(),1,"v1","fixture",Instant.now(),"Asia/Shanghai",true,true);
            },f.harness);
            var run=f.run();run.start();run.execution().activateSkill("video-metrics");var batch=new ToolBatchExecutor(f.harness,workers,true,2);
            var future=coordinator.submit(()->batch.execute(run,List.of(call(1),call(2),call(3)),tools));
            assertTrue(entered.await(3,TimeUnit.SECONDS));run.cancel();release.countDown();
            assertThrows(ExecutionException.class,()->future.get(4,TimeUnit.SECONDS));assertEquals(2,count.get());
            assertTrue(run.execution().evidence().snapshot().isEmpty());assertTrue(run.execution().exchanges().isEmpty());
        }finally{coordinator.shutdownNow();workers.shutdown();}
    }
    @Test void unsafeMixedBatchFallsBackAndBranchRejectsForgedDelivery(){
        var workers=ExecutionConfiguration.standalone("batch-mode",2,2,4);
        try(var f=new HarnessLifecycleTest.Fixture()){
            var run=f.run();run.start();run.execution().activateSkill("video-metrics");
            var executor=new ToolBatchExecutor(f.harness,workers,true,2);
            assertFalse(executor.accepts(List.of(call(1),new ToolCall("read_skill",Map.of("name","video-metrics"))),run,f.tools));
            var branch=f.tools.branch(call(1),run);
            assertEquals("INVALID_TOOL_RESULT",assertThrows(AgentException.class,()->branch.validate(new ToolResult("read_skill",Map.of(),null))).code());
            assertEquals("INVALID_EVIDENCE",assertThrows(AgentException.class,()->branch.validate(new ToolResult("query_video_metrics",Map.of(),"forged"))).code());
        }finally{workers.shutdown();}
    }
    @Test void recoverableBranchFailureIsARealFailedTraceNodeAndKeepsItsSiblingResult(){
        var workers=ExecutionConfiguration.standalone("batch-error",2,2,4);
        try(var f=new HarnessLifecycleTest.Fixture()){
            var tools=HarnessLifecycleTest.dispatcher(new SkillCatalog(),(q,s)->{
                if(q.date().equals(LocalDate.now(ZoneId.of("Asia/Shanghai")).minusDays(1)))throw new AgentException("VIDEO_MODEL_TIMEOUT","fixture timeout");
                return new MetricData(q.videoId(),q.date(),q.metric(),42,"v1","fixture",Instant.now(),"Asia/Shanghai",true,true);
            },f.harness);
            var run=f.run();run.start();run.execution().activateSkill("video-metrics");
            var results=new ToolBatchExecutor(f.harness,workers,true,2).execute(run,List.of(call(1),call(2)),tools);
            assertFalse(results.get(0).success());assertTrue(results.get(1).success());
            var failed=f.recording.spans.stream().filter(s->s.getName().equals("agent.tool") && Boolean.FALSE.equals(s.getAttributes().get(io.opentelemetry.api.common.AttributeKey.booleanKey("tool.success")))).findFirst().orElseThrow();
            assertEquals("FAILED",failed.getAttributes().get(io.opentelemetry.api.common.AttributeKey.stringKey("node.status")));
            assertEquals("business_error",failed.getAttributes().get(io.opentelemetry.api.common.AttributeKey.stringKey("operation.outcome")));
            assertEquals(io.opentelemetry.api.trace.StatusCode.ERROR,failed.getStatus().getStatusCode());
        }finally{workers.shutdown();}
    }
    /** Records only what the diagnostic hook is allowed to carry: fixed enums, names, counts. */
    static final class RecordingAdmission implements com.tianmu.agent.evaluation.admission.EvaluationFeeGate.Admission {
        final List<com.tianmu.agent.evaluation.admission.EvaluationFeeGate.ToolRejection> rejections=new ArrayList<>();
        final List<String> corrections=new ArrayList<>();
        final List<String> stops=new ArrayList<>();
        public void toolRejected(com.tianmu.agent.evaluation.admission.EvaluationFeeGate.ToolRejection rejection){rejections.add(rejection);}
        public void toolCorrected(String runId,String tool,String phase,int correction){corrections.add(tool+"|"+phase+"|"+correction);}
        public void toolStopped(String runId,String tool,String phase,String code,int corrections){stops.add(tool+"|"+phase+"|"+code+"|"+corrections);}
        public com.tianmu.agent.evaluation.admission.EvaluationFeeGate.Reservation admitChat(String model,String host,long bytes,int max){return null;}
        public com.tianmu.agent.evaluation.admission.EvaluationFeeGate.Reservation admitVideo(String provider,String path){return null;}
    }
    @Test void memberSchemaRefusalNamesTheSecondMemberFromTheDecisionPoint(){
        var recorder=new RecordingAdmission();
        try(var f=new HarnessLifecycleTest.Fixture()){
            var run=f.run();run.execution().activateSkill("video-metrics");var turns=new AtomicInteger();
            com.tianmu.agent.evaluation.admission.EvaluationFeeGate.install(recorder);
            try{
                f.execute(run,context->{
                    if(turns.getAndIncrement()==0){var good=call(1);
                        var bad=new ToolCall("query_video_metrics",Map.of("video_id",1001,"date","not-a-date","metric","bullet_count"),"bad","batch-1");
                        return new Decision(Kind.TOOL,good,null,null,List.of(bad));}
                    return Decision.clarify("请补充日期");
                });
            }finally{com.tianmu.agent.evaluation.admission.EvaluationFeeGate.clear();}
            assertEquals(1,recorder.rejections.size());
            var row=recorder.rejections.get(0);
            assertEquals("query_video_metrics",row.tool(),"the second member, not the first");
            assertEquals("BATCH",row.phase());
            assertEquals("INVALID_ARGUMENTS",row.code());
            assertEquals("BATCH_MEMBER_SCHEMA",row.failureClass());
            assertEquals(List.of("date"),row.paths());
            assertEquals(List.of("DATE"),row.problems());
            assertEquals(1,row.issueCount());
            assertFalse(row.issuesTruncated());
            assertFalse(row.handlerExecuted());
            assertEquals(List.of("query_video_metrics|BATCH|1"),recorder.corrections);
            assertTrue(recorder.stops.isEmpty());
            assertEquals(0,f.queries.get());
        }
    }
    @Test void groupRefusalIsRecordedAsTheWholeBatchNotTheFirstTool(){
        var recorder=new RecordingAdmission();
        try(var f=new HarnessLifecycleTest.Fixture()){
            var run=f.run();run.execution().activateSkill("audience-report");var turns=new AtomicInteger();
            com.tianmu.agent.evaluation.admission.EvaluationFeeGate.install(recorder);
            try{
                f.execute(run,context->turns.getAndIncrement()==0?mixed(1):Decision.clarify("请补充重点"));
            }finally{com.tianmu.agent.evaluation.admission.EvaluationFeeGate.clear();}
            assertEquals(1,recorder.rejections.size());
            var row=recorder.rejections.get(0);
            assertEquals(com.tianmu.agent.tool.ToolDispatcher.BATCH_GROUP_TOOL,row.tool());
            assertEquals("*batch*",row.tool());
            assertEquals("BATCH_GROUP",row.phase());
            assertEquals("INVALID_TOOL_BATCH",row.code());
            assertEquals("BATCH_GROUP",row.failureClass());
            assertTrue(row.paths().isEmpty());
            assertTrue(row.problems().isEmpty());
            assertEquals(0,row.issueCount());
            assertFalse(row.handlerExecuted());
            assertEquals(List.of("*batch*|BATCH_GROUP|1"),recorder.corrections);
            assertTrue(recorder.stops.isEmpty());
        }
    }
    @Test void exhaustedBatchCorrectionsStopWithTheSameContextTheyWereRefusedWith(){
        var recorder=new RecordingAdmission();
        try(var f=new HarnessLifecycleTest.Fixture()){
            var run=f.run();run.execution().activateSkill("audience-report");var turns=new AtomicInteger();
            com.tianmu.agent.evaluation.admission.EvaluationFeeGate.install(recorder);
            try{
                f.execute(run,context->mixed(turns.incrementAndGet()));
            }finally{com.tianmu.agent.evaluation.admission.EvaluationFeeGate.clear();}
            assertEquals("TOOL_FAILURE_LIMIT",run.snapshot().errorCode());
            assertEquals(3,recorder.rejections.size());
            assertEquals(List.of("*batch*|BATCH_GROUP|1","*batch*|BATCH_GROUP|2"),recorder.corrections);
            assertEquals(List.of("*batch*|BATCH_GROUP|TOOL_FAILURE_LIMIT|2"),recorder.stops);
        }
    }
}
