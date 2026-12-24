package com.tianmu.agent.model.deepseek;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AdaptivePolicy.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class AdaptiveWindowTest {
    private AdaptivePolicy settings(Window window,int tokens) {
        return new AdaptivePolicy(Routing.ADAPTIVE,Scope.ENFORCE,Projection.SCOPED,window,tokens,128,"utf8-upper-v1",false);
    }
    @Test void observeDoesNotBlock() {
        ModelWindow.check(settings(Window.OBSERVE,0),100000,16384);
    }
    @Test void finalBytesReserveOutputIncludingSafety() {
        var p=settings(Window.ENFORCE,4096);
        ModelWindow.check(p,2944,1024);
        assertEquals("MODEL_CONTEXT_TOO_LARGE",assertThrows(AgentException.class,()->ModelWindow.check(p,2945,1024)).code());
        assertThrows(AgentException.class,()->ModelWindow.check(p,Integer.MAX_VALUE,1024));
    }
    @Test void missingWindowFailsConfiguration(){
        assertThrows(IllegalArgumentException.class,()->settings(Window.ENFORCE,0));
    }
}
