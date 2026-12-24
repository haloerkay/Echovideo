package com.tianmu.agent.core;

import java.util.*;

/** Frozen reading/coverage requirements; source selection never grants access to another video. */
public record AnalysisContract(Set<Source> sources, boolean reportRequired, Long videoStartMs, Long videoEndMs, boolean forceReanalysis,
                               @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_EMPTY) String reportFocus,
                               @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_DEFAULT) boolean forceVideoRefresh,
                               @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_DEFAULT) boolean screenTextOnly) {
    public AnalysisContract(Set<Source> sources, boolean reportRequired, Long start, Long end, boolean forceReanalysis,
                            String reportFocus, boolean forceVideoRefresh) {
        this(sources, reportRequired, start, end, forceReanalysis, reportFocus, forceVideoRefresh, false);
    }

    public AnalysisContract(Set<Source> sources, boolean reportRequired, Long start, Long end, boolean forceReanalysis, String reportFocus) {
        this(sources, reportRequired, start, end, forceReanalysis, reportFocus, false);
    }

    public AnalysisContract(Set<Source> sources, boolean reportRequired, Long start, Long end, boolean forceReanalysis) {
        this(sources, reportRequired, start, end, forceReanalysis, "");
    }
    public AnalysisContract(Set<Source> sources,boolean reportRequired,Long start,Long end){this(sources,reportRequired,start,end,false,"");}
    public AnalysisContract(Set<Source> sources, boolean reportRequired) { this(sources,reportRequired,null,null,false,""); }
    public enum Source { VIDEO, COMMENT, DANMAKU }
    public AnalysisContract {
        sources = Set.copyOf(sources);
        reportFocus = reportFocus == null ? "" : reportFocus.strip();
        if (sources.isEmpty()) throw new IllegalArgumentException("At least one analysis source is required");
        if (forceVideoRefresh && !sources.contains(Source.VIDEO))
            throw new IllegalArgumentException("Video refresh requires the video source");
        if((videoStartMs==null)!=(videoEndMs==null) || videoStartMs!=null && (videoStartMs<0 || videoEndMs<=videoStartMs || videoEndMs-videoStartMs>120_000))
            throw new IllegalArgumentException("Invalid frozen video bounds");
        if (screenTextOnly && (reportRequired || !sources.equals(Set.of(Source.VIDEO)) || videoStartMs == null))
            throw new IllegalArgumentException("Screen text requires a bounded video-only request");
        if (reportFocus.length() > 120) throw new IllegalArgumentException("Invalid report focus");
    }
    public AnalysisContract withReportFocus(String focus) {
        return new AnalysisContract(sources, reportRequired, videoStartMs, videoEndMs, forceReanalysis, focus, forceVideoRefresh, screenTextOnly);
    }
    public boolean includes(Source source) { return sources.contains(source); }
    public Set<Source> textSources() {
        var selected = EnumSet.copyOf(sources); selected.remove(Source.VIDEO); return Set.copyOf(selected);
    }
    /** Older saved specifications remain readable without reinterpreting their original words. */
    public static AnalysisContract legacy(String type) {
        return switch (type) {
            case "audience.report" -> new AnalysisContract(EnumSet.allOf(Source.class), true);
            case "danmaku.report" -> new AnalysisContract(Set.of(Source.DANMAKU), true);
            case "danmaku.overview", "video.metric" -> new AnalysisContract(Set.of(Source.DANMAKU), false);
            case "comments.analysis" -> new AnalysisContract(Set.of(Source.COMMENT), false);
            case "video.content", "video.transcript", "creator.draft" -> new AnalysisContract(Set.of(Source.VIDEO), false);
            default -> null;
        };
    }
}
