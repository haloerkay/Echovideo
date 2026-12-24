package com.tianmu.agent.runtime.control;

import java.time.Instant;
import com.tianmu.agent.core.CallIntent;

/** Do not serialize into prompts. Adapters should apply this deadline and register request cancellation. */
public record CallControl(Instant deadline, CancellationToken cancellation, ModelBudget budget, Runnable externalCallStarted, java.util.function.Consumer<String> textOutput,Runnable dispatchBarrier, com.tianmu.agent.core.ExecutionPolicySnapshot.Context frozenContext, CallIntent intent) {
    public CallControl(Instant deadline,CancellationToken cancellation,ModelBudget budget,Runnable started,
                       java.util.function.Consumer<String> sink,Runnable barrier,
                       com.tianmu.agent.core.ExecutionPolicySnapshot.Context context) {
        this(deadline,cancellation,budget,started,sink,barrier,context,CallIntent.PROTECTED);
    }
    public CallControl withIntent(CallIntent value) {
        return new CallControl(deadline,cancellation,budget,externalCallStarted,textOutput,dispatchBarrier,frozenContext,value);
    }
    public CallControl(Instant deadline, CancellationToken cancellation, ModelBudget budget, Runnable externalCallStarted, java.util.function.Consumer<String> textOutput,Runnable dispatchBarrier) { this(deadline,cancellation,budget,externalCallStarted,textOutput,dispatchBarrier,null); }

    public CallControl(Instant deadline,CancellationToken cancellation,ModelBudget budget,Runnable started,java.util.function.Consumer<String> sink){this(deadline,cancellation,budget,started,sink,()->{});}
    public CallControl(Instant deadline,CancellationToken cancellation,ModelBudget budget,Runnable started){this(deadline,cancellation,budget,started,null);}
    public CallControl withTextOutput(java.util.function.Consumer<String> sink){return new CallControl(deadline,cancellation,budget,externalCallStarted,sink,dispatchBarrier,frozenContext,intent);}
    public CallControl withDispatchBarrier(Runnable barrier){return new CallControl(deadline,cancellation,budget,externalCallStarted,textOutput,barrier,frozenContext,intent);}
    public CallControl withContextPolicy(com.tianmu.agent.core.ExecutionPolicySnapshot.Context context){return new CallControl(deadline,cancellation,budget,externalCallStarted,textOutput,dispatchBarrier,context,intent);}
    public void beforeDispatch(){checkpoint();dispatchBarrier.run();checkpoint();}
    public CallControl {
        java.util.Objects.requireNonNull(deadline); java.util.Objects.requireNonNull(cancellation);
        java.util.Objects.requireNonNull(budget); java.util.Objects.requireNonNull(externalCallStarted);
        java.util.Objects.requireNonNull(dispatchBarrier);
    }
    /** Explicit standalone execution, used outside a managed run. */
    public CallControl(Instant deadline, CancellationToken cancellation) {
        this(deadline, cancellation, new ModelBudget(0, 8192), () -> {});
    }
    public CallControl withBudget(ModelBudget value) { return new CallControl(deadline, cancellation, value, externalCallStarted,textOutput,dispatchBarrier,frozenContext,intent); }
    public CallControl withDeadline(Instant limit) {
        return new CallControl(limit.isBefore(deadline) ? limit : deadline, cancellation, budget,
                externalCallStarted, textOutput, dispatchBarrier, frozenContext,intent);
    }
    public void checkpoint() { cancellation.checkpoint(); }
}
