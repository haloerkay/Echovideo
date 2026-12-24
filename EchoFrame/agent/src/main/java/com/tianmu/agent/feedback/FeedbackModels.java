package com.tianmu.agent.feedback;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.VideoContent;
import com.tianmu.agent.runtime.control.CallControl;
import java.util.*;

/** Workers have no arbitrary tools. Semantic decisions and deterministic validation are separate. */
public interface FeedbackModels {
    record Reply(String id,String parentId,String text,Long likes,boolean excerpt) {
        public Reply(String id,String parentId,String text,Long likes){this(id,parentId,text,likes,false);}
    }
    record Group(String id, Source source, String text, String replyContext, boolean author, Long playbackMs,
                 long messages, List<String> originalIds,String candidateCluster,Long likes,List<Reply> replies) {
        public Group(String id,Source source,String text,String replyContext,boolean author,Long playbackMs,long messages,List<String> originalIds,String candidateCluster,Long likes){this(id,source,text,replyContext,author,playbackMs,messages,originalIds,candidateCluster,likes,List.of());}
        public Group(String id,Source source,String text,String replyContext,boolean author,Long playbackMs,long messages,List<String> originalIds,String candidateCluster){this(id,source,text,replyContext,author,playbackMs,messages,originalIds,candidateCluster,null);}
        public Group(String id,Source source,String text,String replyContext,boolean author,Long playbackMs,long messages,List<String> originalIds){this(id,source,text,replyContext,author,playbackMs,messages,originalIds,null);}
        public Group { originalIds = List.copyOf(originalIds);replies=replies==null?List.of():List.copyOf(replies); }
    }
    record Correction(List<Proposal> previousTopics,List<String> missing,List<String> duplicates,List<String> unknown,String issue,int round) {
        public Correction(List<Proposal> previousTopics,List<String> missing,List<String> duplicates,List<String> unknown,String issue){this(previousTopics,missing,duplicates,unknown,issue,0);}
        public Correction(List<Proposal> previousTopics,List<String> missing,List<String> duplicates,List<String> unknown){this(previousTopics,missing,duplicates,unknown,"MEMBERSHIP_MISMATCH");}
        public Correction { previousTopics=List.copyOf(previousTopics);missing=List.copyOf(missing);duplicates=List.copyOf(duplicates);unknown=List.copyOf(unknown);if(round<0 || round>1000)throw new IllegalArgumentException("Invalid correction round"); }
    }
    /** Classification context, not evidence: the first accepted title and cumulative message count. */
    record KnownTopic(String key,String title,long messages) {}
    record Input(WorkKind kind, List<Group> groups, List<Topic> children, VideoContent.Facts video,Correction correction,
                 @com.fasterxml.jackson.annotation.JsonIgnore List<KnownTopic> knownTopics,
                 @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_DEFAULT) boolean rerankDegraded,
                 @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_EMPTY) String reportFocus,
                 @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_EMPTY) String videoTitle) {
        public Input(WorkKind kind,List<Group> groups,List<Topic> children,VideoContent.Facts video){this(kind,groups,children,video,null);}
        public Input(WorkKind kind,List<Group> groups,List<Topic> children,VideoContent.Facts video,Correction correction){this(kind,groups,children,video,correction,null);}
        public Input(WorkKind kind,List<Group> groups,List<Topic> children,VideoContent.Facts video,Correction correction,List<KnownTopic> knownTopics){
            this(kind,groups,children,video,correction,knownTopics,false,"","");
        }
        public Input(WorkKind kind,List<Group> groups,List<Topic> children,VideoContent.Facts video,Correction correction,List<KnownTopic> knownTopics,boolean rerankDegraded){
            this(kind,groups,children,video,correction,knownTopics,rerankDegraded,"","");
        }
        public Input(WorkKind kind,List<Group> groups,List<Topic> children,VideoContent.Facts video,Correction correction,List<KnownTopic> knownTopics,boolean rerankDegraded,String reportFocus){
            this(kind,groups,children,video,correction,knownTopics,rerankDegraded,reportFocus,"");
        }
        public Input {
            groups = List.copyOf(groups); children = List.copyOf(children);
            reportFocus = reportFocus == null ? "" : reportFocus.strip();
            videoTitle = videoTitle == null ? "" : videoTitle.strip();
            // Old serialized inputs may contain full prior topics. New retry inputs do not persist derived context.
            knownTopics=knownTopics==null?(kind==WorkKind.CLASSIFY?children.stream().map(t->new KnownTopic(t.id(),t.title(),t.messages())).toList():List.of()):List.copyOf(knownTopics);
        }
        public Input withReportFocus(String focus) {
            return new Input(kind, groups, children, video, correction, knownTopics, rerankDegraded, focus, videoTitle);
        }
        public Input withVideoTitle(String title) {
            return new Input(kind, groups, children, video, correction, knownTopics, rerankDegraded, reportFocus, title);
        }
    }
    record ReplyEvidence(String expressionId, String quote) {}
    record Proposal(String key, String title, String observation, String recommendation, List<String> members,Selection selection,
                    @JsonInclude(JsonInclude.Include.NON_EMPTY) String tone,
                    @JsonInclude(JsonInclude.Include.NON_EMPTY) String replyDraft,
                    @JsonInclude(JsonInclude.Include.NON_NULL) ReplyEvidence replyDraftEvidence,
                    @JsonInclude(JsonInclude.Include.NON_EMPTY) String videoComparison,
                    @JsonInclude(JsonInclude.Include.NON_NULL) TopicKind kind) {
        public Proposal(String key,String title,String observation,String recommendation,List<String> members,Selection selection,
                        String tone,String replyDraft,ReplyEvidence replyDraftEvidence,String videoComparison){
            this(key,title,observation,recommendation,members,selection,tone,replyDraft,replyDraftEvidence,videoComparison,null);
        }
        public Proposal(String key,String title,String observation,String recommendation,List<String> members){this(key,title,observation,recommendation,members,null);}
        public Proposal(String key,String title,String observation,String recommendation,List<String> members,Selection selection){
            this(key,title,observation,recommendation,members,selection,"","",null,"");
        }
        public Proposal(String key,String title,String observation,String recommendation,List<String> members,Selection selection,
                        String tone,String replyDraft,ReplyEvidence replyDraftEvidence){
            this(key,title,observation,recommendation,members,selection,tone,replyDraft,replyDraftEvidence,"");
        }
        public Proposal {
            members = List.copyOf(members);
            tone = tone==null ? "" : tone;
            replyDraft = replyDraft==null ? "" : replyDraft;
            videoComparison = videoComparison==null ? "" : videoComparison;
        }
    }
    record ReportDraft(List<String> overallSummary, List<Proposal> topics) {
        public ReportDraft {
            overallSummary = List.copyOf(overallSummary);
            topics = List.copyOf(topics);
        }
    }
    String modelName();
    String policyHash();
    List<Proposal> analyze(Input input, CallControl control);
    default String pipelinePolicyHash(){return policyHash();}
    default List<Proposal> analyzePipeline(Input input,CallControl control){return analyze(input,control);}
    default boolean representativeReviewEnabled(){return false;}
    default List<Proposal> confirmReranked(Input input,CallControl control){return List.of();}
    default List<Proposal> writeReport(Input input,CallControl control){throw new com.tianmu.agent.core.AgentException("MODEL_UNAVAILABLE","Report writing is not implemented");}
    default ReportDraft writeReportDraft(Input input,CallControl control){return new ReportDraft(List.of(),writeReport(input,control));}
    default String rerankConfirmationHash(){return pipelinePolicyHash();}
}
