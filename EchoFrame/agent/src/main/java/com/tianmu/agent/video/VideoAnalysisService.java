package com.tianmu.agent.video;

import com.tianmu.agent.core.VideoContent;

import com.fasterxml.jackson.databind.*;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.harness.trace.*;
import com.tianmu.agent.runtime.control.CallControl;
import io.opentelemetry.api.trace.*;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.stereotype.Component;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.time.*;
import java.util.*;
import java.util.function.Supplier;

@Component
@EnableConfigurationProperties({VideoModelProperties.class, VideoReusePolicy.class, VideoSamplingPolicy.class})
public final class VideoAnalysisService {
    static final String FACT_FOCUS="提取通用画面事实：主体、场景、可见动作、构图及可见文字。按采样时间逐项记录，不围绕某个运营问题筛选，不提供建议。";
    private final VideoModelProperties config;
    private final ObjectProvider<VideoContentPort> ports;
    private final VideoContentCache cache;
    private final VisionModelPort vision;
    private final TranscriptionPort transcription;
    private final VideoAnalysisFlights flights;
    private final Tracer tracer;
    private final VideoUnderstanding understanding;
    public record ReportPictures(List<VideoContent.Frame> thumbnails, Map<Long, VideoContent.Frame> exactFrames) {
        public ReportPictures {
            thumbnails = List.copyOf(thumbnails);
            exactFrames = Map.copyOf(exactFrames);
        }
    }
    private static final ReportPictures NO_PICTURES = new ReportPictures(List.of(), Map.of());
    @org.springframework.beans.factory.annotation.Autowired private RecentVideoMaterials recent=new RecentVideoMaterials();
    @org.springframework.beans.factory.annotation.Autowired private VideoReusePolicy reuse=VideoReusePolicy.defaults();
    @org.springframework.beans.factory.annotation.Autowired private VideoSamplingPolicy samplingPolicy=VideoSamplingPolicy.defaults();

    @org.springframework.beans.factory.annotation.Autowired
    public VideoAnalysisService(VideoModelProperties config, ObjectProvider<VideoContentPort> ports, VideoContentCache cache,
                                Tracer tracer, VisionModelPort vision, TranscriptionPort transcription, VideoAnalysisFlights flights,
                                VideoUnderstanding understanding) {
        this.config = config; this.ports = ports; this.cache = cache; this.tracer = tracer;
        this.vision = vision; this.transcription = transcription; this.flights = flights;
        this.understanding = understanding;
    }
    public VideoAnalysisService(VideoModelProperties config, ObjectProvider<VideoContentPort> ports, VideoContentCache cache,
                                Tracer tracer, VisionModelPort vision, TranscriptionPort transcription, VideoAnalysisFlights flights) {
        this(config,ports,cache,tracer,vision,transcription,flights,new VideoUnderstanding(VideoUnderstandingPolicy.defaults()));
    }
    VideoAnalysisService(VideoModelProperties config, ObjectProvider<VideoContentPort> ports, VideoContentCache cache, ObjectMapper json, Tracer tracer, HttpClient http) {
        this(config, ports, cache, tracer, new VideoModelClient(config, json, http));
    }
    public VideoAnalysisService(VideoModelProperties config, ObjectProvider<VideoContentPort> ports, VideoContentCache cache, ObjectMapper json, Tracer tracer) {
        this(config, ports, cache, tracer, new VideoModelClient(config, json));
    }
    private VideoAnalysisService(VideoModelProperties config, ObjectProvider<VideoContentPort> ports, VideoContentCache cache, Tracer tracer, VideoModelClient model) {
        this(config, ports, cache, tracer, model, model, new VideoAnalysisFlights());
    }
    public VideoContent.Facts analyze(long videoId, Long start, Long end, String focus, AccessScope scope, CallControl control) {
        return analyze(videoId, start, end, focus, scope, control, false, false);
    }

    public VideoContent.Facts refresh(long videoId, Long start, Long end, String focus, AccessScope scope, CallControl control) {
        return analyze(videoId, start, end, focus, scope, control, true, false);
    }

    public VideoContent.Facts readScreenText(long videoId, long start, long end, AccessScope scope,
                                             CallControl control, boolean forceRefresh) {
        return analyze(videoId, start, end, ScreenTextEvidence.FOCUS, scope, control, forceRefresh, true);
    }

    private VideoContent.Facts analyze(long videoId, Long start, Long end, String focus, AccessScope scope,
                                       CallControl control, boolean forceRefresh, boolean screenText) {
        VideoAnalysisFlights.checkpoint(control);
        if (!scope.readableVideoIds().contains(videoId)) throw new AgentException("FORBIDDEN", "Video outside prepared scope");
        if (!config.enabled()) throw new AgentException("VIDEO_CONTENT_UNAVAILABLE", "Video understanding is not configured; do not claim to have watched the video");
        VideoContentPort port = ports.getIfAvailable();
        if (port == null) throw new AgentException("VIDEO_CONTENT_UNAVAILABLE", "No authorized video content adapter");
        if ((start == null) != (end == null) || focus == null || focus.length() > 500) throw new AgentException("INVALID_ARGUMENTS", "Provide both playback bounds or neither");
        VideoContent.Source source = stage("video.source", () -> {
            TraceDetails.input(Map.of("video_id",videoId)); return port.source(videoId,scope,control);
        });
        VideoFactsValidator.source(source, videoId);
        long from = start == null ? 0 : start, to = end == null ? source.durationMs() : end;
        if (from < 0 || to <= from || to > source.durationMs() || start != null && to-from > 120_000)
            throw new AgentException("INVALID_ARGUMENTS", "Explicit intervals must be inside the video and at most 120 seconds");
        TraceAttributes.apply(Span.current(),Map.of("video.id",videoId,"video.source_version",source.sourceVersion(),"video.start_ms",from,"video.end_ms",to,"video.fact_strategy",
                understanding.strategy().equals("speech-assisted-vision-v1")?"generic_v6_timed":"generic_v7_independent_av"));
        TraceAttributes.apply(Span.current(),Map.of("video.understanding_strategy",understanding.strategy()));
        var sampling = sampling(control);
        String genericKey = cacheKey(scope, source, from, to, sampling);
        String key = screenText ? hash(genericKey + ":" + ScreenTextEvidence.VERSION) : genericKey;
        VideoContent.Facts prior = forceRefresh ? null : cached(key, source, from, to);
        TraceAttributes.apply(Span.current(), Map.of("video.cache_hit", prior != null, "video.force_refresh", forceRefresh));
        if (prior != null) { VideoAnalysisFlights.checkpoint(control);if (!screenText) recent.remember(namespace(scope,source,sampling),key,prior);TraceAttributes.apply(Span.current(),Map.of("video.cache_age_ms",Math.max(0,Duration.between(prior.analyzedAt(),Instant.now()).toMillis())));recordCoverage(prior);return prior; }
        Supplier<VideoContent.Facts> fresh = () -> analyzeUncached(
                videoId, from, to, screenText ? ScreenTextEvidence.FOCUS : FACT_FOCUS, scope, source, port, key, sampling, control);
        VideoContent.Facts result = forceRefresh ? fresh.get() : flights.run(key, control, () -> {
            VideoContent.Facts cached = cached(key, source, from, to);
            return cached == null ? fresh.get() : cached;
        });
        VideoAnalysisFlights.checkpoint(control);
        VideoContent.Source current = stage("video.source", () -> port.source(videoId, scope, control));
        if (!source.equals(current)) throw new AgentException("INVALID_EVIDENCE", "Video source changed during analysis");
        VideoAnalysisFlights.checkpoint(control);
        if (!screenText) recent.remember(namespace(scope, source, sampling), key, result);
        recordCoverage(result);
        return result;
    }
    private VideoContent.Sampling sampling(CallControl control) {
        return control.frozenContext() == null ? samplingPolicy.snapshot() : control.frozenContext().videoSampling();
    }
    private String cacheKey(AccessScope scope, VideoContent.Source source, long from, long to, VideoContent.Sampling sampling) {
        String revision = understanding.strategy().equals("speech-assisted-vision-v1")
                ? "video-facts-v6:timed-transcript:sampled12:generic-v1"
                : "video-facts-v7:independent-av:sampled12:generic-v1";
        if (from > 0 || to < source.durationMs()) revision += ":bounded-text-v4";
        if (sampling != null) revision += ":" + sampling.cacheIdentity();
        return hash(String.join("|", List.of(scope.tenantId(), scope.userId(), Long.toString(source.videoId()), source.sourceVersion(),
                Long.toString(from), Long.toString(to), config.baseUrl().toString(), config.provider(), config.model(),
                transcriptionModel(), revision, FACT_FOCUS).stream().map(VideoAnalysisService::hash).toList()));
    }

    /** Extracts report assets from the authorized source without another vision or audio request. */
    public ReportPictures reportPictures(VideoContent.Facts facts, Collection<Long> positions, AccessScope scope, CallControl control) {
        control.checkpoint();
        var port = ports.getIfAvailable();
        if (port == null || !scope.readableVideoIds().contains(facts.videoId())) return NO_PICTURES;
        try {
            var source = stage("video.source", () -> port.source(facts.videoId(), scope, control));
            VideoFactsValidator.source(source, facts.videoId());
            if (!source.sourceVersion().equals(facts.sourceVersion()) || facts.endMs() > source.durationMs()) return NO_PICTURES;
            var thumbnails = cache.thumbnails(cacheKey(scope,source,facts.startMs(),facts.endMs(),facts.sampling()));
            var exact = new LinkedHashMap<Long, VideoContent.Frame>();
            for (long at : new LinkedHashSet<>(positions)) {
                control.checkpoint();
                if (at < facts.startMs() || at >= facts.endMs()) continue;
                try {
                    var frame = stage("video.report_frame", () -> {
                        TraceDetails.input(Map.of("video_id",facts.videoId(),"at_ms",at));
                        return port.exactFrame(facts.videoId(),source.sourceVersion(),at,scope,control);
                    });
                    if (frame == null || frame.atMs() != at) continue;
                    var picture = VideoReportImages.thumbnail(frame);
                    if (picture != null) exact.put(at,picture);
                } catch (IllegalStateException failure) {
                    control.checkpoint();
                    // An optional local frame may be unavailable even for an in-range timestamp.
                    if (!(failure.getCause() instanceof java.io.IOException) || Thread.currentThread().isInterrupted())
                        throw failure;
                } catch (AgentException e) {
                    checkPictureFailure(e,control);
                    if (Set.of("FORBIDDEN","UNAUTHORIZED","AUTH_CONTEXT_EXPIRED","VIDEO_VERSION_CHANGED").contains(e.code())) return NO_PICTURES;
                }
            }
            if (thumbnails.isEmpty() && exact.isEmpty()) return NO_PICTURES;
            var current = stage("video.source", () -> port.source(facts.videoId(), scope, control));
            control.checkpoint();
            return source.equals(current) ? new ReportPictures(thumbnails,exact) : NO_PICTURES;
        } catch (AgentException e) {
            checkPictureFailure(e,control);
            return NO_PICTURES;
        }
    }
    private static void checkPictureFailure(AgentException e, CallControl control) {
        control.checkpoint();
        if ("CANCELLED".equals(e.code()) || "DEADLINE_EXCEEDED".equals(e.code())) throw e;
    }
    /** Selects the best-matching candidate frame (or drops unrelated frames) for danmaku-located topics. */
    public VisionModelPort.DanmakuPictureSelection selectDanmakuPictures(VideoContent.Facts facts,
            List<VisionModelPort.DanmakuPictureCandidates> groups, String videoTitle,
            AccessScope scope, CallControl control) {
        control.checkpoint();
        if (facts == null || groups == null || groups.isEmpty() || !config.enabled() || vision == null) {
            return VisionModelPort.DanmakuPictureSelection.EMPTY;
        }
        if (scope == null || !scope.readableVideoIds().contains(facts.videoId())) {
            return VisionModelPort.DanmakuPictureSelection.EMPTY;
        }
        try {
            var selection = stage("video.model.report_pick", () -> {
                TraceDetails.input(Map.of("video_id", facts.videoId(), "group_count", groups.size()));
                return vision.selectDanmakuPictures(groups, videoTitle == null ? "" : videoTitle, control);
            });
            return selection == null ? VisionModelPort.DanmakuPictureSelection.EMPTY : selection;
        } catch (AgentException e) {
            checkPictureFailure(e, control);
            return VisionModelPort.DanmakuPictureSelection.EMPTY;
        } catch (RuntimeException ignored) {
            control.checkpoint();
            return VisionModelPort.DanmakuPictureSelection.EMPTY;
        }
    }
    /** Generates concise captions for the final selected report pictures without failing the report on vision hiccups. */
    public Map<Long, String> captionReportPictures(VideoContent.Facts facts, List<VideoContent.Frame> pictures,
            String videoTitle, AccessScope scope, CallControl control) {
        control.checkpoint();
        if (facts == null || pictures == null || pictures.isEmpty() || !config.enabled() || vision == null) {
            return Map.of();
        }
        if (scope == null || !scope.readableVideoIds().contains(facts.videoId())) return Map.of();
        try {
            var captions = stage("video.model.report_caption", () -> {
                TraceDetails.input(Map.of("video_id", facts.videoId(), "picture_count", pictures.size()));
                return vision.captionReportPictures(pictures, videoTitle == null ? "" : videoTitle, control);
            });
            return captions == null ? Map.of() : Map.copyOf(captions);
        } catch (AgentException e) {
            checkPictureFailure(e, control);
            return Map.of();
        } catch (RuntimeException ignored) {
            control.checkpoint();
            return Map.of();
        }
    }
    public boolean reuseEnabled(){return reuse.enabled();}
    private String namespace(AccessScope scope,VideoContent.Source source,VideoContent.Sampling sampling){
        return hash(String.join("|",List.of(scope.tenantId(),scope.userId(),Long.toString(source.videoId()),source.sourceVersion(),
                config.baseUrl().toString(),config.provider(),config.model(),transcriptionModel(),understanding.strategy(),
                sampling == null ? "sampled12" : sampling.cacheIdentity()).stream().map(VideoAnalysisService::hash).toList()));
    }
    /** CURRENT only: preserve the complete dependency interval of every reused clip. */
    public List<VideoContent.Facts> analyzeCurrent(long id,long from,long to,long allowedStart,String focus,AccessScope scope,CallControl control){
        if(!reuse.enabled())return List.of(analyze(id,from,to,focus,scope,control));
        if(focus==null || focus.length()>500 || allowedStart<0 || allowedStart>from || to<=from || to-allowedStart>90000 || to-from>30000)
            throw new AgentException("INVALID_ARGUMENTS","Invalid current-video reuse window");
        VideoAnalysisFlights.checkpoint(control);
        if(!scope.readableVideoIds().contains(id))throw new AgentException("FORBIDDEN","Video outside prepared scope");
        var port=ports.getIfAvailable();if(port==null || !config.enabled())throw new AgentException("VIDEO_CONTENT_UNAVAILABLE","Video understanding unavailable");
        var source=port.source(id,scope,control);VideoFactsValidator.source(source,id);
        if(to>source.durationMs())throw new AgentException("INVALID_ARGUMENTS","Range exceeds video");
        var prior=recent.find(namespace(scope,source,sampling(control)),from,to,allowedStart,source,cache);
        if(prior.isEmpty())return List.of(analyze(id,from,to,focus,scope,control));
        var parts=new ArrayList<VideoContent.Facts>();parts.add(prior.get());
        if(prior.get().endMs()<to){
            // A one-second overlap retains spoken words at the join. Both original clips remain separate.
            long tail=Math.max(from,prior.get().endMs()-1000);
            parts.add(analyze(id,tail,to,focus,scope,control));
        }
        var current=port.source(id,scope,control);
        if(!source.equals(current) || parts.stream().anyMatch(p->!p.sourceVersion().equals(source.sourceVersion())))
            throw new AgentException("INVALID_EVIDENCE","Source changed during material reuse");
        VideoAnalysisFlights.checkpoint(control);
        TraceAttributes.apply(Span.current(),Map.of("video.material_reuse",true,"video.reused_duration_ms",prior.get().endMs()-from,"video.material_parts",parts.size()));
        return List.copyOf(parts);
    }
    private static void recordCoverage(VideoContent.Facts facts){TraceAttributes.apply(Span.current(),Map.of("video.frame_count",facts.sampledAtMs().size(),"video.transcript_available",!facts.transcript().isBlank(),"video.sampled_at_ms",facts.sampledAtMs().stream().map(Object::toString).toList()));}
    private VideoContent.Facts cached(String key,VideoContent.Source source,long from,long to){
        var facts=cache.get(key);if(facts==null)return null;
        if(facts.videoId()!=source.videoId() || !facts.sourceVersion().equals(source.sourceVersion()) || facts.startMs()!=from || facts.endMs()!=to){cache.invalidate(key);return null;}
        return facts;
    }
    private VideoContent.Facts analyzeUncached(long videoId, long from, long to, String focus, AccessScope scope,
                                               VideoContent.Source source, VideoContentPort port, String key,
                                               VideoContent.Sampling sampling, CallControl control) {
        int limit = sampling == null ? VideoContent.Sampling.MAX_FRAMES : sampling.maximumFor(source.durationMs());
        VideoContent.Media media = stage("video.extract", () -> {
            TraceDetails.input(Map.of("video_id",videoId,"source_version",source.sourceVersion(),"start_ms",from,"end_ms",to));
            return sampling == null ? port.media(videoId,source.sourceVersion(),from,to,scope,control)
                    : port.media(videoId,source.sourceVersion(),from,to,limit,scope,control);
        });
        VideoFactsValidator.media(source, media, from, to, limit);
        var result=understanding.understand(control,
            audioControl -> !ScreenTextEvidence.FOCUS.equals(focus) && !transcriptionModel().isBlank()
                    && media.audioBase64()!=null && !media.audioBase64().isBlank()
                ? stage("video.model.transcription", () -> transcription.transcribeTimed(media.audioBase64(),from,to,audioControl)) : null,
            (speech,visualControl) -> stage("video.model.vision", () -> vision.understand(media,focus,speech,visualControl)));
        var timed=result.transcript();
        String speech = timed == null ? "" : timed.rawText();
        JsonNode response = result.visual();
        var facts = VideoFactsValidator.facts(media, response, speech, config.model(), timed).withSampling(sampling);
        var thumbnails = new ArrayList<VideoContent.Frame>();
        for (var frame : media.frames()) {
            control.checkpoint();
            var picture = VideoReportImages.thumbnail(frame);
            if (picture != null) thumbnails.add(picture);
        }
        VideoAnalysisFlights.checkpoint(control);
        if (thumbnails.isEmpty()) cache.put(key, facts);
        else cache.put(key, facts, thumbnails);
        return facts;
    }
    private String transcriptionModel(){String selected=transcription.modelName();return selected==null || selected.isBlank()?config.transcriptionModel():selected;}
    private <T> T stage(String name, Supplier<T> operation) {
        Span span=tracer.spanBuilder(name).startSpan(); TraceNode.begin(span,name);
        if (name.contains("model")) TraceAttributes.apply(span,Map.of("model.name",name.endsWith("transcription")?transcriptionModel():config.model(),"model.provider",name.endsWith("transcription") && transcriptionModel().equals(com.tianmu.agent.video.content.BailianTranscriptionClient.MODEL)?"bailian":config.provider(),"model.streaming",false));
        try (var scope=span.makeCurrent()) {
            T result=operation.get();
            if (result instanceof VideoContent.Source source) TraceDetails.output(source);
            if (result instanceof VideoContent.Media media) {
                TraceAttributes.apply(span,Map.of("video.frame_count",media.frames().size(),"video.audio_available",media.audioBase64()!=null&&!media.audioBase64().isBlank()));
                TraceDetails.output(Map.of("source",media.source(),"startMs",media.startMs(),"endMs",media.endMs(),"sampledAtMs",media.frames().stream().map(VideoContent.Frame::atMs).toList()));
            }
            TraceNode.success(span); return result;
        }
        catch (RuntimeException e) { TraceNode.failure(span,e); throw e; }
        finally { span.end(); }
    }
    private static String hash(String text) {
        try { return HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8))); }
        catch (Exception e) { throw new IllegalStateException(e); }
    }
}
