package com.tianmu.agent.model.deepseek;

import java.time.Duration;
import java.time.Instant;
import java.util.*;
import com.tianmu.agent.core.*;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.harness.trace.TraceAttributes;
import io.opentelemetry.api.trace.Span;

/** Relative monotonic clock. No text is retained. Transport heartbeats do not indicate generation. */
final class StreamTiming {
    private final long start;
    private long headers=-1, first=-1, last=-1, reasoning=-1, answer=-1, maxIdle;
    private boolean tool;

    StreamTiming(long start) { this.start=start; }

    static boolean enabled(CallControl control) {
        var options = CallPolicy.of(control.frozenContext());
        return options!=null && options.timing()!=AdaptivePolicy.Dynamic.OFF;
    }

    void headers(long nanos) { headers=elapsed(nanos); }
    private long elapsed(long nanos) { return Math.max(0L,(nanos-start)/1_000_000); }

    void progress(String kind,long nanos) {
        long now=elapsed(nanos);
        if (first<0) first=now;
        if (last>=0) maxIdle=Math.max(maxIdle,now-last);
        last=now;
        if ("reasoning".equals(kind) && reasoning<0) reasoning=now;
        if (!"reasoning".equals(kind) && answer<0) answer=now;
        if ("tool".equals(kind)) tool=true;
    }

    Map<String,Object> metrics(long nanos, boolean detailed, String outcome) {
        var values=new LinkedHashMap<String,Object>();
        long end=elapsed(nanos);
        long idle=last<0?0:Math.max(maxIdle,end-last);
        values.put("time.stop_source",outcome);
        values.put("time.deadline_phase",headers<0?"HEADERS":first<0?"SEMANTIC":
                answer<0?"REASONING":tool?"TOOL":"CONTENT");
        values.put("time.slow_headers",(headers<0?end:headers)>=3000);
        if (headers>=0) values.put("time.slow_semantic",(first<0?end:first)-headers>=2000);
        if (first>=0) {
            values.put("time.first_semantic_ms",first);
            values.put("time.max_idle_ms",idle);
            values.put("time.slow_idle",idle>=5000);
        }
        if (reasoning>=0) values.put("time.slow_reasoning",(answer<0?end:answer)-reasoning>=(detailed?6000:1500));
        return values;
    }

    void finish(CallControl control, boolean complete) {
        long left=Duration.between(Instant.now(),control.deadline()).toMillis();
        String outcome=complete?"RECEIVED":control.cancellation().cancelled()?control.cancellation().reason().name():
                left<=1?"DEADLINE":"INTERRUPTED";
        var values=metrics(System.nanoTime(),control.intent()==CallIntent.LONG_ANSWER,outcome);
        values.put("time.near_deadline",left<2000);
        TraceAttributes.apply(Span.current(),values);
    }
}
