package com.tianmu.agent.feedback;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.time.Instant;
import java.util.*;

/** Streaming bounded materialization. Exact grouping never discards members, authorship or reply context. */
public final class FeedbackPlanner {
    private static final com.fasterxml.jackson.databind.ObjectMapper JSON=new com.fasterxml.jackson.databind.ObjectMapper();
    public record Planned(Snapshot snapshot,List<Blob> inputs) { public Planned {inputs=List.copyOf(inputs);} }
    private record Key(Source source,String text,String context,boolean author,Long at) {}
    private final FeedbackObjects objects;
    private final FeedbackPolicy policy;
    public FeedbackPlanner(FeedbackObjects objects,FeedbackPolicy policy){this.objects=objects;this.policy=policy;}
    static final int QUICK_CHAT_MAX_GROUPS = 320;
    private static final int QUICK_CHAT_GROUP_ID_LIMIT = 1_000;
    public static final String ASSIGNMENT_UNKNOWN_TOPIC = "ASSIGNMENT_UNKNOWN_TOPIC";
    public static AgentException assignmentUnknownTopic() {
        return assignmentUnknownTopic(List.of());
    }

    // For this issue only, unknown carries opaque topic keys, never provider prose or assignments.
    public static List<String> undeclaredTopicKeys(Collection<String> keys) {
        return keys.stream().filter(key -> key.matches("T(?:[1-9][0-9]?|100)"))
                .distinct().limit(10).toList();
    }

    public static AgentException assignmentUnknownTopic(Collection<String> keys) {
        return new FeedbackCorrectionException(
                new Correction(List.of(), List.of(), List.of(), undeclaredTopicKeys(keys), ASSIGNMENT_UNKNOWN_TOPIC));
    }

    public static AgentException topicLimitExceeded(List<Proposal> previousTopics, int maxTopics) {
        return new FeedbackCorrectionException(
                new Correction(previousTopics == null ? List.of() : previousTopics, List.of(), List.of(), List.of(), "TOPIC_LIMIT_EXCEEDED"),
                "Correct TOPIC_LIMIT_EXCEEDED (max_topics=" + maxTopics + ") and resubmit the complete bounded result");
    }
    public Collector collector(UUID job,Request request){return new Collector(job,request);}
    public Collector collector(UUID job,Request request,Map<String,String> candidates){var collector=new Collector(job,request);collector.candidates=Map.copyOf(candidates);return collector;}
    public final class Collector {
        private final UUID job; private final Request request; private final boolean quickChat;
        private Map<String,String> candidates=Map.of();
        private final List<Blob> chunks=new ArrayList<>(),inputs=new ArrayList<>();
        private final List<Unit> chunk=new ArrayList<>();private final LinkedHashMap<Key,List<Unit>> batch=new LinkedHashMap<>();
        private final LinkedHashMap<Key,QuickGroup> quickGroups=new LinkedHashMap<>();
        private final Set<String> ids=new HashSet<>(),people=new HashSet<>();private final MessageDigest digest;
        private long bytes,comments,danmaku,authorComments,authorDanmaku;private int chunkBytes,batchBytes,sequence,batchRecords;
        Collector(UUID job,Request request){this.job=job;this.request=request;this.quickChat=FeedbackCompression.quickChatVersion(request.rulesVersion());try{digest=MessageDigest.getInstance("SHA-256");}catch(Exception e){throw new IllegalStateException(e);}}
        private final class QuickGroup {
            final Key key; final List<String> originalIds=new ArrayList<>();
            long messages,authorMessages; Long likes; Instant firstCreated,lastCreated; final int ordinal;
            QuickGroup(Key key,int ordinal){this.key=key;this.ordinal=ordinal;}
            void add(Unit row){
                originalIds.add(row.id());messages++;
                if(row.author())authorMessages++;
                if(row.likeCount()!=null && (likes==null || row.likeCount()>likes))likes=row.likeCount();
                if(row.createdAt()!=null){
                    if(firstCreated==null || row.createdAt().isBefore(firstCreated))firstCreated=row.createdAt();
                    if(lastCreated==null || row.createdAt().isAfter(lastCreated))lastCreated=row.createdAt();
                }
            }
            Group group(String id, int from, int to){
                return new Group(id,key.source(),key.text(),key.context(),key.author(),key.at(),
                        to-from,originalIds.subList(from,to),candidates.get(originalIds.get(0)),likes);
            }
            long likesOrMin(){return likes==null?-1:likes;}
            long playbackOrMax(){return key.at()==null?Long.MAX_VALUE:key.at();}
            long createdOrMax(){return firstCreated==null?Long.MAX_VALUE:firstCreated.toEpochMilli();}
            int textLength(){return key.text().codePointCount(0,key.text().length());}
        }
        public void accept(List<Unit> rows) {
            for(Unit row:rows) {
                if(!request.sources().contains(row.source()) || !ids.add(row.id()))throw new AgentException("INVALID_EVIDENCE","Unselected or duplicate snapshot member");
                if(row.createdAt()!=null && (row.createdAt().isBefore(request.query().start().atZone(DanmakuTypes.ZONE).toInstant()) || !row.createdAt().isBefore(request.query().end().atZone(DanmakuTypes.ZONE).toInstant())))throw new AgentException("INVALID_EVIDENCE","Snapshot member outside frozen time range");
                int size=objects.bytes(row);bytes=Math.addExact(bytes,size);
                if(bytes>policy.maxSnapshotBytes())throw new AgentException("FULL_ANALYSIS_TOO_LARGE","Feedback snapshot byte quota exceeded");
                digest.update((row.id()+":"+size+":"+row.toString()+"\n").getBytes(StandardCharsets.UTF_8));
                if(chunkBytes+size>524288 && !chunk.isEmpty())flushChunk();chunk.add(row);chunkBytes+=size;
                if(row.source()==Source.COMMENT){comments++;if(row.author())authorComments++;}else{danmaku++;if(row.author())authorDanmaku++;}
                if(!row.author() && row.userId()!=null)people.add(row.userId());
                // Ranking needs the complete, authorized snapshot but no model-facing groups.
                if (FeedbackCompression.RANKED_COMMENTS_VERSION.equals(request.rulesVersion())) continue;
                String modelText=quickChat?quickText(row.text()):row.text();
                String modelContext=quickChat?quickContext(row.replyContext()):row.replyContext();
                Long modelAt=quickChat && row.source()==Source.DANMAKU && row.playbackMs()!=null?Long.valueOf((row.playbackMs()/15_000L)*15_000L):row.playbackMs();
                var key=new Key(row.source(),modelText,modelContext,row.author(),modelAt);
                int visible=objects.bytes(Map.of("text",modelText,"reply_context",modelContext,"source",row.source(),"author",row.author()));
                if(visible>policy.batchBytes())throw new AgentException("FEEDBACK_UNIT_TOO_LARGE","A feedback item and its reply context exceed the bounded batch size");
                if(quickChat){
                    var group=quickGroups.get(key);
                    if(group==null)quickGroups.put(key,group=new QuickGroup(key,quickGroups.size()));
                    group.add(row);
                    continue;
                }
                int maxBatchRecords=1000;
                if((!batch.containsKey(key) && (batch.size()>=policy.batchGroups() || batchBytes+visible>policy.batchBytes())) || batchRecords>=maxBatchRecords)flushBatch();
                if(!batch.containsKey(key))batchBytes+=visible;batch.computeIfAbsent(key,k->new ArrayList<>()).add(row);batchRecords++;
            }
        }
        private void flushQuickGroups(){
            var groups=new ArrayList<QuickGroup>(quickGroups.values());
            if(groups.size()>QUICK_CHAT_MAX_GROUPS)groups=new ArrayList<>(selectQuickGroups(groups));
            var batches = new ArrayList<Input>();
            var packed = new ArrayList<Group>();
            for (var source : groups) {
                int from = 0;
                while (from < source.originalIds.size()) {
                    String id = "G" + (sequence + 1);
                    int to = Math.min(from + QUICK_CHAT_GROUP_ID_LIMIT, source.originalIds.size());
                    var group = source.group(id, from, to);
                    if (packed.size() == policy.batchGroups() || !fitsQuickBatch(packed, group)) {
                        if (!packed.isEmpty()) batches.add(quickBatch(packed));
                        packed.clear();
                        if (!fitsQuickBatch(packed, group)) {
                            to = largestQuickSlice(source, id, from, to);
                            group = source.group(id, from, to);
                        }
                    }
                    packed.add(group);
                    sequence++;
                    from = to;
                }
            }
            if (!packed.isEmpty()) batches.add(quickBatch(packed));
            for (var batch : balanceQuickBatches(batches)) inputs.add(objects.put(job, batch));
        }

        private boolean fitsQuickBatch(List<Group> packed, Group group) {
            var trial = new ArrayList<>(packed);
            trial.add(group);
            return objects.bytes(quickBatch(trial)) <= policy.batchBytes();
        }

        private int largestQuickSlice(QuickGroup source, String id, int from, int tooLarge) {
            int fits = from;
            while (tooLarge - fits > 1) {
                int middle = fits + (tooLarge - fits) / 2;
                if (fitsQuickBatch(List.of(), source.group(id, from, middle))) fits = middle;
                else tooLarge = middle;
            }
            if (fits == from)
                throw new AgentException("FULL_ANALYSIS_TOO_LARGE", "Single quick feedback member exceeds the batch byte limit");
            return fits;
        }

        // Keep the byte-safe partition if moving a boundary would exceed the storage budget.
        private List<Input> balanceQuickBatches(List<Input> batches) {
            int count = batches.size();
            if (count < 2) return batches;
            var groups = batches.stream().flatMap(batch -> batch.groups().stream()).toList();
            int size = groups.size() / count, extra = groups.size() % count;
            var balanced = new ArrayList<Input>(count);
            int start = 0;
            for (int i = 0; i < count; i++) {
                int end = start + size + (i < extra ? 1 : 0);
                var candidate = quickBatch(groups.subList(start, end));
                if (candidate.groups().size() > policy.batchGroups() || objects.bytes(candidate) > policy.batchBytes())
                    return batches;
                balanced.add(candidate);
                start = end;
            }
            return balanced;
        }

        private Input quickBatch(List<Group> groups) {
            return new Input(WorkKind.CLASSIFY, groups, List.of(), null);
        }
        /**
         * Deterministic priority sample for very large quick-chat sets: author replies (capped),
         * top-liked comments (~50%), high-frequency and playback-uniform danmaku (~25%), then
         * substantive long comments and publication-time stratified comments fill the rest.
         */
        private List<QuickGroup> selectQuickGroups(List<QuickGroup> all){
            var picked=new LinkedHashSet<QuickGroup>();
            all.stream().filter(g->g.key.author()).sorted(Comparator.comparingLong((QuickGroup g)->g.likesOrMin()).reversed()
                    .thenComparingInt(g->g.ordinal)).limit(48).forEach(picked::add);
            var comments = all.stream().filter(g -> g.key.source() == Source.COMMENT).toList();
            comments.stream().filter(g->!g.key.author()).sorted(Comparator.comparingLong((QuickGroup g)->g.likesOrMin()).reversed()
                    .thenComparing(Comparator.comparingLong((QuickGroup g)->g.messages).reversed())
                    .thenComparingInt(g->g.ordinal)).limit(Math.max(0,160-picked.size())).forEach(picked::add);
            var danmaku=all.stream().filter(g->g.key.source()==Source.DANMAKU).toList();
            if(!danmaku.isEmpty()){
                int beforeDanmaku = picked.size();
                danmaku.stream().sorted(Comparator.comparingLong((QuickGroup g)->g.messages).reversed()
                        .thenComparingInt(g->g.ordinal)).limit(40).forEach(picked::add);
                int danmakuLeft = Math.max(0, 80 - (picked.size() - beforeDanmaku));
                var unpickedDanmaku = danmaku.stream().filter(g -> !picked.contains(g)).toList();
                uniform(unpickedDanmaku, danmakuLeft, QuickGroup::playbackOrMax).forEach(picked::add);
            }
            int afterDanmakuLeft = Math.max(0, QUICK_CHAT_MAX_GROUPS - picked.size());
            int longCommentQuota = afterDanmakuLeft / 2;
            comments.stream().filter(g -> g.textLength() >= 12 && !picked.contains(g))
                    .sorted(Comparator.comparingInt(QuickGroup::textLength).reversed().thenComparingInt(g -> g.ordinal))
                    .limit(longCommentQuota).forEach(picked::add);
            int timeQuota = Math.max(0, QUICK_CHAT_MAX_GROUPS - picked.size());
            var unpickedComments = comments.stream().filter(g -> !picked.contains(g)).toList();
            uniform(unpickedComments, timeQuota, QuickGroup::createdOrMax).forEach(picked::add);
            all.stream().sorted(Comparator.comparingLong((QuickGroup g)->g.likesOrMin()).reversed()
                    .thenComparing(Comparator.comparingLong((QuickGroup g)->g.messages).reversed())
                    .thenComparingInt(g->g.ordinal)).forEach(g->{if(picked.size()<QUICK_CHAT_MAX_GROUPS)picked.add(g);});
            return picked.stream().limit(QUICK_CHAT_MAX_GROUPS).toList();
        }
        private List<QuickGroup> uniform(List<QuickGroup> source,int quota,java.util.function.ToLongFunction<QuickGroup> key){
            if(quota<=0 || source.isEmpty())return List.of();
            var sorted=source.stream().sorted(Comparator.comparingLong(key).thenComparingInt(g->g.ordinal)).toList();
            if(sorted.size()<=quota)return sorted;
            var out=new ArrayList<QuickGroup>(quota);
            for(int i=0;i<quota;i++)out.add(sorted.get((int)Math.min(sorted.size()-1L,(2L*i+1)*sorted.size()/(2L*quota))));
            return out;
        }
        private void flushChunk(){if(!chunk.isEmpty()){chunks.add(objects.put(job,List.copyOf(chunk)));chunk.clear();chunkBytes=0;}}
        private void flushBatch(){
            if(batch.isEmpty())return;var groups=new ArrayList<Group>();
            for(var entry:batch.entrySet()) {
                var k=entry.getKey();var rows=entry.getValue();
                Long likes=quickChat?rows.stream().map(Unit::likeCount).filter(Objects::nonNull).max(Long::compareTo).orElse(null):null;
                groups.add(new Group("G"+(++sequence),k.source(),k.text(),k.context(),k.author(),k.at(),rows.size(),rows.stream().map(Unit::id).toList(),candidates.get(rows.get(0).id()),likes));
            }
            inputs.add(objects.put(job,new Input(WorkKind.CLASSIFY,groups,List.of(),null)));batch.clear();batchBytes=0;batchRecords=0;
        }
        public Planned finish(FeedbackSnapshotPort.Receipt receipt) {
            flushChunk();
            if(quickChat)flushQuickGroups(); else flushBatch();
            var counts=new Counts(comments,danmaku,authorComments,authorDanmaku,people.size());
            if(!counts.equals(receipt.counts()))throw new AgentException("INVALID_EVIDENCE","Snapshot counts differ from exported originals");
            return new Planned(new Snapshot("feedback-snapshot-v1",receipt.dataAsOf(),counts,chunks,HexFormat.of().formatHex(digest.digest())),inputs);
        }
    }
    private static String quickText(String text){
        String normalized=FeedbackTextQuality.normalized(text);
        String chosen=normalized.isEmpty()?text.strip():normalized;
        return clipCodePoints(chosen,160);
    }
    private static String quickContext(String replyContext){
        if(replyContext==null || replyContext.isBlank())return "";
        String raw=replyContext.strip();
        if(raw.startsWith("[")){
            try{
                var tree=JSON.readTree(raw);
                if(tree!=null && tree.isArray() && !tree.isEmpty()){
                    String parent=tree.get(0).path("text").asText("");
                    if(!parent.isBlank())raw=parent;
                }
            }catch(Exception ignored){
                // Retain original string when replyContext is plain text or non-JSON.
            }
        }
        String normalized=FeedbackTextQuality.normalized(raw);
        return clipCodePoints(normalized.isEmpty()?raw:normalized,100);
    }
    private static String clipCodePoints(String s,int limit){
        int count=s.codePointCount(0,s.length());
        return count<=limit?s:s.substring(0,s.offsetByCodePoints(0,limit));
    }
    public ResultNode validate(String workId,Input input,List<Proposal> proposals) {
        if(proposals==null || proposals.size()>(input.kind()==WorkKind.CLASSIFY?10:100))throw new AgentException("INVALID_ANALYSIS","Planner rejected: TOPIC_COUNT");
        Map<String,long[]> members=new LinkedHashMap<>();
        if(input.kind()==WorkKind.CLASSIFY)for(Group g:input.groups()){
            if(g.messages()!=g.originalIds().size() || g.messages()<1 || members.put(g.id(),new long[]{g.messages(),g.author()?g.messages():0})!=null)throw new AgentException("STORAGE_CORRUPT","Invalid classification input");
        } else for(Topic t:input.children())if(members.put(t.id(),new long[]{t.messages(),t.authorMessages()})!=null)throw new AgentException("STORAGE_CORRUPT","Repeated child topic");
        var supplied=new HashSet<String>();var duplicates=new LinkedHashSet<String>();var unknown=new LinkedHashSet<String>();
        for(Proposal p:proposals)for(String id:p.members()) {
            if(!supplied.add(id))duplicates.add(id);
            if(!members.containsKey(id))unknown.add(id);
        }
        var missing=members.keySet().stream().filter(id->!supplied.contains(id)).toList();
        if(!missing.isEmpty() || !duplicates.isEmpty() || !unknown.isEmpty())
            throw new FeedbackCorrectionException(new Correction(proposals,missing,List.copyOf(duplicates),List.copyOf(unknown)));
        var representativeAssignments=new HashMap<String,String>();
        for(var group:input.groups())if(input.kind()==WorkKind.CLASSIFY && group.candidateCluster()!=null && group.id().equals(group.candidateCluster()+"_"+group.source().name())){
            var key=proposals.stream().filter(p->p.members().contains(group.id())).map(Proposal::key).findFirst().orElseThrow();
            var previous=representativeAssignments.putIfAbsent(group.candidateCluster(),key);
            if(previous!=null && !previous.equals(key))throw new FeedbackCorrectionException(new Correction(proposals,List.of(),List.of(),List.of(),"REPRESENTATIVE_CLUSTER_SPLIT"));
        }
        var topicBuckets=new HashMap<String,String>();
        for(var entry:representativeAssignments.entrySet())if(entry.getKey().matches("B[1-5]")){
            var previous=topicBuckets.putIfAbsent(entry.getValue(),entry.getKey());
            if(previous!=null && !previous.equals(entry.getKey()))throw new FeedbackCorrectionException(new Correction(proposals,List.of(),List.of(),List.of(),"REPRESENTATIVE_BUCKET_MERGED"));
        }
        for(Proposal p:proposals) {
            if(p.title()!=null && p.title().length()>100 || p.observation()!=null && p.observation().length()>2400 || p.recommendation()!=null && p.recommendation().length()>1200)
                throw new FeedbackCorrectionException(new Correction(proposals,List.of(),List.of(),List.of(),"TEXT_LIMIT_EXCEEDED"));
        }
        Set<String> covered=new HashSet<>(),keys=new HashSet<>();var topics=new ArrayList<Topic>();
        try {
            for(Proposal p:proposals){
                if(p.key()==null || !p.key().matches("T(?:[1-9]|[1-9][0-9]|100)") || !keys.add(p.key()) || p.members().isEmpty())throw new IllegalArgumentException();
                long count=0,authors=0;
                for(String id:p.members()){var weight=members.get(id);if(weight==null || !covered.add(id))throw new IllegalArgumentException();count=Math.addExact(count,weight[0]);authors=Math.addExact(authors,weight[1]);}
                topics.add(new Topic(workId+":"+p.key(),p.title(),p.observation(),p.recommendation(),p.members(),count,authors,p.selection()));
            }
            if(!covered.equals(members.keySet()))throw new IllegalArgumentException();
            return new ResultNode(workId,input.kind(),topics,topics.stream().mapToLong(Topic::messages).sum(),topics.stream().mapToLong(Topic::authorMessages).sum());
        } catch(IllegalArgumentException|ArithmeticException invalid){throw new AgentException("INVALID_ANALYSIS","Planner rejected: ASSIGNMENT_COVERAGE");}
    }
}
