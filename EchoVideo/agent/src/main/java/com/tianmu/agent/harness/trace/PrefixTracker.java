package com.tianmu.agent.harness.trace;

import java.util.*;

/** Per-run fingerprints only. No conversation text or private message fingerprint leaves this object. */
public final class PrefixTracker {
    private record Frame(String cohort,String tools,List<String> messages,List<Integer> sizes,List<String> segments){}
    private final Map<String,Frame> previous=new HashMap<>();
    private final Map<String,Map<String,String>> profiles=new HashMap<>();
    private long requestNumber;

    /** Static fields are compared independently. Never export their values or message digests. */
    public synchronized Map<String,Object> segments(String lane,Map<String,String> profile) {
        var last=profiles.put(lane,Map.copyOf(profile));
        var changed=new TreeSet<String>();
        if(last!=null)for(var key:profile.keySet())
            if(!Objects.equals(profile.get(key),last.get(key)))changed.add(key);
        String delta=last==null?"FIRST":changed.isEmpty()?"NONE":String.join("/",changed);
        return Map.of("prefix.phase",lane,"prefix.request_number",++requestNumber,
                "prefix.changed_fields",delta,"prefix.comparable",last!=null && changed.isEmpty());
    }
    public synchronized Map<String,Object> compare(String lane,String cohort,String tools,List<String> digests,
            List<Integer> sizes,List<String> segments) {
        var current=new Frame(cohort,tools,List.copyOf(digests),List.copyOf(sizes),List.copyOf(segments));
        var last=previous.put(lane,current);
        int common=0,bytes=0;
        boolean change=last!=null && !tools.equals(last.tools());
        String reason="FIRST_REQUEST",segment="NONE";
        if(last!=null){
            while(common<digests.size() && common<last.messages().size()
                    && digests.get(common).equals(last.messages().get(common))){
                bytes+=sizes.get(common++);
            }
            segment=common<segments.size()?segments.get(common):common<last.segments().size()?last.segments().get(common):"NONE";
            reason=change?"TOOL_CHANGE":!cohort.equals(last.cohort())?"PROFILE_CHANGE":
                    common==last.messages().size()?(common==digests.size()?"IDENTICAL":"APPEND"):"MESSAGE_CHANGE";
        }
        return Map.of("prefix.cohort",cohort,"prefix.first_changed_segment",segment,
                "prefix.change_reason",reason,"prefix.common_message_count",common,
                "prefix.common_content_bytes",bytes,"prefix.tool_schema_changed",change);
    }
}
