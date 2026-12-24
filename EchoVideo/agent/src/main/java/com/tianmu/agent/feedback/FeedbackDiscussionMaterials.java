package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackCompression.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import java.util.*;

/** Attach only snapshot replies with a verified ancestor ID, after ranking root comments. */
final class FeedbackDiscussionMaterials {
    private FeedbackDiscussionMaterials() {}
    record Activity(long highestLike, long replyCount) {
        Activity add(Activity other){return new Activity(Math.max(highestLike,other.highestLike),replyCount+other.replyCount);}
    }
    private record Ancestry(String root,String parent) {}
    static boolean isReply(Unit row){return row.source()==Source.COMMENT && (row.reply() || !row.replyContext().isBlank());}
    private static Optional<Ancestry> ancestry(Unit row,ObjectMapper json){
        if(!isReply(row) || row.replyContext().isBlank())return Optional.empty();
        try{
            var chain=json.readTree(row.replyContext());
            if(!chain.isArray() || chain.isEmpty())return Optional.empty();
            var root=chain.get(chain.size()-1);
            String rootId=root.path("id").asText(), parent=chain.get(0).path("id").asText();
            if(root.path("parentUnavailable").asBoolean() || !rootId.matches("[1-9][0-9]{0,18}") || !parent.matches("[1-9][0-9]{0,18}"))
                return Optional.empty();
            return Optional.of(new Ancestry("C:"+rootId,"C:"+parent));
        }catch(java.io.IOException malformed){return Optional.empty();}
    }
    static void countActivity(Unit row,Map<String,Activity> activity,ObjectMapper json){
        ancestry(row,json).ifPresent(chain->activity.merge(chain.root(),
                new Activity(Objects.requireNonNullElse(row.likeCount(),0L),1),Activity::add));
    }
    static Map<String,List<Reply>> repliesByRoot(List<SourceMaterial> parts,ObjectMapper json){
        var children=new HashMap<String,List<Reply>>();
        for(var part:parts)for(var row:part.eligible()){
            ancestry(row,json).ifPresent(chain->{
                String text=row.text();boolean excerpt=text.codePointCount(0,text.length())>512;
                if(excerpt)text=text.substring(0,text.offsetByCodePoints(0,512));
                children.computeIfAbsent(chain.root(),k->new ArrayList<>()).add(new Reply(row.id(),chain.parent(),text,row.likeCount(),excerpt));
            });
        }
        return children;
    }
    static Material attach(Material material,List<SourceMaterial> parts,ObjectMapper json){
        var children=repliesByRoot(parts,json);
        var independent=material.clusters().stream().filter(cluster->FeedbackCompression.INDEPENDENT_GROUP.equals(cluster.id()))
                .flatMap(cluster->cluster.members().stream()).collect(java.util.stream.Collectors.toSet());
        var attached=new HashSet<String>();var enriched=new HashMap<String,Group>();var inputs=new ArrayList<Input>();
        for(var input:material.inputs()){
            var groups=new ArrayList<Group>();
            for(var group:input.groups()){
                var candidates=new ArrayList<Reply>();for(var id:group.originalIds())candidates.addAll(children.getOrDefault(id,List.of()));
                candidates.sort(Comparator.<Reply,Long>comparing(r->r.likes()==null?-1L:r.likes(),Comparator.reverseOrder()).thenComparing(Reply::id));
                var unique=new LinkedHashMap<String,Reply>();
                for(var reply:candidates)if(!attached.contains(reply.id()) && !independent.contains(reply.id()))unique.putIfAbsent(reply.text(),reply);
                var replies=unique.values().stream().limit(5).toList();var ids=new ArrayList<>(group.originalIds());
                for(var reply:replies){ids.add(reply.id());attached.add(reply.id());}
                var next=new Group(group.id(),group.source(),group.text(),group.replyContext(),group.author(),group.playbackMs(),ids.size(),ids,group.candidateCluster(),group.likes(),replies);
                groups.add(next);enriched.put(next.id(),next);
            }
            inputs.add(new Input(input.kind(),groups,input.children(),input.video(),input.correction(),input.knownTopics(),input.rerankDegraded(),input.reportFocus()));
        }
        var clusters=new ArrayList<Cluster>();
        for(var cluster:material.clusters()){
            var ids=new LinkedHashSet<>(cluster.members());var representatives=new ArrayList<Representative>();
            for(var rep:cluster.representatives()){
                var group=enriched.get(rep.id());var replies=group==null?List.<Reply>of():group.replies();replies.forEach(r->ids.add(r.id()));
                representatives.add(new Representative(rep.id(),rep.source(),rep.text(),rep.context(),rep.playbackMs(),rep.likes(),rep.exactMessages(),rep.excerpt(),rep.textProvenance(),rep.contextProvenance(),replies,rep.createdAt(),rep.authorNickname(),rep.reply()));
            }
            clusters.add(new Cluster(cluster.id(),List.copyOf(ids),representatives));
        }
        return new Material(material.version(),material.policy(),material.protocolRevision(),material.manifest(),material.rawCounts(),material.eligibleCounts(),material.excluded(),material.exactExpressions(),clusters,inputs,material.representativeCount(),material.modelBytes(),material.unclassified().stream().filter(id->!attached.contains(id)).toList(),material.unclassifiedExamples().stream().filter(r->!attached.contains(r.id())).toList(),material.bucketMetric(),material.stats());
    }
}
