package com.tianmu.agent.application;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
class ResourceSelectionTest {
    @Test void recognizesAnOriginalQuoteRequestAndRespectsAnExplicitRefusal(){
        assertTrue(ResourceSelection.requestsQuotes("把刚才那份报告里的电池原话都翻出来"));
        assertTrue(ResourceSelection.requestsQuotes("不要概括，贴一下原文"));
        assertFalse(ResourceSelection.requestsQuotes("刚才那份报告只告诉我截止日期，不要引用原话"));
        assertFalse(ResourceSelection.requestsQuotes("刚才那份报告里的原话不用发了"));
    }
    @Test void zeroMatchesAndPreSelectionAnswersStayClarificationsWhileHistoryAndListsAreUnaffected(){
        var required=new TaskTypes.Specification("resource.lookup",Map.of("selection_required",true),Map.of());
        assertTrue(ResourceSelection.question(required,List.of()).orElseThrow().contains("尚未找到"));
        assertTrue(ResourceSelection.question(new TaskTypes.Specification("resource.lookup",Map.of(),Map.of()),List.of()).isEmpty());
        var first=new ToolResult("search_my_videos",Map.of("items",List.of(Map.of("title","旧搜索","videoId","1002"))),null);
        var last=new ToolResult("search_my_videos",Map.of("items",List.of(Map.of("title","新搜索","videoId","1001"))),null);
        var question=ResourceSelection.question(required,List.of(first,last)).orElseThrow();
        assertTrue(question.contains("新搜索"));assertTrue(question.contains("视频1001"));assertFalse(question.contains("旧搜索"));
    }
    @Test void reportLookupCannotTreatOldMessagesOrVideoCandidatesAsItsCurrentReportEvidence(){
        var task=new TaskTypes.Specification("resource.lookup",Map.of("report_reference_required",true),Map.of());
        assertTrue(ResourceSelection.requiresEvidence(task,List.of()));
        assertTrue(ResourceSelection.requiresEvidence(task,List.of(new ToolResult("read_history",Map.of(),null))));
        assertTrue(ResourceSelection.requiresEvidence(task,List.of(new ToolResult("search_my_videos",Map.of(),"ev_candidates"))));
        assertFalse(ResourceSelection.requiresEvidence(task,List.of(new ToolResult("read_report",Map.of(),"ev_report"))));
        assertFalse(ResourceSelection.requiresEvidence(new TaskTypes.Specification("conversation",Map.of(),Map.of()),List.of()));
    }
    ModelContext context(List<String> tools,List<ToolResult> results){
        String text="根据上次报告给三个选题";var scope=new AccessScope("demo","alice",Set.of(1001L));
        var spec=new TaskTypes.Specification("resource.lookup",Map.of("report_reference_required",true),Map.of());
        var prep=new PreparedRequest(text,text,Emotion.UNKNOWN,Set.of());
        var task=new TaskTypes.PreparedTask(UUID.randomUUID(),text,text,LocalDate.now(),"Asia/Shanghai",scope,prep,spec,Map.of(),Set.copyOf(tools),Instant.now().plusSeconds(30),16);
        return new ModelContext(text,LocalDate.now(),scope,Set.of(),results,tools.stream().map(t->new ToolDefinition(t,"",Map.of())).toList(),6,false,"",prep,task);
    }
    @Test void reportDiscoveryProgressesFromActivationToReferenceToReadWithoutHistorySearchLoops(){
        var general=List.of("read_skill","ask_clarification");
        var active=List.of("read_skill","read_history","ask_clarification","read_report");
        var policy = new BusinessTaskExecutionPolicy();
        var activate = policy.modelInstructions(context(general,List.of()));
        assertEquals(ModelInstructions.ToolChoice.REQUIRE_NAMED, activate.toolChoice());
        assertEquals("read_skill", activate.toolName());
        assertTrue(activate.requiredAction().contains("resource-discovery"));
        assertEquals(activate,policy.modelInstructions(context(List.of("read_skill","ask_clarification","read_report"),List.of())));
        assertEquals("read_history",policy.modelInstructions(context(active,List.of())).toolName());
        var found=new ToolResult("read_history",Map.of("more_available",false,"messages",List.of(Map.of("text","/api/agent/runs/11111111-1111-1111-1111-111111111111/reports/rp_22222222-2222-2222-2222-222222222222"))),null);
        var read = policy.modelInstructions(context(active,List.of(found)));
        assertEquals("read_report",read.toolName());
        assertTrue(read.requiredAction().contains("artifact_id"));
        assertEquals(ModelInstructions.automatic(),policy.modelInstructions(context(active,List.of(found,new ToolResult("read_report",Map.of(),"ev_report")))));
        var missing = new ToolResult("read_history",Map.of("more_available",false,"messages",List.of()),null);
        var clarify = policy.modelInstructions(context(active,List.of(missing)));
        assertEquals("ask_clarification", clarify.toolName());
        assertTrue(clarify.requiredAction().contains("请用户提供报告链接"));
        assertEquals(ModelInstructions.automatic(), policy.modelInstructions(context(List.of(),List.of())));
    }
    @Test void semanticSuggestionsUseOnlyVerifiedOwnedMetadataAndStillAskTheUser(){
        var task=new TaskTypes.Specification("resource.lookup",
                Map.of("selection_required",true,"semantic_video_lookup",true),Map.of());
        var rows=List.of(Map.of("title","花园养护","videoId","1001","publishedAt","2026-10-08T00:00:00Z"),
                Map.of("title","秋季理线","videoId","1003","publishedAt","2026-10-09T00:00:00Z"));
        var result=new ToolResult("search_my_videos",Map.of("items",rows,"complete",true),"ev_candidates");
        var question=ResourceSelection.semanticQuestion(task,List.of(result),"可能是视频1001或视频9999。").orElseThrow();
        assertTrue(question.contains("花园养护"));
        assertFalse(question.contains("9999"));
        assertFalse(question.contains("秋季理线"));
        var choice=ResourceSelection.chosenCandidate(question,"第一个").orElseThrow();
        assertEquals(1001,choice.videoId());
        assertEquals(LocalDate.of(2026,10,8),choice.publicationDate());
        assertTrue(ResourceSelection.chosenCandidate(question,"视频9999").isEmpty());
    }
    ModelContext semanticContext(List<String> tools,List<ToolResult> results){
        String text="我那期测苹果折叠屏的视频，最近一周评论区都在吐槽啥？";
        var scope=new AccessScope("demo","101",Set.of(732003L,732005L));
        var spec=new TaskTypes.Specification("resource.lookup",Map.of("selection_required",true,"semantic_video_lookup",true),Map.of());
        var prep=new PreparedRequest(text,text,Emotion.UNKNOWN,Set.of());
        var task=new TaskTypes.PreparedTask(UUID.randomUUID(),text,text,LocalDate.of(2026,11,10),"Asia/Shanghai",scope,prep,spec,Map.of(),Set.copyOf(tools),Instant.now().plusSeconds(30),16);
        return new ModelContext(text,LocalDate.of(2026,11,10),scope,Set.of("resource-discovery"),results,tools.stream().map(t->new ToolDefinition(t,"",Map.of())).toList(),6,false,"",prep,task);
    }
    @Test void semanticEmptyFilteredSearchContinuesRequiringUnfilteredListing(){
        var task=new TaskTypes.Specification("resource.lookup",Map.of("selection_required",true,"semantic_video_lookup",true),Map.of());
        var emptyKeyword=new ToolResult("search_my_videos",Map.of("query","苹果折叠屏","items",List.of(),"unfiltered_listing",false),"ev_1");
        assertTrue(ResourceSelection.requiresEvidence(task,List.of(emptyKeyword)));
        assertTrue(ResourceSelection.hasEmptyFilteredVideoSearch(List.of(emptyKeyword)));
        assertTrue(ResourceSelection.needsSemanticVideoListing(List.of(emptyKeyword)));
        assertEquals("search_my_videos",ResourceSelection.requiredTool(semanticContext(List.of("search_my_videos","ask_clarification"),List.of(emptyKeyword))));

        var emptyDateFilter=new ToolResult("search_my_videos",Map.of("query","","items",List.of(),"unfiltered_listing",false),"ev_date");
        assertTrue(ResourceSelection.requiresEvidence(task,List.of(emptyDateFilter)));
        assertTrue(ResourceSelection.hasEmptyFilteredVideoSearch(List.of(emptyDateFilter)));
    }
    @Test void semanticUnfilteredEmptyListingTerminatesWithoutLoop(){
        var task=new TaskTypes.Specification("resource.lookup",Map.of("selection_required",true,"semantic_video_lookup",true),Map.of());
        var filtered=new ToolResult("search_my_videos",Map.of("query","苹果折叠屏","items",List.of(),"unfiltered_listing",false),"ev_1");
        var unfiltered=new ToolResult("search_my_videos",Map.of("query","","items",List.of(),"unfiltered_listing",true),"ev_2");
        assertFalse(ResourceSelection.requiresEvidence(task,List.of(filtered,unfiltered)));
        assertFalse(ResourceSelection.hasEmptyFilteredVideoSearch(List.of(filtered,unfiltered)));
        assertNull(ResourceSelection.requiredTool(semanticContext(List.of("search_my_videos","ask_clarification"),List.of(filtered,unfiltered))));

        var fallbackUnfiltered=new ToolResult("search_my_videos",Map.of("query","","items",List.of()),"ev_3");
        assertFalse(ResourceSelection.requiresEvidence(task,List.of(fallbackUnfiltered)));
    }
    @Test void semanticNonEmptyVideoSearchSatisfiesEvidenceImmediately(){
        var task=new TaskTypes.Specification("resource.lookup",Map.of("selection_required",true,"semantic_video_lookup",true),Map.of());
        var empty=new ToolResult("search_my_videos",Map.of("query","苹果","items",List.of(),"unfiltered_listing",false),"ev_1");
        var found=new ToolResult("search_my_videos",Map.of("query","","items",List.of(Map.of("videoId","732003","title","折1万次")),"unfiltered_listing",true),"ev_2");
        assertFalse(ResourceSelection.requiresEvidence(task,List.of(empty,found)));
        assertFalse(ResourceSelection.hasEmptyFilteredVideoSearch(List.of(empty,found)));
        assertNull(ResourceSelection.requiredTool(semanticContext(List.of("search_my_videos","ask_clarification"),List.of(empty,found))));
    }
    @Test void semanticEmptyFilteredSearchStopsAfterThreeAttemptsSafetyCap(){
        var task=new TaskTypes.Specification("resource.lookup",Map.of("selection_required",true,"semantic_video_lookup",true),Map.of());
        var e1=new ToolResult("search_my_videos",Map.of("query","苹果","items",List.of(),"unfiltered_listing",false),"ev_1");
        var e2=new ToolResult("search_my_videos",Map.of("query","折叠屏","items",List.of(),"unfiltered_listing",false),"ev_2");
        var e3=new ToolResult("search_my_videos",Map.of("query","双折","items",List.of(),"unfiltered_listing",false),"ev_3");
        assertTrue(ResourceSelection.requiresEvidence(task,List.of(e1,e2)));
        assertEquals("search_my_videos",ResourceSelection.requiredTool(semanticContext(List.of("search_my_videos","ask_clarification"),List.of(e1,e2))));
        assertFalse(ResourceSelection.requiresEvidence(task,List.of(e1,e2,e3)));
        assertNull(ResourceSelection.requiredTool(semanticContext(List.of("search_my_videos","ask_clarification"),List.of(e1,e2,e3))));
    }
    @Test void searchMyVideosToolMarksUnfilteredListingAndGuidesOmitFiltersOnEmptyFilteredSearch(){
        var port=(com.tianmu.agent.query.VideoSearchPort)(input,owner,control)->{
            if("Duo".equals(input.query())){
                return new com.tianmu.agent.query.VideoSearchPort.Page(List.of(
                        new com.tianmu.agent.query.VideoSearchPort.Candidate("732003","折1万次，会坏吗？iPhone Duo深度评测",1492_000L,Instant.parse("2026-10-26T00:00:00Z"))),0,false);
            }
            return new com.tianmu.agent.query.VideoSearchPort.Page(List.of(),0,false);
        };
        var factory=new org.springframework.beans.factory.support.StaticListableBeanFactory(Map.of("port",port));
        var tool=new com.tianmu.agent.tool.builtin.SearchMyVideosTool(factory.getBeanProvider(com.tianmu.agent.query.VideoSearchPort.class));
        var runId=UUID.randomUUID();
        var scope=new AccessScope("demo","101",Set.of(732003L));
        var ctx=new com.tianmu.agent.tool.ToolContext(){
            public UUID runId(){return runId;}
            public AccessScope scope(){return scope;}
            public LocalDate businessDate(){return LocalDate.of(2026,11,10);}
            public void checkpoint(){}
            public Skill activateSkill(String name){throw new UnsupportedOperationException();}
            public List<ToolDefinition> definitionsForSkill(String name){return List.of();}
            public Evidence evidence(String id){throw new UnsupportedOperationException();}
            public Evidence registerLookup(LookupFacts facts){return new Evidence("ev_lookup",runId,scope,null,null,null,null,null,null,facts);}
            public Evidence registerEvidence(MetricData data){throw new UnsupportedOperationException();}
            public void checkQuery(MetricQuery query){}
            public <T> T query(java.util.function.Function<com.tianmu.agent.runtime.control.CallControl,T> op){
                return op.apply(new com.tianmu.agent.runtime.control.CallControl(Instant.now().plusSeconds(10),new com.tianmu.agent.runtime.control.CancellationToken()));
            }
        };

        var filteredEmpty=tool.execute(new ToolCall("search_my_videos",Map.of("query","苹果折叠屏")),ctx);
        assertEquals(Boolean.FALSE,filteredEmpty.data().get("unfiltered_listing"));
        assertTrue(String.valueOf(filteredEmpty.data().get("note")).contains("omitting query, start_date, and end_date"));
        assertTrue(String.valueOf(filteredEmpty.data().get("note")).contains("{\"limit\": 20}"));

        var dateEmpty=tool.execute(new ToolCall("search_my_videos",Map.of("start_date","2026-11-03","end_date","2026-11-10")),ctx);
        assertEquals(Boolean.FALSE,dateEmpty.data().get("unfiltered_listing"));
        assertTrue(String.valueOf(dateEmpty.data().get("note")).contains("omitting query, start_date, and end_date"));

        var unfilteredEmpty=tool.execute(new ToolCall("search_my_videos",Map.of("limit",10)),ctx);
        assertEquals(Boolean.TRUE,unfilteredEmpty.data().get("unfiltered_listing"));
        assertTrue(String.valueOf(unfilteredEmpty.data().get("note")).startsWith("Author-owned metadata only."));

        var matched=tool.execute(new ToolCall("search_my_videos",Map.of("query","Duo")),ctx);
        assertEquals(Boolean.FALSE,matched.data().get("unfiltered_listing"));
        assertTrue(String.valueOf(matched.data().get("note")).startsWith("Author-owned metadata only."));
    }
}
