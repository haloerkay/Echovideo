package com.tianmu.agent.video;

import com.tianmu.agent.core.VideoContent;

import com.fasterxml.jackson.databind.JsonNode;
import com.tianmu.agent.core.AgentException;
import java.time.Instant;
import java.util.ArrayList;

/** Provider output is not evidence until it is anchored to the authorized sample. */
final class VideoFactsValidator {
    static void source(VideoContent.Source source, long videoId) {
        if (source == null || source.videoId() != videoId || source.durationMs() <= 0 || source.durationMs() > 3_600_000
                || source.sourceVersion() == null || !source.sourceVersion().matches("[a-f0-9]{64}"))
            throw new AgentException("INVALID_EVIDENCE", "Invalid video source");
    }

    static void media(VideoContent.Source source, VideoContent.Media media, long from, long to) {
        media(source, media, from, to, VideoContent.Sampling.MAX_FRAMES);
    }
    static void media(VideoContent.Source source, VideoContent.Media media, long from, long to, int maxFrames) {
        if (media == null || !source.equals(media.source()) || media.startMs() != from || media.endMs() != to
                || media.frames() == null || media.frames().isEmpty() || media.frames().size() > maxFrames)
            throw new AgentException("INVALID_EVIDENCE", "Video sample does not match authorized source and range");
        for (var frame : media.frames()) {
            if (frame == null || frame.atMs() < from || frame.atMs() >= to || frame.jpegBase64() == null || frame.jpegBase64().length() > 140_000)
                throw new AgentException("INVALID_EVIDENCE", "Frame outside requested range");
        }
    }

    static VideoContent.Facts facts(VideoContent.Media media, JsonNode response, String transcript, String model) {
        return facts(media, response, transcript, model, null);
    }
    static VideoContent.Facts facts(VideoContent.Media media, JsonNode response, String transcript, String model,
                                   com.tianmu.agent.video.content.TimedTranscript timed) {
        try {
            if (timed != null && (timed.clipStartMs() != media.startMs() || timed.clipEndMs() != media.endMs()
                    || !timed.rawText().equals(transcript))) throw new IllegalArgumentException();
            if (response == null || !response.path("summary").isTextual() || !response.path("moments").isArray()) throw new IllegalArgumentException();
            var moments = new ArrayList<VideoContent.Moment>();
            for (JsonNode moment : response.path("moments")) {
                if (!moment.path("atMs").isIntegralNumber() || !moment.path("atMs").canConvertToLong() || !moment.path("observation").isTextual())
                    throw new IllegalArgumentException();
                moments.add(new VideoContent.Moment(moment.path("atMs").longValue(), moment.path("observation").textValue()));
            }
            var sampledAtMs = media.frames().stream().map(VideoContent.Frame::atMs).toList();
            if (!moments.isEmpty() && moments.size() == sampledAtMs.size()
                    && sampledAtMs.get(0) > media.startMs()
                    && moments.get(0).atMs() >= media.startMs() && moments.get(0).atMs() < sampledAtMs.get(0)) {
                boolean tailExact = true;
                for (int i = 1; i < moments.size(); i++) {
                    if (moments.get(i).atMs() != sampledAtMs.get(i)) {
                        tailExact = false;
                        break;
                    }
                }
                if (tailExact) {
                    moments.set(0, new VideoContent.Moment(sampledAtMs.get(0), moments.get(0).observation()));
                    com.tianmu.agent.harness.trace.TraceAttributes.apply(
                            io.opentelemetry.api.trace.Span.current(), java.util.Map.of("model.response_repaired", true));
                }
            }
            return new VideoContent.Facts("video-content-v1", media.source().videoId(), media.source().sourceVersion(), media.startMs(), media.endMs(),
                    response.path("summary").textValue(), moments, transcript, transcript.isBlank() ? "SAMPLED_FRAMES" : "SAMPLED_FRAMES_AND_AUDIO_TRANSCRIPT",
                    sampledAtMs, model, Instant.now(),
                    timed == null ? null : timed.precision().name(), timed == null ? null : timed.segments().stream()
                    .map(s -> new VideoContent.TranscriptSegment(s.startMs(), s.endMs(), s.text())).toList());
        } catch (IllegalArgumentException e) {
            throw new AgentException("INVALID_VIDEO_ANALYSIS", "Vision response must cite provided frame timestamps and bounded text");
        }
    }
}
