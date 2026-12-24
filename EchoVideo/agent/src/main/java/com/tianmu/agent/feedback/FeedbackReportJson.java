package com.tianmu.agent.feedback;

import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.VideoContent;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.video.VideoAnalysisService;
import com.tianmu.agent.video.VisionModelPort;
import java.time.Instant;
import java.util.*;
import java.util.regex.Pattern;

/** Canonical report asset. Narratives come from accepted model topics; all counts and quotes are host-bound. */
public record FeedbackReportJson(String schemaVersion,String title,String summary,List<TopicView> topics,
        List<TopicView> otherTopics,Map<String,Object> method,String videoSummary,Map<String,Object> scope,Instant dataAsOf,String videoCoverage,List<FeedbackCompression.Representative> unclassifiedExamples,Map<String,Long> daily,FeedbackPlaybackTrend playback,VideoDetails videoDetails,
        List<Keyword> keywords,List<Original> originalSearchPool,List<String> overallSummary) {
    private static final Pattern CAPTION_TIME_PREFIX = Pattern.compile("^\\d{1,3}:[0-5]\\d(?:\\.\\d+)?\\s*[·：:]?\\s*");
    private static final Pattern CAPTION_NUMBER = Pattern.compile("[0-9]+(?:[.,][0-9]+)?");

    public record Keyword(String word,long records) {}
    public record Original(String text,Source source,Long playbackMs,Long likes,Instant createdAt,String authorNickname,boolean reply) {
        public Original(String text,Source source,Long playbackMs,Long likes,Instant createdAt){
            this(text,source,playbackMs,likes,createdAt,"",false);
        }
        public Original {
            authorNickname=source==Source.COMMENT?Objects.toString(authorNickname,"").strip():"";
            reply=source==Source.COMMENT && reply;
        }
    }

    public FeedbackReportJson(String schemaVersion,String title,String summary,List<TopicView> topics,
            List<TopicView> otherTopics,Map<String,Object> method,String videoSummary,Map<String,Object> scope,Instant dataAsOf,
            String videoCoverage,List<FeedbackCompression.Representative> unclassifiedExamples,Map<String,Long> daily,
            FeedbackPlaybackTrend playback,VideoDetails videoDetails){
        this(schemaVersion,title,summary,topics,otherTopics,method,videoSummary,scope,dataAsOf,videoCoverage,
                unclassifiedExamples,daily,playback,videoDetails,List.of(),List.of());
    }
    public FeedbackReportJson(String schemaVersion,String title,String summary,List<TopicView> topics,
            List<TopicView> otherTopics,Map<String,Object> method,String videoSummary,Map<String,Object> scope,Instant dataAsOf,
            String videoCoverage,List<FeedbackCompression.Representative> unclassifiedExamples,Map<String,Long> daily,
            FeedbackPlaybackTrend playback,VideoDetails videoDetails,List<Keyword> keywords,List<Original> originalSearchPool){
        this(schemaVersion,title,summary,topics,otherTopics,method,videoSummary,scope,dataAsOf,videoCoverage,
                unclassifiedExamples,daily,playback,videoDetails,keywords,originalSearchPool,List.of());
    }
    public record VideoDetails(long startMs,long endMs,List<Long> sampledAtMs,List<VideoContent.Moment> moments,
                               boolean transcriptAvailable,int momentMatchMaxGapMs,List<VideoContent.Frame> peakFrames) {
        public VideoDetails(long startMs,long endMs,List<Long> sampledAtMs,List<VideoContent.Moment> moments,
                           boolean transcriptAvailable,int momentMatchMaxGapMs){
            this(startMs,endMs,sampledAtMs,moments,transcriptAvailable,momentMatchMaxGapMs,List.of());
        }
        public VideoDetails {
            sampledAtMs=List.copyOf(sampledAtMs);
            moments=List.copyOf(moments);
            peakFrames=peakFrames==null?List.of():List.copyOf(peakFrames);
        }
    }
    public record TopicView(String id,String title,String observation,String recommendation,long commentCount,long danmakuCount,
                            List<FeedbackCompression.Representative> representatives,List<Long> selectedFrameMs,VideoContent.Frame picture,
                            String tone,String replyDraft,String pictureCaption,String videoComparison,
                            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) TopicKind kind) {
        public TopicView(String id,String title,String observation,String recommendation,long commentCount,long danmakuCount,
                         List<FeedbackCompression.Representative> representatives,List<Long> selectedFrameMs,VideoContent.Frame picture,
                         String tone,String replyDraft,String pictureCaption,String videoComparison) {
            this(id,title,observation,recommendation,commentCount,danmakuCount,representatives,selectedFrameMs,picture,
                    tone,replyDraft,pictureCaption,videoComparison,null);
        }
        public boolean interactionNoise() { return kind == TopicKind.INTERACTION_NOISE; }
        public TopicView(String id,String title,String observation,String recommendation,long commentCount,long danmakuCount,List<FeedbackCompression.Representative> representatives){this(id,title,observation,recommendation,commentCount,danmakuCount,representatives,null);}
        public TopicView(String id,String title,String observation,String recommendation,long commentCount,long danmakuCount,List<FeedbackCompression.Representative> representatives,List<Long> selectedFrameMs){this(id,title,observation,recommendation,commentCount,danmakuCount,representatives,selectedFrameMs,null);}
        public TopicView(String id,String title,String observation,String recommendation,long commentCount,long danmakuCount,List<FeedbackCompression.Representative> representatives,List<Long> selectedFrameMs,VideoContent.Frame picture){
            this(id,title,observation,recommendation,commentCount,danmakuCount,representatives,selectedFrameMs,picture,"","");
        }
        public TopicView(String id,String title,String observation,String recommendation,long commentCount,long danmakuCount,
                         List<FeedbackCompression.Representative> representatives,List<Long> selectedFrameMs,VideoContent.Frame picture,
                         String tone,String replyDraft){
            this(id,title,observation,recommendation,commentCount,danmakuCount,representatives,selectedFrameMs,picture,tone,replyDraft,"");
        }
        public TopicView(String id,String title,String observation,String recommendation,long commentCount,long danmakuCount,
                         List<FeedbackCompression.Representative> representatives,List<Long> selectedFrameMs,VideoContent.Frame picture,
                         String tone,String replyDraft,String pictureCaption){
            this(id,title,observation,recommendation,commentCount,danmakuCount,representatives,selectedFrameMs,picture,tone,replyDraft,pictureCaption,"");
        }
        public TopicView {
            representatives=List.copyOf(representatives);selectedFrameMs=selectedFrameMs==null?null:List.copyOf(selectedFrameMs);
            tone=tone==null?"":tone;
            replyDraft=replyDraft==null?"":replyDraft;
            pictureCaption=pictureCaption==null?"":pictureCaption;
            videoComparison=videoComparison==null?"":videoComparison;
        }
    }
    public FeedbackReportJson {topics=List.copyOf(topics);otherTopics=List.copyOf(otherTopics);unclassifiedExamples=unclassifiedExamples==null?List.of():List.copyOf(unclassifiedExamples);daily=daily==null?Map.of():Collections.unmodifiableMap(new TreeMap<>(daily));var normalized=new LinkedHashMap<String,Object>(method);normalized.replaceAll((k,v)->v instanceof Integer || v instanceof Short || v instanceof Byte?((Number)v).longValue():v);method=Map.copyOf(normalized);scope=Map.copyOf(scope);
        keywords=keywords==null?List.of():List.copyOf(keywords);
        originalSearchPool=originalSearchPool==null?List.of():List.copyOf(originalSearchPool);
        overallSummary=overallSummary==null?List.of():List.copyOf(overallSummary);}
    public static FeedbackReportJson build(Asset asset,FeedbackCompression.Material material,List<Topic> roots,
            java.util.function.Function<Topic,List<FeedbackModels.Group>> groupsForTopic){
        return build(asset,material,roots,List.of(),groupsForTopic);
    }
    public static FeedbackReportJson build(Asset asset,FeedbackCompression.Material material,List<Topic> roots,
            List<String> overallSummary,java.util.function.Function<Topic,List<FeedbackModels.Group>> groupsForTopic){
        boolean reranked=FeedbackCompression.RERANK_VERSION.equals(material.version());
        var cards=new ArrayList<TopicView>();var seen=new HashSet<String>();var clusterTopic=new HashMap<String,String>();long excludedRecords=0;
        var order = Comparator.comparing(Topic::interactionNoise)
                .thenComparing(Comparator.comparingLong(Topic::messages).reversed()).thenComparing(Topic::id);
        for(var topic:roots.stream().sorted(order).toList()){
            var groups=groupsForTopic.apply(topic);long comments=0,danmaku=0;var clusterIds=new LinkedHashSet<String>();
            for(var group:groups){
                for(var id:group.originalIds()){if(!seen.add(id) && !reranked)throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","Report membership repeated");}
                if(group.source()==Source.COMMENT)comments+=group.messages();else danmaku+=group.messages();
                String key=group.candidateCluster();if(key==null)throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","Representative cluster reference missing");
                var prior=clusterTopic.putIfAbsent(key,topic.id());if(prior!=null && !prior.equals(topic.id()) && !reranked)throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","A representative cluster was split across final topics");clusterIds.add(key);
            }
            if(comments+danmaku!=topic.messages())throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","Report topic counts differ from membership");
            if(topic.selection()!=null && "EXCLUDED".equals(topic.selection().coherence())){excludedRecords+=topic.messages();continue;}
            var evidenceIds=groups.stream().map(FeedbackModels.Group::id).collect(java.util.stream.Collectors.toSet());
            var candidates=material.clusters().stream().filter(c->clusterIds.contains(c.id())).flatMap(c->c.representatives().stream())
                    .filter(rep->!reranked || evidenceIds.contains(rep.id())).toList();
            var byId=new HashMap<String,FeedbackCompression.Representative>();candidates.forEach(r->byId.put(r.id(),r));
            var representatives=topic.selection()==null?candidates.stream().limit(3).toList():topic.selection().representativeIds().stream().map(id->{var rep=byId.get(id);if(rep==null)throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","Report selection outside sealed candidates");return rep;}).toList();
            cards.add(new TopicView(topic.id(),topic.title(),topic.observation(),topic.recommendation(),comments,danmaku,representatives,
                    topic.selection()==null?null:topic.selection().frameMs(),null,topic.tone(),topic.replyDraft(),"",topic.videoComparison(),topic.kind()));
        }
        var reconciled=reranked?new HashSet<String>():seen;
        if(reranked){
            for(var cluster:material.clusters())for(var id:cluster.members())
                if(!reconciled.add(id))throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","Bucket membership repeated");
            if(!reconciled.containsAll(seen))throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","Confirmed feedback outside buckets");
        }
        for(var id:material.unclassified())if(!reconciled.add(id))throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","Unclassified membership repeated");
        if(reconciled.size()!=material.eligibleCounts().total())throw new com.tianmu.agent.core.AgentException("INVALID_ANALYSIS","Bucket and unclassified counts do not reconcile");
        var method=new LinkedHashMap<String,Object>(material.summary());method.put("raw_comments",material.rawCounts().comments());method.put("raw_danmaku",material.rawCounts().danmaku());method.put("raw_audience",material.rawCounts().total()-material.rawCounts().authorComments()-material.rawCounts().authorDanmaku());method.put("raw_unique_audience",material.rawCounts().uniqueAudience());method.put("statistics_available",material.stats()!=null);method.put("interpretation","主题依据聚类代表归纳，桶内数量为近似向量分配，未逐条阅读全部原文或经模型确认；未归类可能因相似度、支持度或候选限制。");method.put("likes_available",material.clusters().stream().flatMap(c->c.representatives().stream()).filter(r->r.likes()!=null).count());
        method.put("eligible_comments",material.eligibleCounts().comments());method.put("eligible_danmaku",material.eligibleCounts().danmaku());
        method.put("topics",cards.size());method.put("quality_excluded_records",excludedRecords);method.put("unclassified",material.unclassified().size()+excludedRecords);
        if(reranked){
            method.put("confirmed_records",seen.size());
            method.put("unclassified",material.eligibleCounts().total()-seen.size());
            method.put("rerank_degraded",material.inputs().stream().anyMatch(FeedbackModels.Input::rerankDegraded));
            method.put("interpretation","主题数量仅统计已确认的证据成员。未确认反馈仍保留在快照中，不能据此推断全量主题占比。");
        }
        List<String> points=cards.isEmpty()?List.of():overallSummary;
        String summary;
        if(cards.isEmpty())summary=material.eligibleCounts().total()==0?"本次范围内没有可分析的观众反馈。":"本次反馈尚未形成明确的话题。";
        else if(!points.isEmpty())summary=String.join(" ",points);
        else if(reranked)summary="本次反馈暂无整体概览。";
        else summary=cards.stream().limit(5).map(TopicView::title).collect(java.util.stream.Collectors.joining("、","主要反馈涉及：","。"));
        var scope=new LinkedHashMap<String,Object>(Map.<String,Object>of("video_id",Long.toString(asset.request().query().videoId()),"start",asset.request().query().start().toString(),"end",asset.request().query().end().toString(),"timezone","Asia/Shanghai","sources",asset.request().sources().stream().map(Enum::name).sorted().toList(),"grounding",asset.request().grounding().name()));
        if(!asset.request().reportFocus().isBlank())scope.put("report_focus",asset.request().reportFocus());
        var fallback = asset.snapshot().videoFallbackReason();
        if (fallback != null) {
            scope.put("grounding",Grounding.FEEDBACK_ONLY.name());
            scope.put("video_fallback_reason",fallback.name());
        }
        var stats=material.stats();var playback=stats!=null && asset.request().sources().contains(Source.DANMAKU)?FeedbackPlaybackTrend.buildCounts(asset,stats.playback(),stats.playbackMissing(),material.rawCounts().danmaku()):null;
        FeedbackCompressionProperties reportPolicy=material.policy();var v=asset.video();var videoDetails=v==null?null:new VideoDetails(v.startMs(),v.endMs(),v.sampledAtMs(),v.moments(),!v.transcript().isBlank(),reportPolicy.momentMatchMaxGapMs());
        var others=reranked?material.unclassifiedExamples().stream().filter(rep->!seen.contains(rep.id())).toList():material.unclassifiedExamples();
        return new FeedbackReportJson("feedback-report-json-v1","观众反馈报告",summary,cards.stream().limit(5).toList(),cards.stream().skip(5).toList(),method,v==null?null:v.summary(),scope,asset.snapshot().dataAsOf(),v==null?null:v.coverage(),others,stats==null?Map.of():stats.daily(),playback,videoDetails,material.keywords(),List.of(),points);
    }
    public FeedbackReportJson withVideoTitle(String value){return withVideoMetadata(value,Objects.toString(scope.get("video_cover"),""));}
    public FeedbackReportJson withVideoMetadata(String value,String cover){
        var metadata=new LinkedHashMap<String,Object>(scope);
        if(value!=null && !value.isBlank())metadata.put("video_title",value);
        if(cover!=null && cover.length()<=350000 && cover.matches("data:image/(?:jpeg|png|gif|webp|avif);base64,[A-Za-z0-9+/=]+"))metadata.put("video_cover",cover);
        return new FeedbackReportJson(schemaVersion,title,summary,topics,otherTopics,method,videoSummary,metadata,dataAsOf,videoCoverage,unclassifiedExamples,daily,playback,videoDetails,keywords,originalSearchPool,overallSummary);
    }
    public FeedbackReportJson withVideoMetadata(String title,long durationMs,String creatorNickname){
        var metadata=new LinkedHashMap<String,Object>(scope);
        metadata.remove("video_cover");
        if(title!=null && !title.isBlank())metadata.put("video_title",title);
        if(durationMs>0)metadata.put("video_duration_ms",durationMs);
        if(creatorNickname!=null && !creatorNickname.isBlank())metadata.put("video_creator_nickname",creatorNickname);
        return new FeedbackReportJson(schemaVersion,this.title,summary,topics,otherTopics,method,videoSummary,metadata,dataAsOf,
                videoCoverage,unclassifiedExamples,daily,playback,videoDetails,keywords,originalSearchPool,overallSummary);
    }
    private static final java.util.regex.Pattern COMPARISON_TIME =
            java.util.regex.Pattern.compile("(?<!\\d)(?:(\\d{1,2}):)?(\\d{1,2}):(\\d{2})(?!\\d)");

    static List<Long> comparisonTimestampSeconds(String videoComparison) {
        if (videoComparison == null || videoComparison.isBlank()) return List.of();
        var matcher = COMPARISON_TIME.matcher(videoComparison);
        var seconds = new LinkedHashSet<Long>();
        while (matcher.find()) {
            String hText = matcher.group(1);
            long m = Long.parseLong(matcher.group(2));
            long s = Long.parseLong(matcher.group(3));
            if (s >= 60) continue;
            if (hText != null) {
                if (m >= 60) continue;
                seconds.add(Long.parseLong(hText) * 3600L + m * 60L + s);
            } else {
                seconds.add(m * 60L + s);
            }
        }
        return List.copyOf(seconds);
    }

    String videoTitle(){
        return Objects.toString(scope.get("video_title"),"").strip();
    }
    List<Long> corePictureTimes(){
        if(videoDetails==null)return List.of();
        return topics.stream().filter(topic->!preferSelectedFrame(topic)).map(this::danmakuPictureTime).filter(Objects::nonNull).distinct().toList();
    }
    List<Long> corePictureCandidateTimes(){
        if(videoDetails==null)return List.of();
        return topics.stream().filter(topic->!preferSelectedFrame(topic)).flatMap(topic->danmakuCandidateTimes(topic).stream()).distinct().toList();
    }
    List<VisionModelPort.DanmakuPictureCandidates> danmakuPictureCandidates(Map<Long,VideoContent.Frame> exact){
        if(videoDetails==null || exact==null || exact.isEmpty())return List.of();
        var groups=new ArrayList<VisionModelPort.DanmakuPictureCandidates>();
        for(var topic:topics){
            if(preferSelectedFrame(topic))continue;
            var candidates=new ArrayList<VideoContent.Frame>();
            for(Long at:danmakuCandidateTimes(topic)){
                var frame=exact.get(at);
                if(validPicture(frame) && frame.atMs()==at)candidates.add(frame);
            }
            if(candidates.isEmpty())continue;
            var samples=topic.representatives().stream().filter(rep->rep.source()==Source.DANMAKU)
                    .map(FeedbackCompression.Representative::text).filter(text->text!=null && !text.isBlank())
                    .limit(2).toList();
            groups.add(new VisionModelPort.DanmakuPictureCandidates(topic.id(),topic.title(),topic.observation(),samples,candidates));
        }
        return List.copyOf(groups);
    }
    FeedbackReportJson withPictures(List<VideoContent.Frame> thumbnails,Map<Long,VideoContent.Frame> exact){
        return withPictures(thumbnails,exact,Map.of(),Set.of());
    }
    FeedbackReportJson withPictures(List<VideoContent.Frame> thumbnails,Map<Long,VideoContent.Frame> exact,
            Map<String,Long> chosenDanmaku,Set<String> droppedDanmaku){
        if(videoDetails==null || thumbnails.isEmpty() && exact.isEmpty())return this;
        var sampled=new HashMap<Long,VideoContent.Frame>();
        for(var frame:thumbnails)if(videoDetails.sampledAtMs().contains(frame.atMs()) && validPicture(frame))sampled.put(frame.atMs(),frame);
        var details=new VideoDetails(videoDetails.startMs(),videoDetails.endMs(),videoDetails.sampledAtMs(),videoDetails.moments(),
                videoDetails.transcriptAvailable(),videoDetails.momentMatchMaxGapMs(),FeedbackReportTimeline.frames(playback,sampled.values()));
        var chosen=chosenDanmaku==null?Map.<String,Long>of():chosenDanmaku;
        var dropped=droppedDanmaku==null?Set.<String>of():droppedDanmaku;
        return new FeedbackReportJson(schemaVersion,title,summary,topics.stream().map(topic->picture(topic,sampled,exact,chosen,dropped)).toList(),
                otherTopics,method,videoSummary,scope,dataAsOf,videoCoverage,unclassifiedExamples,daily,playback,details,keywords,originalSearchPool,overallSummary);
    }
    FeedbackReportJson attachVideoPictures(VideoAnalysisService videoAnalysis,VideoContent.Facts video,AccessScope owner,CallControl control){
        if(videoAnalysis==null || video==null)return this;
        var pictures=videoAnalysis.reportPictures(video,corePictureCandidateTimes(),owner,control);
        if(pictures==null)return this;
        var candidates=danmakuPictureCandidates(pictures.exactFrames());
        var selection=candidates.isEmpty()?VisionModelPort.DanmakuPictureSelection.EMPTY
                :videoAnalysis.selectDanmakuPictures(video,candidates,videoTitle(),owner,control);
        if(selection==null)selection=VisionModelPort.DanmakuPictureSelection.EMPTY;
        var updated=withPictures(pictures.thumbnails(),pictures.exactFrames(),selection.chosen(),selection.dropped());
        var sampledTimes = new HashSet<>(video.sampledAtMs());
        var observations = new HashMap<Long, String>();
        for (var moment : video.moments()) observations.put(moment.atMs(), moment.observation());
        var captions = new LinkedHashMap<Long, String>();
        var finalPictures = updated.finalPictures();
        for (var frame : finalPictures) {
            long at = frame.atMs();
            if (!sampledTimes.contains(at)) continue;
            String observation = observations.get(at);
            if (!hasTextCaption(observation)) continue;
            String withoutTime = CAPTION_TIME_PREFIX.matcher(observation.strip()).replaceFirst("");
            // Dense numeric observations need a fresh caption based on the attached frame alone.
            if (withoutTime.length() > 48 && CAPTION_NUMBER.matcher(withoutTime).results().limit(3).count() == 3)
                continue;
            String sampled = sampledCaption(observation);
            if (hasTextCaption(sampled)) captions.put(at, sampled);
        }
        var needsCaption = finalPictures.stream().filter(frame -> !captions.containsKey(frame.atMs())).toList();
        if (!needsCaption.isEmpty()) {
            var fallback = videoAnalysis.captionReportPictures(video, needsCaption, updated.videoTitle(), owner, control);
            if (fallback != null) for (var frame : needsCaption) {
                String caption = fallback.get(frame.atMs());
                if (hasTextCaption(caption)) captions.put(frame.atMs(), caption);
            }
        }
        return updated.withPictureCaptions(captions);
    }
    private static boolean hasTextCaption(String caption) {
        return caption != null && !caption.isBlank();
    }
    private static String sampledCaption(String observation) {
        String text = observation.strip().replaceAll("\\s+", " ");
        if (text.length() <= 120) return text;
        // Keep a readable clause and give precedence to a clearly observed on-screen label.
        var sentences = Arrays.stream(text.split("(?<=[。！？；])")).map(String::strip).toList();
        return sentences.stream().filter(sentence -> sentence.length() <= 120
                        && (sentence.contains("字幕") || sentence.contains("屏幕") || sentence.contains("标牌")))
                .findFirst().orElseGet(() -> {
                    String first = sentences.get(0);
                    return first.length() <= 120 ? first : first.substring(0, first.offsetByCodePoints(0, Math.min(96, first.codePointCount(0, first.length())))) + "…";
                });
    }
    private Long firstSelectedFrameMs(TopicView topic){
        if(topic.selectedFrameMs()==null)return null;
        var valid=new ArrayList<Long>();
        for(Long candidateAt:topic.selectedFrameMs()){
            if(candidateAt!=null && candidateAt>=videoDetails.startMs() && candidateAt<videoDetails.endMs()
                    && videoDetails.sampledAtMs().contains(candidateAt))valid.add(candidateAt);
        }
        if(valid.isEmpty())return null;
        var cited=comparisonTimestampSeconds(topic.videoComparison());
        if(!cited.isEmpty()){
            for(Long candidateAt:valid){
                if(cited.contains(candidateAt/1000L))return candidateAt;
            }
        }
        return valid.get(0);
    }
    private Long comparisonSampledFrameMs(TopicView topic){
        if(videoDetails==null || topic.videoComparison()==null || topic.videoComparison().isBlank())return null;
        var cited=comparisonTimestampSeconds(topic.videoComparison());
        if(cited.size()!=1)return null;
        long targetSec=cited.get(0);
        for(Long sampledAt:videoDetails.sampledAtMs()){
            if(sampledAt!=null && sampledAt>=videoDetails.startMs() && sampledAt<videoDetails.endMs()
                    && sampledAt/1000L==targetSec)return sampledAt;
        }
        return null;
    }
    private boolean preferSelectedFrame(TopicView topic){
        Long selectedAt=firstSelectedFrameMs(topic);
        if(selectedAt!=null){
            if(topic.videoComparison()!=null && !topic.videoComparison().isBlank())return true;
            Long danmakuAt=danmakuPictureTime(topic);
            return danmakuAt==null || Math.abs(selectedAt-danmakuAt)>5_000L;
        }
        return danmakuPictureTime(topic)!=null && comparisonSampledFrameMs(topic)!=null;
    }
    private Long danmakuPictureTime(TopicView topic){
        var times=topic.representatives().stream().filter(rep->rep.source()==Source.DANMAKU)
                .map(FeedbackCompression.Representative::playbackMs)
                .filter(at->at!=null && at>=videoDetails.startMs() && at<videoDetails.endMs())
                .sorted().toList();
        return times.isEmpty()?null:times.get((times.size()-1)/2);
    }
    private List<Long> danmakuCandidateTimes(TopicView topic){
        if(videoDetails==null)return List.of();
        Long anchor=danmakuPictureTime(topic);
        if(anchor==null)return List.of();
        var candidates=new ArrayList<Long>(3);
        long before=Math.max(videoDetails.startMs(),anchor-3_000L);
        if(anchor-before>=1_000L)candidates.add(before);
        candidates.add(anchor);
        // A seek to endMs - 1 can land after the last decodable frame.
        if(videoDetails.endMs()-anchor>2_000L)candidates.add(anchor+2_000L);
        return List.copyOf(candidates);
    }
    List<VideoContent.Frame> finalPictures(){
        var byAt=new java.util.LinkedHashMap<Long,VideoContent.Frame>();
        for(var topic:topics){
            if(validPicture(topic.picture()))byAt.putIfAbsent(topic.picture().atMs(),topic.picture());
        }
        return List.copyOf(byAt.values());
    }
    FeedbackReportJson withPictureCaptions(Map<Long,String> captions){
        if(captions==null || captions.isEmpty())return this;
        var updated=topics.stream().map(topic->{
            if(!validPicture(topic.picture()))return topic;
            String caption=captions.get(topic.picture().atMs());
            if(caption==null || caption.isBlank())return topic;
            return new TopicView(topic.id(),topic.title(),topic.observation(),topic.recommendation(),topic.commentCount(),topic.danmakuCount(),
                    topic.representatives(),topic.selectedFrameMs(),topic.picture(),topic.tone(),topic.replyDraft(),caption.strip(),topic.videoComparison(),topic.kind());
        }).toList();
        return new FeedbackReportJson(schemaVersion,title,summary,updated,otherTopics,method,videoSummary,scope,dataAsOf,
                videoCoverage,unclassifiedExamples,daily,playback,videoDetails,keywords,originalSearchPool,overallSummary);
    }
    private TopicView picture(TopicView topic,Map<Long,VideoContent.Frame> sampled,Map<Long,VideoContent.Frame> exact,
            Map<String,Long> chosenDanmaku,Set<String> droppedDanmaku){
        if (topic.interactionNoise()) return topic;
        VideoContent.Frame frame=null;
        if(preferSelectedFrame(topic)){
            Long preferredAt=firstSelectedFrameMs(topic);
            if(preferredAt==null)preferredAt=comparisonSampledFrameMs(topic);
            if(preferredAt!=null){
                var candidate=sampled.get(preferredAt);
                if(validPicture(candidate))frame=candidate;
            }
            if(!validPicture(frame) && topic.selectedFrameMs()!=null){
                for(Long candidateAt:topic.selectedFrameMs()){
                    if(candidateAt==null)continue;
                    var candidate=sampled.get(candidateAt);
                    if(validPicture(candidate)){
                        frame=candidate;
                        break;
                    }
                }
            }
        }else if(!droppedDanmaku.contains(topic.id())){
            Long chosenAt=chosenDanmaku.get(topic.id());
            if(chosenAt!=null && danmakuCandidateTimes(topic).contains(chosenAt)){
                frame=exact.get(chosenAt);
                if(frame!=null && frame.atMs()!=chosenAt)frame=null;
            }else{
                Long at=danmakuPictureTime(topic);
                frame=at==null?null:exact.get(at);
                if(frame!=null && frame.atMs()!=at)frame=null;
            }
        }
        if(!validPicture(frame))return topic;
        return new TopicView(topic.id(),topic.title(),topic.observation(),topic.recommendation(),topic.commentCount(),topic.danmakuCount(),
                topic.representatives(),topic.selectedFrameMs(),frame,topic.tone(),topic.replyDraft(),topic.pictureCaption(),topic.videoComparison(),topic.kind());
    }
    private static boolean validPicture(VideoContent.Frame frame){
        return frame!=null && frame.jpegBase64()!=null && frame.jpegBase64().length()<=24_000 && frame.jpegBase64().matches("[A-Za-z0-9+/=]+");
    }
    FeedbackReportJson forCreator(List<Original> records){
        return new FeedbackReportJson(schemaVersion,title,summary,topics,otherTopics,creatorCounts(),videoSummary,scope,dataAsOf,
                videoCoverage,unclassifiedExamples,daily,playback,videoDetails,keywords,records,overallSummary);
    }
    FeedbackReportJson withFullStatistics(Map<String,Long> dailyCounts,FeedbackPlaybackTrend timeline){
        var fullMethod=new LinkedHashMap<String,Object>(method);
        fullMethod.put("statistics_available",true);
        return new FeedbackReportJson(schemaVersion,title,summary,topics,otherTopics,fullMethod,videoSummary,scope,dataAsOf,
                videoCoverage,unclassifiedExamples,dailyCounts,timeline,videoDetails,keywords,originalSearchPool,overallSummary);
    }
    public Map<String,Object> creatorCounts(){
        var counts=new LinkedHashMap<String,Object>();
        for(var key:List.of("eligible_comments","eligible_danmaku","topics")){
            if(method.containsKey(key))counts.put(key,method.get(key));
        }
        return Map.copyOf(counts);
    }
    public long eligibleCount(){
        return eligibleCount("eligible_comments")+eligibleCount("eligible_danmaku");
    }
    private long eligibleCount(String key){
        return method.get(key) instanceof Number value?value.longValue():0;
    }
    public byte[] html() {
        return FeedbackReportHtml.render(this, originalSearchPool::forEach);
    }
}
