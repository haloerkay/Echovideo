package com.tianmu.agent.model.deepseek;

import com.tianmu.agent.harness.trace.PrefixTracker;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class StableRequestTest {
    @Test void orderMapsButPreserveArgumentsAndArrayOrder(){
        var map=new LinkedHashMap<String,Object>();
        map.put("z",List.of("b","a"));map.put("a","{  z: 1, a:2 }");
        var sorted=StableRequest.order(Map.of("tools",List.of(map)));
        assertEquals("{tools=[{a={  z: 1, a:2 }, z=[b, a]}]}",sorted.toString());
        assertEquals("z",map.keySet().iterator().next());
    }
    @Test void isolatesLanesAndRunsAndReportsOnlyStructuralChanges(){
        var t=new PrefixTracker();
        for(String lane:List.of("prep","main")){
            assertEquals("FIRST_REQUEST",t.compare(lane,"v","t",List.of("s","u"),List.of(3,4),
                    List.of("system","user")).get("prefix.change_reason"));
        }
        var diff=t.compare("main","v","t",List.of("s","b"),List.of(3,6),List.of("system","user"));
        assertEquals(3,diff.get("prefix.common_content_bytes"));assertEquals("user",diff.get("prefix.first_changed_segment"));
        assertEquals("TOOL_CHANGE",t.compare("main","v","t2",List.of("s"),List.of(3),List.of("system")).get("prefix.change_reason"));
    }

    @Test void separatePrefixBreaksAndStreamMilestones(){
        var tracker=new PrefixTracker();
        var original=Map.of("tools","a","thinking","x","model","m");
        assertFalse((boolean)tracker.segments("LOOP",original).get("prefix.comparable"));
        assertFalse((boolean)tracker.segments("PREPARATION",original).get("prefix.comparable"));
        assertTrue((boolean)tracker.segments("LOOP",original).get("prefix.comparable"));
        var changes=tracker.segments("LOOP",Map.of("tools","b","thinking","y","model","m"));
        assertEquals("thinking/tools",com.tianmu.agent.harness.trace.TraceAttributes.sanitize(changes).get("prefix.changed_fields"));
        var events=new LinkedHashMap<String,Long>();
        var output=new StringBuilder();
        var stream=new NativeSseResponse(new com.fasterxml.jackson.databind.ObjectMapper(),output::append)
                .observe((name,t)->assertNull(events.put(name,t)));
        stream.accept("{\"choices\":[{\"delta\":{\"reasoning_content\":\"private\"}}]}");
        assertFalse(events.containsKey("model.first_readable_ms"));
        assertEquals(events.get("model.first_token_ms"),events.get("model.first_reasoning_ms"));
        stream.accept("{\"choices\":[{\"delta\":{\"content\":\"  \"}}]}");
        assertFalse(events.containsKey("model.first_readable_ms"));
        stream.accept("{\"choices\":[{\"delta\":{\"content\":\"中文\"}}]}");
        stream.accept("[DONE]");
        assertEquals("中文",output.toString().strip());
        assertTrue(events.get("model.first_flush_ms")>=events.get("model.first_readable_ms"));
    }

}
