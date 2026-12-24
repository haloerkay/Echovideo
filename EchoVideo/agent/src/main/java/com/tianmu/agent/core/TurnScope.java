package com.tianmu.agent.core;

import java.util.*;
import com.tianmu.agent.core.MemoryTypes.*;

/** Visible range only. Authority remains with the live ledgers. */
public record TurnScope(Topic topic, Resource resource, long historyFloor, long memoryVersion, UUID anchorRunId,
                        boolean explicitHistory) {
    public enum Topic { NEW, CONTINUE, RESET, UNCERTAIN }
    public enum Resource { NONE, PAGE, EXPLICIT, INHERITED, LOOKUP, CONFLICT }
    public TurnScope {
        Objects.requireNonNull(topic);
        Objects.requireNonNull(resource);
        if (historyFloor<0) throw new IllegalArgumentException("Invalid message floor");
    }
    public static long sequence(long turn) { return Math.subtractExact(Math.multiplyExact(turn,2),1); }
    public static long boundary(List<Message> history) {
        long floor=0,last=0;
        for(var m:history) {
            if(m.sequence()>last+1 || "user".equals(m.role()) && ConversationTopics.switchesTopic(m.text()))floor=m.sequence();
            last=m.sequence();
        }
        return floor;
    }
    public View filter(View view,boolean light) {
        boolean reset=topic==Topic.RESET || resource==Resource.CONFLICT;
        long floor=Math.max(view.historyFloor(),historyFloor);
        var recent=light || reset ? List.<Message>of() : view.recent().stream().filter(m->m.sequence()>=floor).toList();
        var segments=light || reset ? List.<Compaction>of() : view.compaction().stream().filter(c->c.fromSequence()>=floor).toList();
        return new View(view.version(),light || reset || floor>0 ? "" : view.olderSummary(),recent,
                !light && !reset && view.truncated(),light?null:view.environment(),light?null:view.focus(),
                light || reset ? List.of() : view.persistent().stream()
                        .filter(item->floor==0 || "USER".equals(item.scope()) && "PREFERENCE".equals(item.kind()))
                        .toList(),segments,floor);
    }
}
