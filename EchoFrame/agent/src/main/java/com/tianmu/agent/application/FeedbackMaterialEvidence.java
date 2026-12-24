package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.TaskTypes.PreparedTask;
import com.tianmu.agent.feedback.*;
import com.tianmu.agent.runtime.RunState;
import java.util.*;

/** Current-run material references expose statistics only, not source or representative bodies. */
public final class FeedbackMaterialEvidence {
    private static final String TOOL = "prepare_feedback_materials";
    private static final String VIDEO = "analyze_video_content";
    private FeedbackMaterialEvidence(){}
    public static ToolResult bind(RunState run,FeedbackJobStore.Job job,FeedbackCompression.Material material){
        var data=new LinkedHashMap<String,Object>(material.summary());
        if (material.eligibleCounts().total() == 0) data.putAll(FeedbackChatSummary.emptyCounts(material.rawCounts()));
        data.put("job_id",job.id().toString());data.put("snapshot_hash",material.manifest().sha256());
        var evidence=register(run,run.execution().evidence(),job.request().query().videoId(),data);
        var facts=evidence.lookup().data();
        return FeedbackChatSummary.emptyMessage(facts)
                .map(text -> emptyReceipt(TOOL,evidence,text))
                .orElseGet(() -> new ToolResult(TOOL,Map.of("status","READY","materials_id",evidence.id(),"summary",facts),evidence.id()));
    }

    public static boolean pureReport(PreparedTask task) {
        return task != null && "audience.report".equals(task.specification().type())
                && task.specification().reading().reportRequired() && !task.specification().reading().textSources().isEmpty()
                && !com.tianmu.agent.preparation.VideoContentTask.explicitlyRequested(task.originalQuery())
                && !com.tianmu.agent.preparation.VideoContentTask.explicitlyRequested(task.query());
    }

    public static ToolResult bindScreening(RunState run, com.tianmu.agent.runtime.store.EvidenceStore store, long videoId, FeedbackPreparationService.Screening screening) {
        var data=new LinkedHashMap<>(FeedbackChatSummary.emptyCounts(screening.raw()));
        data.put("job_id",screening.jobId().toString());data.put("snapshot_hash",screening.snapshotHash());
        data.put("screened_before_vision",true);
        var evidence=register(run,store,videoId,data);
        return emptyReceipt(VIDEO,evidence,FeedbackChatSummary.emptyMessage(evidence.lookup().data()).orElseThrow());
    }

    private static Evidence register(RunState run, com.tianmu.agent.runtime.store.EvidenceStore store, long videoId, Map<String,Object> data) {
        var facts=new LookupFacts(TOOL,LookupFacts.normalize(data),Set.of(videoId));
        return store.snapshot().values().stream().filter(e -> e.lookup()!=null && e.lookup().operation().equals(TOOL) && e.lookup().data().equals(facts.data())).findFirst()
                .orElseGet(() -> {var e=new Evidence("ev_"+UUID.randomUUID(),run.id,run.owner,null,null,null,null,null,null,facts);store.put(e);return e;});
    }

    private static ToolResult emptyReceipt(String tool,Evidence evidence,String text) {
        var data=new LinkedHashMap<String,Object>(Map.of("status","NO_FEEDBACK","evidence_id",evidence.id(),
                "summary",evidence.lookup().data(),"chat_summary",text));
        if (TOOL.equals(tool)) data.put("materials_id",evidence.id());
        return new ToolResult(tool,data,evidence.id());
    }

    public static boolean requiresVideo(PreparedTask task) {
        return task.specification().reading().includes(AnalysisContract.Source.VIDEO) && !pureReport(task);
    }

    public static String message(Evidence item) {
        return FeedbackChatSummary.emptyMessage(item.lookup().data()).orElseThrow();
    }

    public static boolean matches(PreparedTask task, Answer answer, Evidence item, Map<String,Evidence> evidence) {
        if (answer == null || !answer.evidenceIds().contains(item.id())) return false;
        if (!requiresVideo(task)) return answer.evidenceIds().equals(List.of(item.id())) && message(item).equals(answer.text());
        var video = ((TaskConditions.Report)task.specification().typed()).query().videoId();
        var visual = answer.evidenceIds().stream().filter(id -> !id.equals(item.id())).map(evidence::get).toList();
        return answer.text().startsWith(message(item)+"\n\n") && !visual.isEmpty()
                && visual.stream().allMatch(e -> e!=null && e.videoContent()!=null && e.videoContent().videoId()==video
                        && e.runId().equals(task.runId()) && e.owner().equals(task.scope()));
    }

    /** Only the current task's recorded, complete material result can establish an empty window. */
    public static Optional<Evidence> empty(PreparedTask task, List<ToolExchange> exchanges,
                                           Set<String> artifacts, Map<String, Evidence> evidence) {
        if (task == null || !artifacts.isEmpty() || task.specification().reading() == null
                || !task.specification().reading().reportRequired() || !AnalysisExecutionPolicy.permits(TOOL, task.specification())
                || !(task.specification().typed() instanceof TaskConditions.Report report)) return Optional.empty();
        for (var exchange : exchanges) {
            var receipt = exchange.result();
            var id = receipt.evidenceId();
            boolean screening = VIDEO.equals(receipt.tool()) && pureReport(task);
            if ((!TOOL.equals(receipt.tool()) && !screening) || !receipt.tool().equals(exchange.call().name()) || id == null
                    || receipt.pending() != null || !FeedbackChatSummary.isEmptyReceipt(receipt)) continue;
            var item = evidence.get(id);
            if (item == null || !item.runId().equals(task.runId()) || !item.owner().equals(task.scope())) continue;
            var lookup = item.lookup();
            if (lookup != null && TOOL.equals(lookup.operation()) && lookup.videoIds().equals(Set.of(report.query().videoId()))
                    && lookup.data().equals(receipt.data().get("summary"))
                    && screening == Boolean.TRUE.equals(lookup.data().get("screened_before_vision")))
                return Optional.of(item);
        }
        return Optional.empty();
    }
}
