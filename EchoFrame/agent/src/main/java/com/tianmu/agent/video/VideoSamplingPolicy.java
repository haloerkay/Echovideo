package com.tianmu.agent.video;

import com.tianmu.agent.core.VideoContent;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

@ConfigurationProperties("agent.video.initial-sampling")
public record VideoSamplingPolicy(@DefaultValue("6") int shortFrames, @DefaultValue("8") int mediumFrames) {
    public VideoSamplingPolicy {
        new VideoContent.Sampling(VideoContent.Sampling.DURATION_BANDS, shortFrames, mediumFrames);
    }

    public static VideoSamplingPolicy defaults() { return new VideoSamplingPolicy(6, 8); }

    public VideoContent.Sampling snapshot() {
        return new VideoContent.Sampling(VideoContent.Sampling.DURATION_BANDS, shortFrames, mediumFrames);
    }
}
