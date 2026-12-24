package com.tianmu.agent.application;

import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.store.ConversationStore;
import java.util.Map;
import org.springframework.stereotype.Component;

/** Application-owned ordering of durable history, source boundaries, recall and compaction. */
@Component
public final class ContextLifecycle {
    private final ConversationStore conversations;
    private final RuntimeHarness harness;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private TranscriptChatService transcriptChat;
    public boolean boundedContent(RunState run){return transcriptChat!=null && transcriptChat.protects(run);}
    @org.springframework.beans.factory.annotation.Autowired(required=false) private com.tianmu.agent.memory.MemoryRecallService recall;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private com.tianmu.agent.memory.CompactionService compaction;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private com.tianmu.agent.memory.MemoryLedger ledger;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private com.tianmu.agent.memory.MemoryHostService hostMemory;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private com.tianmu.agent.memory.MemoryConsolidation learning;
    public java.util.Optional<com.tianmu.agent.core.AgentTypes.Answer> memoryRequest(RunState run){
        if(transcriptChat!=null && transcriptChat.needsNewAnchor(run))return java.util.Optional.of(new com.tianmu.agent.core.AgentTypes.Answer("这次片段解释暂不复用上一轮内容。请在视频页停到要讨论的位置，再说“解释当前片段”，或明确指定播放区间和问题。",java.util.List.of()));
        if(hostMemory!=null){var overview=hostMemory.answer(run);if(overview.isPresent())return overview;}
        if(learning==null || !com.tianmu.agent.memory.MemoryIntent.save(run.message,run.memory().recent()))return java.util.Optional.empty();
        var receipt=harness.stage(run,"agent.memory.request",null,null,Map.of("memory.trigger_reason","EXPLICIT_REQUEST"),()->learning.requestSave(run));
        if(!com.tianmu.agent.memory.MemoryIntent.exclusive(run.message))return java.util.Optional.empty();
        return java.util.Optional.of(new com.tianmu.agent.core.AgentTypes.Answer("收到，已加入后台记忆整理，会结合前文保存适合长期保留的信息。",java.util.List.of()));
    }
    public boolean memoryManagement(String query){return hostMemory!=null && com.tianmu.agent.memory.MemoryIntent.management(query);}
    public ContextLifecycle(ConversationStore conversations, RuntimeHarness harness) {
        this.conversations=conversations;this.harness=harness;
    }
    public void begin(RunState run) {
        if(recall!=null)recall.begin(run);
        if(compaction!=null)compaction.begin(run);
    }
    public void load(RunState run) {
        if(conversations!=null)run.memory(harness.stage(run,"agent.memory.load",null,null,Map.of(),()->conversations.memory(run)));
        if(boundedContent(run)){transcriptChat.project(run);return;}
        var plan=com.tianmu.agent.memory.MemoryRecallPlan.of(run.message);
        boolean overview=hostMemory!=null && hostMemory.handles(run);
        if(ledger!=null && !overview)run.memory(run.memory().withRecent(ledger.inherit(run,run.memory().recent())));
        else if(recall!=null && !overview)recall.inherit(run);
        if(compaction!=null)compaction.apply(run);
    }
    public void restrict(RunState run) {
        var request=run.preparedRequest();
        if(request!=null && request.decision()!=null)
            run.memory(request.decision().scope().filter(run.memory(),request.light()));
    }
    public void recall(RunState run) { if(boundedContent(run)){transcriptChat.project(run);return;} if(recall!=null)recall.recall(run); }
    public void bindFocus(RunState run,com.tianmu.agent.core.TaskTypes.Specification specification) {
        var focus=run.memory().focus();
        if(focus==null)return;
        String referenceVideoId=focus.referenceVideoId();
        if(referenceVideoId==null || referenceVideoId.isBlank()) {
            String resolved=resolvedVideoId(specification);
            if(resolved!=null)referenceVideoId=resolved;
        }
        var updated=new com.tianmu.agent.core.MemoryTypes.Focus(focus.request(),focus.sourceRunId(),referenceVideoId,specification,run.memory().historyFloor());
        run.memory(run.memory().withContext(run.memory().environment(),updated));
        if(conversations!=null)conversations.focus(run,updated);
    }
    private static String resolvedVideoId(com.tianmu.agent.core.TaskTypes.Specification specification) {
        if(specification==null)return null;
        Object raw=specification.conditions().get("video_id");
        if(raw instanceof Number number && number.longValue()>0)return String.valueOf(number.longValue());
        if(raw instanceof String text) {
            String trimmed=text.strip();
            if(trimmed.matches("[1-9]\\d*"))return trimmed;
        }
        return null;
    }
    public void resume(RunState run,boolean direct) {
        if(boundedContent(run)){transcriptChat.project(run);transcriptChat.verify(run);return;}
        if(recall!=null){recall.begin(run);if(direct)recall.verify(run);else recall.restore(run);}
        if(compaction!=null){compaction.begin(run);if(!direct)compaction.apply(run);}
    }
}
