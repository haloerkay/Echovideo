package com.tianmu.agent.runtime;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.trace.*;
import com.tianmu.agent.tool.ToolDispatcher;
import org.springframework.stereotype.Component;
import org.springframework.beans.factory.annotation.*;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import java.util.*;
import java.util.concurrent.*;

/** Native bounded dispatch + ordered settlement. Reference: DeepSeek tools/batch.ts fcc0ad462172.
 * No handler owns the parent exchange list. Actual workers retain capacity until IO has stopped. */
@Component
@org.springframework.boot.context.properties.EnableConfigurationProperties(com.tianmu.agent.runtime.control.ToolParallelPolicy.class)
public final class ToolBatchExecutor {
    public record Result(ToolCall call,ToolDispatcher.Branch branch,ToolResult result,boolean success){}
    @Autowired(required=false) private ToolBatchLedger ledger;
    private final RuntimeHarness harness;private final ThreadPoolTaskExecutor workers;private final boolean enabled;private final int parallelism;
    public ToolBatchExecutor(RuntimeHarness harness, ThreadPoolTaskExecutor workers, boolean enabled, int parallelism) {
        this(harness, workers, new com.tianmu.agent.runtime.control.ToolParallelPolicy(enabled, parallelism));
    }
    @Autowired
    public ToolBatchExecutor(RuntimeHarness harness,@Qualifier("toolBatchWorkers") ThreadPoolTaskExecutor workers,
            com.tianmu.agent.runtime.control.ToolParallelPolicy policy){
        this.harness=harness;this.workers=workers;this.enabled=policy.enabled();this.parallelism=policy.perRun();
    }
    public boolean accepts(List<ToolCall> calls,RunState run,ToolDispatcher tools){return enabled && parallelism>1 && calls.stream().allMatch(c->tools.parallelSafe(c,run));}
    public List<Result> execute(RunState run,List<ToolCall> calls,ToolDispatcher tools){
        return execute(run, calls, tools, 0);
    }
    List<Result> execute(RunState run, List<ToolCall> calls, ToolDispatcher tools, int offset) {
        var branches=calls.stream().map(c->tools.branch(c,run)).toList();
        var done=new LinkedBlockingQueue<Integer>();var futures=new ArrayList<FutureTask<Result>>();var submitted=new ArrayList<Runnable>();
        var results=new Result[calls.size()];int next=0,active=0,completed=0;
        try{
            while(completed<calls.size()){
                run.checkpoint();
                while(next<calls.size() && active<parallelism){
                    int index=next++;int callIndex=offset+index;var call=calls.get(index);var branch=branches.get(index);
                    var task=new FutureTask<Result>(()->{
                        var value=harness.stage(run,"agent.tool",null,null,
                            Map.of("tool.name",call.name(),"tool.batch_index",callIndex,"tool.execution_mode","PARALLEL","tool.call_id",call.providerCallId()==null?"batch-"+callIndex:call.providerCallId(),"tool.native_group_id",Objects.toString(call.providerGroupId(),""),"tool.batch_id",ToolBatchLedger.id(run)),()->{
                        run.checkpoint();TraceDetails.input(call);
                        var cached = ledger == null ? null : ledger.replay(run, callIndex);
                        ToolResult result;
                        try {
                            result = cached == null ? branch.execute() : cached;
                        } catch (AgentException failure) {
                            result = ToolDispatcher.failureFeedback(call.name(), failure, true);
                        }
                        branch.validate(result);
                        TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(), Map.of(
                                "tool.success", !result.data().containsKey("error_code"),
                                "tool.has_evidence", result.evidenceId() != null, "tool.replay", cached != null));
                        if (result.data().get("error_code") instanceof String code)
                            TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(), Map.of("tool.error_code", code));
                        TraceDetails.output(result);
                        return result;
                    });
                        return new Result(call,branch,value,!value.data().containsKey("error_code"));
                    });
                    Runnable wrapped=harness.contextual(()->{try{task.run();}finally{done.offer(index);}});
                    futures.add(task);submitted.add(wrapped);
                    try{workers.execute(wrapped);}catch(RejectedExecutionException e){task.cancel(false);throw new AgentException("CALL_CAPACITY_EXCEEDED","Tool batch workers are full");}
                    active++;
                }
                Integer index=done.poll(100,TimeUnit.MILLISECONDS);if(index==null)continue;
                try{results[index]=futures.get(index).get();}
                catch(ExecutionException e){if(e.getCause() instanceof AgentException a)throw a;throw new AgentException("TOOL_ERROR","Isolated tool failed");}
                active--;completed++;
            }
            run.checkpoint();return List.of(results);
        }catch(InterruptedException e){Thread.currentThread().interrupt();throw new AgentException("CANCELLED","Tool batch interrupted");}
        finally{
            for(int i=0;i<futures.size();i++)if(!futures.get(i).isDone()){futures.get(i).cancel(true);workers.getThreadPoolExecutor().remove(submitted.get(i));}
        }
    }
}
