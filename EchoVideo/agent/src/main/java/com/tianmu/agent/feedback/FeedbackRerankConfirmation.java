package com.tianmu.agent.feedback;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.VideoContent;
import java.util.*;

/** Validates the evidence-only report without expanding bucket membership. */
public final class FeedbackRerankConfirmation {
    private static final int SMALL_SAMPLE_THRESHOLD=15;
    public static final String CONFIRMATION_TOPIC_LIMIT = "CONFIRMATION_TOPIC_LIMIT";
    public static final String CONFIRMATION_SCHEMA_INVALID = "CONFIRMATION_SCHEMA_INVALID";
    public static final String CONFIRMATION_VALIDATION_EMPTY = "CONFIRMATION_VALIDATION_EMPTY";
    public static final String CONFIRMATION_KIND_INVALID = "CONFIRMATION_KIND_INVALID";
    public static final String CONFIRMATION_TEXT_TOO_LONG = "CONFIRMATION_TEXT_TOO_LONG";
    private FeedbackRerankConfirmation(){}

    public static AgentException correction(String issue) {
        return new FeedbackCorrectionException(
                new FeedbackModels.Correction(List.of(), List.of(), List.of(), List.of(), issue),
                "Correct " + issue + " and resubmit valid confirmation topics");
    }

    public static boolean smallSample(List<FeedbackModels.Group> groups){
        // Each eligible group is one classified, deduplicated expression. Attached replies are context.
        long expressions=0, records=0;
        for(var group:groups){
            if(group.author() || FeedbackTextQuality.lowInformation(group.text()))continue;
            expressions++;
            records+=group.messages();
            if(expressions>=SMALL_SAMPLE_THRESHOLD && records>=SMALL_SAMPLE_THRESHOLD)return false;
        }
        return true;
    }

    public static int maxTopics(List<FeedbackModels.Group> groups){return smallSample(groups)?2:5;}

    public static List<Long> matchedFrame(VideoContent.Facts video,List<Long> frameMs){
        if(video==null || frameMs.size()!=1)return List.of();
        long at=frameMs.get(0);
        return video.sampledAtMs().contains(at) && video.moments().stream().anyMatch(moment->moment.atMs()==at)
                ?List.of(at):List.of();
    }
    public static Map<String,Object> modelEvidence(FeedbackModels.Group group){
        var row=new LinkedHashMap<String,Object>();
        row.put("expressionId",group.id());row.put("groupId",group.candidateCluster());row.put("source",group.source());
        row.put("text",group.text());row.put("context",group.replyContext());
        row.put("playbackMs",group.playbackMs());row.put("exactMessages",group.messages()-group.replies().size());
        row.put("likes",group.likes());row.put("likesAvailable",group.likes()!=null);
        row.put("replies",group.replies());
        if(!group.replies().isEmpty()){
            var replyIds=group.replies().stream().map(FeedbackModels.Reply::id).collect(java.util.stream.Collectors.toSet());
            row.put("rootCommentIds",group.originalIds().stream().filter(id->!replyIds.contains(id)).toList());
        }
        return Collections.unmodifiableMap(row);
    }

    public static List<Map<String,Object>> confirmationEvidence(List<FeedbackModels.Group> groups){
        var rows=new ArrayList<Map<String,Object>>();
        for(var group:groups){
            var row=new LinkedHashMap<>(modelEvidence(group));
            row.put("expressionId","E"+(rows.size()+1));
            row.put("groupId",confirmationGroup(group));
            rows.add(Collections.unmodifiableMap(row));
        }
        return List.copyOf(rows);
    }

    public static String confirmationGroup(FeedbackModels.Group group){
        // The existing prompt treats D-prefixed material as individually readable evidence.
        return FeedbackCompression.INDEPENDENT_GROUP.equals(group.candidateCluster())?"DU":group.candidateCluster();
    }

    public static long modelRecordCount(List<FeedbackModels.Group> groups){
        return groups.size()+groups.stream().mapToLong(group->group.replies().size()).sum();
    }

    public static ResultNode validate(String workId,FeedbackModels.Input input,List<FeedbackModels.Proposal> proposals){
        if(proposals.size()>maxTopics(input.groups())){
            com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                    Map.of("model.validation_error", CONFIRMATION_TOPIC_LIMIT));
            throw correction(CONFIRMATION_TOPIC_LIMIT);
        }
        var groups=new HashMap<String,FeedbackModels.Group>();
        for(var group:input.groups()){
            if(groups.putIfAbsent(group.id(),group)!=null)throw new IllegalArgumentException("Duplicate evidence ID");
        }
        var topics=new ArrayList<Topic>();
        var accepted=new ArrayList<Set<String>>();
        var titles=new HashSet<String>();
        boolean direct = input.groups().stream().allMatch(g -> g.candidateCluster()!=null && g.candidateCluster().startsWith("D"));
        for(var proposal:proposals){
            boolean noise = proposal.kind() == TopicKind.INTERACTION_NOISE;
            if (noise && topics.stream().anyMatch(Topic::interactionNoise)) continue;
            var ids=new LinkedHashSet<>(proposal.members());
            var selection=proposal.selection();
            var single = ids.size()==1 ? groups.get(ids.iterator().next()) : null;
            boolean independent = single!=null && FeedbackCompression.INDEPENDENT_GROUP.equals(single.candidateCluster());
            if(ids.size()<((direct || independent)?1:2) || ids.size()!=proposal.members().size() || !groups.keySet().containsAll(ids)
                    || selection==null || selection.representativeIds().isEmpty() || selection.representativeIds().size()>3
                    || new HashSet<>(selection.representativeIds()).size()!=selection.representativeIds().size()
                    || !ids.containsAll(selection.representativeIds())
                    || !within(proposal.title(),24) || !within(proposal.observation(),120) || !optional(proposal.recommendation(),80)
                    || accepted.stream().anyMatch(previous->previous.containsAll(ids) || ids.containsAll(previous))
                    || ids.stream().allMatch(id->FeedbackTextQuality.lowInformation(groups.get(id).text()))
                    || !titles.add(proposal.title().strip()))continue;
            var sources=ids.stream().map(groups::get).toList();
            String observation=proposal.observation();
            if(FeedbackNarrativePolicy.overstatesEvidence(observation,sources)){
                // Keep the confirmed membership, never the unsupported generalization.
                observation=selection.representativeIds().stream().map(groups::get)
                        .filter(group->!group.author() && !FeedbackTextQuality.lowInformation(group.text()))
                        .map(FeedbackModels.Group::text)
                        .filter(text->text.lines().count()==1 && !text.contains("「") && !text.contains("」"))
                        .map(text->"留言举例：「"+text+"」").filter(text->within(text,120))
                        .findFirst().orElse(observation);
            }
            FeedbackNarrativePolicy.validateSourceProse(sources,List.of(proposal),
                    proposal.title(),observation,proposal.recommendation());
            var verifiedSelection=new Selection(selection.representativeIds(),noise ? List.of() : matchedFrame(input.video(),selection.frameMs()),
                    selection.coherence(),selection.distinct(),selection.reason());
            long count=ids.stream().flatMap(id->groups.get(id).originalIds().stream()).distinct().count();
            topics.add(new Topic(workId+":T"+(topics.size()+1),noise ? "观众互动刷屏" : proposal.title().strip(),
                    noise ? "部分留言集中在抽奖、求中奖或引流互动。" : observation,
                    noise ? "" : proposal.recommendation(),List.copyOf(ids),count,0,verifiedSelection,"","","",proposal.kind()));
            accepted.add(ids);
        }
        if(!proposals.isEmpty() && topics.isEmpty()){
            com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),
                    Map.of("model.validation_error", CONFIRMATION_VALIDATION_EMPTY));
            throw correction(CONFIRMATION_VALIDATION_EMPTY);
        }
        return new ResultNode(workId,WorkKind.CLASSIFY,topics,topics.stream().mapToLong(Topic::messages).sum(),0);
    }

    private static boolean optional(String value,int limit){
        return value!=null && value.codePointCount(0,value.length())<=limit;
    }
    private static boolean within(String value,int limit){
        return value!=null && !value.isBlank() && value.codePointCount(0,value.length())<=limit;
    }
}
