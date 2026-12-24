package com.tianmu.agent.video;

import com.tianmu.agent.core.VideoContent;

import com.fasterxml.jackson.databind.JsonNode;
import com.tianmu.agent.runtime.control.CallControl;
import java.util.List;
import java.util.Map;
import java.util.Set;

public interface VisionModelPort {
    record DanmakuPictureCandidates(String topicId, String topicTitle, String topicObservation,
            List<String> danmakuSamples, List<VideoContent.Frame> candidates) {
        public DanmakuPictureCandidates {
            topicId = topicId == null ? "" : topicId.strip();
            topicTitle = topicTitle == null ? "" : topicTitle;
            topicObservation = topicObservation == null ? "" : topicObservation;
            danmakuSamples = danmakuSamples == null ? List.of() : List.copyOf(danmakuSamples);
            candidates = candidates == null ? List.of() : List.copyOf(candidates);
        }
    }

    record DanmakuPictureSelection(Map<String, Long> chosen, Set<String> dropped) {
        public static final DanmakuPictureSelection EMPTY = new DanmakuPictureSelection(Map.of(), Set.of());

        public DanmakuPictureSelection {
            chosen = chosen == null ? Map.of() : Map.copyOf(chosen);
            dropped = dropped == null ? Set.of() : Set.copyOf(dropped);
        }

        public boolean isEmpty() {
            return chosen.isEmpty() && dropped.isEmpty();
        }
    }

    JsonNode understand(VideoContent.Media media, String focus, String transcript, CallControl control);

    default DanmakuPictureSelection selectDanmakuPictures(List<DanmakuPictureCandidates> groups,
            String videoTitle, CallControl control) {
        return DanmakuPictureSelection.EMPTY;
    }

    default Map<Long, String> captionReportPictures(List<VideoContent.Frame> frames, String videoTitle,
            CallControl control) {
        return Map.of();
    }
}
