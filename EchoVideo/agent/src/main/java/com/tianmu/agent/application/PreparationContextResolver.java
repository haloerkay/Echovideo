package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.preparation.VideoDiscovery;
import com.tianmu.agent.preparation.TaskTimeText;
import com.tianmu.agent.query.*;
import com.tianmu.agent.runtime.control.CallControl;
import java.time.LocalDate;
import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.function.Supplier;
import org.springframework.stereotype.Component;

/** Resolves immutable page/focus input. Only the application coordinator applies the returned projection. */
@Component
public final class PreparationContextResolver {
    public record Request(UUID runId,String originalQuery,String query,LocalDate businessDate,AccessScope owner,
                          MemoryTypes.View memory,RequestContext page,boolean semanticDiscovery) {
        public Request(UUID runId,String originalQuery,String query,LocalDate businessDate,AccessScope owner,
                MemoryTypes.View memory,RequestContext page){
            this(runId,originalQuery,query,businessDate,owner,memory,page,false);
        }
    }
    public record Resolved(MemoryTypes.View memory,String analysisQuery,Specification lookup,Long videoDurationMs,
                           String clarification,String priorVideoTitle) {
        public Resolved(MemoryTypes.View memory,String analysisQuery,Specification lookup,Long videoDurationMs,String clarification) {
            this(memory,analysisQuery,lookup,videoDurationMs,clarification,null);
        }
    }
    public interface Stages { <T>T call(String name,Supplier<T> action); }
    private final VideoPagePort pages;
    private final VideoSearchPort searches;
    public PreparationContextResolver(VideoPagePort pages,VideoSearchPort searches){this.pages=pages;this.searches=searches;}
    public VideoSearchPort searchPort(){return searches;}
    @org.springframework.beans.factory.annotation.Autowired
    public PreparationContextResolver(org.springframework.beans.factory.ObjectProvider<VideoPagePort> pages,org.springframework.beans.factory.ObjectProvider<VideoSearchPort> searches) {
        this(pages.getIfAvailable(),searches.getIfAvailable());
    }
    public record PlannerContext(MemoryTypes.View memory, VideoPagePort.Page pageMetadata, boolean matchingPage,
                                 VideoSearchPort.Page candidates, boolean filteredCandidates) {}

    public PlannerContext plannerContext(Request input, Long explicitId, Supplier<CallControl> controls, Stages stages) {
        var page = input.page();
        VideoPagePort.Page metadata = null;
        if (page != null) {
            long id = Long.parseLong(page.videoId());
            if (!input.owner().readableVideoIds().contains(id))
                throw new AgentException("FORBIDDEN", "Current page outside scope");
            if (pages != null) {
                metadata = requirePage(id, input.owner(), controls.get());
                String title = metadata.title() == null ? "" : metadata.title();
                int end = Math.min(160, title.length());
                if (end > 0 && Character.isHighSurrogate(title.charAt(end - 1))) end--;
                Long position = page.playbackMs();
                page = new RequestContext(page.videoId(), title.substring(0, end),
                        position != null && position < metadata.durationMs() ? position : null, page.sourceVersion());
            } else page = new RequestContext(page.videoId(), "", page.playbackMs(), page.sourceVersion());
        }
        if (explicitId != null && pages != null && input.owner().readableVideoIds().contains(explicitId)
                && (page == null || !Long.toString(explicitId).equals(page.videoId()))) {
            try {
                metadata = requirePage(explicitId, input.owner(), controls.get());
            } catch (AgentException unavailable) {
                if (!Set.of("BUSINESS_UNAVAILABLE", "BUSINESS_TIMEOUT").contains(unavailable.code())) throw unavailable;
                controls.get().checkpoint();
            }
        }
        var memory = ConversationFocus.isolateVideoSwitch(input.memory(), page,
                explicitId == null ? null : explicitId.toString());
        var prior = memory.focus();
        if (prior != null && prior.referenceVideoId() != null
                && input.owner().readableVideoIds().stream().noneMatch(id -> id.toString().equals(prior.referenceVideoId())))
            memory = new MemoryTypes.View(memory.version(), "", List.of(), true, page, null, memory.persistent());
        var discovery = VideoDiscovery.plannerSearch(input.query(), input.businessDate());
        boolean matchingPage = page != null && (discovery.isEmpty() || discovery.get().startDate() == null
                && pageMatches(page, discovery.get().query()));
        var empty = new VideoSearchPort.Page(List.of(), 0, false);
        if (explicitId != null || matchingPage || searches == null || input.owner().videoIds().isEmpty())
            return new PlannerContext(memory, metadata, matchingPage, empty, false);
        if (discovery.isPresent()) {
            var filter = discovery.get();
            String priorTitle = resolvePriorVideoTitle(input, null, discovery, controls);
            var result = stages.call("agent.prepare.video_discovery", () ->
                    VideoDiscovery.searchWithSeriesContext(filter, priorTitle, search -> ownedSearch(input, search, controls.get())));
            if (!result.items().isEmpty() || result.hasMore())
                return new PlannerContext(memory, metadata, false, result, true);
        }
        try {
            var control = controls.get();
            // Optional suggestions may consume at most half the remaining preparation window.
            var now = Instant.now();
            var remaining = Duration.between(now, control.deadline());
            var recent = stages.call("agent.prepare.recent_videos", () -> ownedSearch(input,
                    new VideoSearchPort.Search("", null, null, 0, 20),
                    control.withDeadline(now.plus(remaining.dividedBy(2)))));
            return new PlannerContext(memory, metadata, false, recent, false);
        } catch (AgentException unavailable) {
            if (!Set.of("BUSINESS_UNAVAILABLE", "BUSINESS_TIMEOUT").contains(unavailable.code())) throw unavailable;
            controls.get().checkpoint();
            // Suggestions are optional. The planner can still handle chat or ask for a video ID.
            return new PlannerContext(memory, metadata, false, empty, false);
        }
    }

    private VideoSearchPort.Page ownedSearch(Request input, VideoSearchPort.Search search, CallControl control) {
        control.checkpoint();
        var result = searches.search(search, input.owner(), control);
        control.checkpoint();
        var owned = result.items().stream().filter(candidate ->
                input.owner().videoIds().contains(Long.parseLong(candidate.videoId()))).toList();
        return new VideoSearchPort.Page(owned, result.nextOffset(), result.hasMore());
    }

    public VideoPagePort.Page plannerPage(long id, AccessScope owner, CallControl control) {
        return pages == null ? null : requirePage(id, owner, control);
    }

    private VideoPagePort.Page requirePage(long id, AccessScope owner, CallControl control) {
        control.checkpoint();
        if (!owner.readableVideoIds().contains(id))
            throw new AgentException("FORBIDDEN", "Video outside scope");
        var metadata = pages.page(id, owner);
        control.checkpoint();
        if (metadata == null || !Long.toString(id).equals(metadata.videoId()) || metadata.durationMs() < 0)
            throw new AgentException("BUSINESS_UNAVAILABLE", "Invalid page metadata");
        return metadata;
    }

    private static boolean pageMatches(RequestContext page,String title){
        String current=page.videoTitle().strip().toLowerCase(Locale.ROOT);
        String requested=title.strip().toLowerCase(Locale.ROOT);
        return current.equals(requested)
                || requested.length()>=4 && current.contains(requested)
                || VideoDiscovery.confirmedPageTitle(title, page.videoTitle());
    }
    public static TurnScope scope(String text,long turn,MemoryTypes.View memory,RequestContext page,boolean lookup) {
        var prior=memory.focus();
        var ids=DanmakuTarget.matcher(text).results().map(m->m.group(1)).distinct().toList();
        boolean reset=ConversationTopics.switchesTopic(text);
        boolean continuation=ConversationFocus.continuation(text);
        boolean history=text.matches("(?s).*(?:历史对话|聊天记录|找回|历史报告|上次的报告|之前的报告).*");
        String target=ids.size()==1?ids.get(0):page==null?null:page.videoId();
        boolean changed=target!=null && prior!=null && prior.referenceVideoId()!=null && !target.equals(prior.referenceVideoId());
        var resource=lookup?TurnScope.Resource.LOOKUP:changed?TurnScope.Resource.CONFLICT:
                !ids.isEmpty()?TurnScope.Resource.EXPLICIT:page!=null?TurnScope.Resource.PAGE:
                continuation && prior!=null?TurnScope.Resource.INHERITED:TurnScope.Resource.NONE;
        var topic=reset?TurnScope.Topic.RESET:!continuation?TurnScope.Topic.NEW:
                prior==null || changed?TurnScope.Topic.UNCERTAIN:TurnScope.Topic.CONTINUE;
        long floor=reset || changed?TurnScope.sequence(turn):memory.historyFloor();
        return new TurnScope(topic,resource,floor,memory.version(),prior==null || reset || changed?null:prior.sourceRunId(),history);
    }

    public Resolved resolve(Request input,Supplier<CallControl> controls,Stages stages) {
        controls.get().checkpoint();var page=input.page();Long videoDurationMs=null;
        if(page!=null) {
            if(!input.owner().readableVideoIds().contains(Long.parseLong(page.videoId())))throw new AgentException("FORBIDDEN","Current page outside scope");
            if(pages!=null) {
                var metadata=pages.page(Long.parseLong(page.videoId()),input.owner());controls.get().checkpoint();
                if(metadata==null || !page.videoId().equals(metadata.videoId()))throw new AgentException("BUSINESS_UNAVAILABLE","Invalid page metadata");
                videoDurationMs=metadata.durationMs();
                page=new RequestContext(page.videoId(),metadata.title(),page.playbackMs()!=null && page.playbackMs()<metadata.durationMs()?page.playbackMs():null,page.sourceVersion());
            } else page=new RequestContext(page.videoId(),"",page.playbackMs(),page.sourceVersion());
        }
        if(ClarificationInputs.isReport(input.query()) && !com.tianmu.agent.preparation.AudienceReportTask.isImpureOrNonReport(input.query())){
            try{TaskTimeText.normalize(input.query(),input.businessDate());}
            catch(IllegalArgumentException invalid){
                if(TaskTimeText.VAGUE_REPORT_TIME_GUIDANCE.equals(invalid.getMessage()))
                    return new Resolved(input.memory(),input.query(),null,null,invalid.getMessage());
            } catch(java.time.DateTimeException invalid) {
                // The report readiness check supplies the normal invalid-date clarification.
            }
        }
        var discovery=VideoDiscovery.request(input.query(),input.businessDate());
        boolean historical = VideoDiscovery.historicalReport(input.query());
        boolean report=ClarificationInputs.isReport(input.query()) && !historical;
        boolean titleNotFound = false;
        boolean semanticLookup=false;
        String candidateQuestion=null;
        String priorVideoTitle=resolvePriorVideoTitle(input,page,discovery,controls);
        if(discovery.isPresent() && (page==null || discovery.get().startDate()!=null
                || !pageMatches(page,discovery.get().query())
                || ClarificationInputs.isReport(input.query()) && !page.videoTitle().equalsIgnoreCase(discovery.get().query()))) {
            page=null;
            if(searches!=null) {
                var control=controls.get();
                var candidates=stages.call("agent.prepare.video_discovery",()->VideoDiscovery.searchWithSeriesContext(discovery.get(),priorVideoTitle,s->searches.search(s,input.owner(),control)));control.checkpoint();
                titleNotFound = !discovery.get().query().isBlank() && candidates.items().isEmpty() && !candidates.hasMore();
                boolean feedbackAnalysis=ClarificationInputs.isFeedbackAnalysis(input.query())
                        && !com.tianmu.agent.preparation.AudienceReportTask.isImpureOrNonReport(input.query());
                if(titleNotFound && (report || feedbackAnalysis)){
                    if(input.semanticDiscovery())semanticLookup=true;
                    else{
                        var recent=new VideoSearchPort.Search("",discovery.get().startDate(),discovery.get().endDate(),0,5);
                        var options=stages.call("agent.prepare.recent_videos",()->searches.search(recent,input.owner(),control));
                        control.checkpoint();
                        if(!options.items().isEmpty())candidateQuestion=ResourceSelection.recentQuestion(options.items(),options.hasMore());
                    }
                }
                if(report && !candidates.items().isEmpty()
                        && (candidates.hasMore() || candidates.items().size()>1))
                    candidateQuestion=ResourceSelection.candidateQuestion(candidates.items(),candidates.hasMore());
                if(!candidates.hasMore() && candidates.items().size()==1) {
                    var match=candidates.items().get(0);int end=Math.min(160,match.title().length());
                    if(end>0 && Character.isHighSurrogate(match.title().charAt(end-1)))end--;
                    if(input.owner().readableVideoIds().contains(Long.parseLong(match.videoId())))page=new RequestContext(match.videoId(),match.title().substring(0,end),null);
                }
            }
        }
        var memory=input.memory();var prior=memory.focus();
        if(prior==null)prior=ConversationFocus.recover(memory.recent(),page);
        var focus=ConversationFocus.update(input.runId(),input.originalQuery(),page,prior);
        var projected = ConversationFocus.isolateVideoSwitch(memory, page, focus.referenceVideoId()).withContext(page, focus);
        String query=discovery.isPresent() && page!=null?VideoDiscovery.analysisText(input.query()):input.query();
        boolean lookup=discovery.isPresent() && page==null || historical && !DanmakuTarget.matcher(input.query()).find();
        var specification=lookup?new Specification("resource.lookup",Map.of("selection_required",discovery.isPresent() && page==null && VideoDiscovery.requiresSelection(input.query()),
                "report_reference_required",historical,"semantic_video_lookup",semanticLookup,
                "historical_quotes_requested",historical && ResourceSelection.requestsQuotes(input.originalQuery())),Map.of()):null;
        String clarification=historical || semanticLookup?null:candidateQuestion!=null?candidateQuestion
                :titleNotFound?ResourceSelection.question(specification,List.of()).orElse(null):null;
        return new Resolved(projected,query,specification,videoDurationMs,clarification,priorVideoTitle);
    }
    private String resolvePriorVideoTitle(Request input,RequestContext page,Optional<VideoSearchPort.Search> discovery,Supplier<CallControl> controls) {
        if(page!=null && page.videoTitle()!=null && !page.videoTitle().isBlank())return page.videoTitle();
        if(!VideoDiscovery.mentionsPureEpisode(input.query())
                && !(discovery.isPresent() && VideoDiscovery.isPureEpisodeQuery(discovery.get().query())))return null;
        var prior=input.memory().focus()!=null?input.memory().focus():ConversationFocus.recover(input.memory().recent(),null);
        if(prior==null)return null;
        if(prior.referenceVideoId()!=null && pages!=null) {
            try {
                long priorId=Long.parseLong(prior.referenceVideoId());
                if(input.owner().readableVideoIds().contains(priorId)) {
                    var metadata=pages.page(priorId,input.owner());
                    controls.get().checkpoint();
                    if(metadata!=null && metadata.title()!=null && !metadata.title().isBlank())return metadata.title();
                }
            } catch(NumberFormatException ignored) {
                // Fall back to the remembered user phrasing if no numeric ID is stored.
            }
        }
        return prior.request();
    }
}
