package com.tianmu.agent.video;

import com.tianmu.agent.core.VideoContent;

import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.runtime.control.CallControl;

public interface VideoContentPort {
    VideoContent.Source source(long videoId, AccessScope scope, CallControl control);
    VideoContent.Media media(long videoId, String version, long startMs, long endMs, AccessScope scope, CallControl control);
    default VideoContent.Media media(long videoId, String version, long startMs, long endMs, int maxFrames,
            AccessScope scope, CallControl control) {
        if (maxFrames < 1 || maxFrames > VideoContent.Sampling.MAX_FRAMES)
            throw new IllegalArgumentException("Invalid initial frame limit");
        var media = media(videoId, version, startMs, endMs, scope, control);
        if (media == null || media.frames() == null || media.frames().size() <= maxFrames
                || media.frames().size() > VideoContent.Sampling.MAX_FRAMES) return media;
        var frames = new java.util.ArrayList<VideoContent.Frame>(maxFrames);
        for (int i = 0; i < maxFrames; i++) {
            frames.add(media.frames().get(media.frames().size() * (2 * i + 1) / (2 * maxFrames)));
        }
        return new VideoContent.Media(media.source(), media.startMs(), media.endMs(), java.util.List.copyOf(frames), media.audioBase64());
    }
    default VideoContent.Frame exactFrame(long videoId,String version,long atMs,AccessScope scope,CallControl control){
        return null;
    }
}
