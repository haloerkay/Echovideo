package com.tianmu.agent.tool.builtin;

import com.tianmu.agent.application.FeedbackVisionFallback;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.FeedbackAnalysis.VisionFallbackReason;
import com.tianmu.agent.tool.*;
import com.tianmu.agent.video.*;
import org.springframework.stereotype.Component;
import java.util.List;
import java.util.Map;
import java.util.Comparator;
import java.util.stream.Collectors;
import com.tianmu.agent.core.VideoContent;
import java.util.Locale;

@Component
public final class AnalyzeVideoContentTool implements AgentTool {
    private final VideoAnalysisService video;
    private final com.fasterxml.jackson.databind.ObjectMapper json;
    public AnalyzeVideoContentTool(VideoAnalysisService video, com.fasterxml.jackson.databind.ObjectMapper json) { this.video=video; this.json=json; }
    public String name() { return "analyze_video_content"; }
    public boolean batchable() { return true; }
    public boolean parallelSafe(){return true;}
    public ToolResult execute(ToolCall call, ToolContext context) {
        try{return analyze(call,context);}
        catch(com.tianmu.agent.core.AgentException failure){
            if(com.tianmu.agent.application.FeedbackRequestRecovery.missingVideo(failure.code()))
                return new ToolResult(name(),Map.of("status","VIDEO_UNAVAILABLE","reason",failure.code()),null);
            var reason = VisionFallbackReason.fromCode(failure.code());
            if (reason != null && context.permitsFeedbackVisionFallback())
                return new ToolResult(name(), Map.of("status", FeedbackVisionFallback.STATUS, "reason", reason.name()), null);
            throw failure;
        }
    }
    private ToolResult analyze(ToolCall call, ToolContext context) {
        long id=ToolArguments.integer(call,"video_id");
        Long start=call.arguments().containsKey("start_ms")?ToolArguments.integer(call,"start_ms"):null;
        Long end=call.arguments().containsKey("end_ms")?ToolArguments.integer(call,"end_ms"):null;
        var window=context.currentVideoWindow();
        var contract = context.analysisContract();
        boolean forceRefresh = contract != null && contract.forceVideoRefresh();
        boolean screenText = contract != null && contract.screenTextOnly();
        if (start == null && end == null) {
            if (screenText) {
                start = contract.videoStartMs();
                end = contract.videoEndMs();
            } else if (window.isPresent()) {
                start = window.get().initialStartMs();
                end = window.get().endMs();
            }
        }
        final Long selectedStart=start, selectedEnd=end;
        context.checkVideoQuery(id,selectedStart,selectedEnd);
        var emptyReport=context.screenReportBeforeVision(id);
        if (emptyReport.isPresent()) return emptyReport.get();
        String focus=call.arguments().containsKey("focus")?ToolArguments.text(call,"focus"):"";
        if(!screenText && !forceRefresh && video!=null && video.reuseEnabled() && window.isPresent()
                && selectedStart!=null && selectedStart==window.get().initialStartMs() && selectedEnd==window.get().endMs()){
            var parts=context.videoQuery(control->video.analyzeCurrent(id,selectedStart,selectedEnd,window.get().allowedStartMs(),focus,context.scope(),control));
            var materials=new java.util.ArrayList<Map<String,Object>>();var ids=new java.util.ArrayList<String>();
            for(var part:parts){
                context.checkVideoQuery(id,part.startMs(),part.endMs());var e=context.registerVideoEvidence(part);ids.add(e.id());
                materials.add(Map.of("analysis",json.convertValue(part,new com.fasterxml.jackson.core.type.TypeReference<Map<String,Object>>(){}),"evidence_id",e.id(),
                        "playback_range",Map.of("start",playbackTime(part.startMs()),"end",playbackTime(part.endMs()))));
            }
            var data=new java.util.LinkedHashMap<String,Object>();data.put("materials",materials);data.put("question",focus);
            data.put("limitations","Each material retains its complete original source range and precision. Overlapping clips can repeat spoken text; do not treat repetitions as multiple events or invent sentence timestamps.");
            long earliest=parts.stream().mapToLong(p->p.startMs()).min().orElseThrow();
            if(earliest>window.get().allowedStartMs())data.put("available_prior_range",Map.of("start_ms",window.get().allowedStartMs(),"end_ms",earliest));
            return new ToolResult(name(),data,ids.get(0),null,null,null,ids.subList(1,ids.size()));
        }
        var facts = context.videoQuery(control -> {
            if (screenText) return video.readScreenText(id, contract.videoStartMs(), contract.videoEndMs(), context.scope(), control, forceRefresh);
            if (forceRefresh) return video.refresh(id, selectedStart, selectedEnd, focus, context.scope(), control);
            return video.analyze(id, selectedStart, selectedEnd, focus, context.scope(), control);
        });
        Evidence evidence=context.registerVideoEvidence(facts);
        if (screenText) return screenTextAnswer(facts, evidence.id());
        Map<String,Object> content=json.convertValue(facts,new com.fasterxml.jackson.core.type.TypeReference<Map<String,Object>>(){});
        var playback=Map.of("start",playbackTime(facts.startMs()),"end",playbackTime(facts.endMs()));
        var result = new java.util.LinkedHashMap<String,Object>();
        result.put("analysis",content); result.put("playback_range",playback); result.put("evidence_id",evidence.id());
        result.put("question",focus); result.put("limitations","Generic sampled-frame facts are reused across questions. Answer the question using these facts; do not infer unseen details. Playback time is distinct from creation time. If stating the analyzed range, copy playback_range exactly; do not convert millisecond values yourself. Sample timestamps are not exact event times.");
        if (window.isPresent() && window.get().videoId()==id && facts.startMs()>window.get().allowedStartMs())
            result.put("available_prior_range", Map.of("start_ms",window.get().allowedStartMs(),"end_ms",facts.startMs()));
        return new ToolResult(name(),result,evidence.id());
    }
    private ToolResult screenTextAnswer(VideoContent.Facts facts, String evidenceId) {
        String readings = facts.moments().stream().sorted(Comparator.comparingLong(VideoContent.Moment::atMs))
                .flatMap(moment -> moment.observation().lines()).distinct().collect(Collectors.joining("\n"));
        String range = playbackTime(facts.startMs()) + "–" + playbackTime(facts.endMs());
        String answer = readings.isEmpty() ? range + " 的抽样画面里，未能确认清楚可读的文字。"
                : range + " 的抽样画面中能辨认到这些文字。\n\n" + readings
                    + "\n\n只转述清楚可辨的主要文字。";
        return new ToolResult(name(), Map.of("playback_range", range, "evidence_id", evidenceId),
                evidenceId, new Answer(answer, List.of(evidenceId)));
    }

    static String playbackTime(long milliseconds) {
        if(milliseconds<0)throw new IllegalArgumentException("Invalid playback time");
        long seconds=milliseconds/1000, hours=seconds/3600, minutes=seconds/60%60, remaining=seconds%60;
        String time=hours>0?String.format(Locale.ROOT,"%d:%02d:%02d",hours,minutes,remaining)
                :String.format(Locale.ROOT,"%02d:%02d",minutes,remaining);
        return milliseconds%1000==0?time:time+String.format(Locale.ROOT,".%03d",milliseconds%1000);
    }
}
