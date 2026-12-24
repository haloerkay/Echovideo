package com.tianmu.agent.feedback;

import com.tianmu.agent.core.VideoContent.Frame;

import java.util.Collection;
import java.util.Comparator;
import java.util.List;
import java.util.stream.IntStream;

final class FeedbackReportTimeline {
    private FeedbackReportTimeline() {}

    static List<Integer> peaks(FeedbackPlaybackTrend playback) {
        if (playback == null || playback.bucketMs() <= 0) return List.of();
        var counts = playback.counts();
        long max = counts.stream().mapToLong(Long::longValue).max().orElse(0);
        long threshold = Math.max(1, (max + 3) / 4);
        return IntStream.range(0, counts.size()).boxed().filter(i -> counts.get(i) >= threshold)
                .sorted(Comparator.<Integer>comparingLong(counts::get).reversed().thenComparingInt(Integer::intValue))
                .limit(3).sorted().toList();
    }

    static List<Frame> frames(FeedbackPlaybackTrend playback, Collection<Frame> sampled) {
        return peaks(playback).stream().map(index -> {
            long start = playback.binStart(index), end = playback.binEnd(index);
            long center = start + (end - start) / 2;
            return sampled.stream()
                    .filter(frame -> Math.abs(frame.atMs() - center) <= Math.max(3000, playback.bucketMs() / 2))
                    .min(Comparator.<Frame>comparingLong(frame -> Math.abs(frame.atMs() - center))
                            .thenComparingLong(Frame::atMs)).orElse(null);
        }).filter(java.util.Objects::nonNull).distinct().toList();
    }
}
