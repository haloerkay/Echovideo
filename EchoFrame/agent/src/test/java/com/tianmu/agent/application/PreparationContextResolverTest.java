package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.query.*;
import com.tianmu.agent.runtime.control.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class PreparationContextResolverTest {
    final AccessScope owner=new AccessScope("test","alice",Set.of(1001L));
    final PreparationContextResolver.Stages stages=new PreparationContextResolver.Stages(){public <T>T call(String name,Supplier<T> action){return action.get();}};
    @Test void searchTimeoutStartsAfterPageMetadataAndCandidatesDoNotGrantScope() {
        var clock=new AtomicReference<>(Instant.now());var start=clock.get();
        VideoPagePort pages=(id,scope)->{clock.set(start.plusSeconds(6));return new VideoPagePort.Page("1001","可信标题",10000);};
        VideoSearchPort search=(input,scope,control)->{
            assertEquals(start.plusSeconds(14),control.deadline());
            return new VideoSearchPort.Page(List.of(new VideoSearchPort.Candidate("1002","外部候选",10000,start)),1,false);
        };
        var resolver=new PreparationContextResolver(pages,search);
        var request=new PreparationContextResolver.Request(UUID.randomUUID(),"分析我上周那个小鸭视频的评论","分析我上周那个小鸭视频的评论",LocalDate.now(),owner,MemoryTypes.View.empty(),new RequestContext("1001","不可信标题",99999L));
        var result=resolver.resolve(request,()->new CallControl(clock.get().plusSeconds(8),new CancellationToken()),stages);
        assertNotNull(result.lookup());assertNull(result.memory().environment());assertEquals(Set.of(1001L),owner.videoIds());
    }
    @Test void pageMetadataIsTrustedButOutOfDurationPlaybackIsDiscarded() {
        var resolver=new PreparationContextResolver((id,scope)->new VideoPagePort.Page("1001","可信标题",10000),null);
        var request=new PreparationContextResolver.Request(UUID.randomUUID(),"分析这个视频的评论","分析这个视频的评论",LocalDate.now(),owner,MemoryTypes.View.empty(),new RequestContext("1001","客户端标题",10000L));
        var result=resolver.resolve(request,()->new CallControl(Instant.now().plusSeconds(8),new CancellationToken()),stages);
        assertEquals("可信标题",result.memory().environment().videoTitle());assertNull(result.memory().environment().playbackMs());assertNull(result.lookup());
    }
    @Test void emptyPartialSearchAndEmptyListingKeepTheirLookupFlow() {
        var analysis = "分析《诶大狗》的评论并生成报告";
        var listing = "列出我的《诶大狗》视频";
        var control = new CallControl(Instant.now().plusSeconds(10), new CancellationToken());
        var incomplete = new PreparationContextResolver(null, (request, scope, call) ->
                new VideoSearchPort.Page(List.of(), 0, true));
        var complete = new PreparationContextResolver(null, (request, scope, call) ->
                new VideoSearchPort.Page(List.of(), 0, false));
        for (var example : Map.of(analysis, incomplete, listing, complete).entrySet()) {
            var input = new PreparationContextResolver.Request(UUID.randomUUID(), example.getKey(), example.getKey(),
                    LocalDate.now(), owner, MemoryTypes.View.empty(), null);
            var result = example.getValue().resolve(input, () -> control, stages);
            assertEquals("resource.lookup", result.lookup().type());
            assertNull(result.clarification());
        }
    }
    @Test void sourceVersionSurvivesTrustedMetadataResolution() {
        var resolver=new PreparationContextResolver((id,scope)->new VideoPagePort.Page("1001","可信标题",10000),null);
        var page=new RequestContext("1001","客户端标题",5000L,"a".repeat(64));
        var request=new PreparationContextResolver.Request(UUID.randomUUID(),"解释当前片段","解释当前片段",LocalDate.now(),owner,MemoryTypes.View.empty(),page);
        var result=resolver.resolve(request,()->new CallControl(Instant.now().plusSeconds(8),new CancellationToken()),stages);
        assertEquals(page.sourceVersion(),result.memory().environment().sourceVersion());
        assertEquals(5000L,result.memory().environment().playbackMs());
    }
    @Test void explicitVideoIdLoadsMetadataWithoutPublicationWordsAndSkipsUnauthorizedIds() {
        var loadedIds = new ArrayList<Long>();
        VideoPagePort pages = (id, scope) -> {
            loadedIds.add(id);
            return new VideoPagePort.Page(Long.toString(id), id == 1001L ? "葱烧豆腐" : "其它", 120_000L,
                    "", "", Instant.parse("2026-10-30T10:00:00Z"));
        };
        var multiOwner = new AccessScope("test", "alice", Set.of(1001L, 1002L));
        var resolver = new PreparationContextResolver(pages, null);
        var controls = (Supplier<CallControl>) () -> new CallControl(Instant.now().plusSeconds(8), new CancellationToken());

        var noPage = resolver.plannerContext(new PreparationContextResolver.Request(UUID.randomUUID(),
                "那就先出葱烧豆腐（视频1001）近7天的观众反馈报告",
                "视频1001 评论弹幕\n用户补充：那就先出葱烧豆腐近7天的观众反馈报告",
                LocalDate.of(2026, 11, 10), multiOwner, MemoryTypes.View.empty(), null), 1001L, controls, stages);
        assertNotNull(noPage.pageMetadata());
        assertEquals("1001", noPage.pageMetadata().videoId());
        assertEquals("葱烧豆腐", noPage.pageMetadata().title());

        var switched = resolver.plannerContext(new PreparationContextResolver.Request(UUID.randomUUID(),
                "那就先出视频1001的报告", "视频1001\n用户补充：那就先出视频1001的报告",
                LocalDate.of(2026, 11, 10), multiOwner, MemoryTypes.View.empty(), new RequestContext("1002", "旧页面", 0L)),
                1001L, controls, stages);
        assertNotNull(switched.pageMetadata());
        assertEquals("1001", switched.pageMetadata().videoId());
        assertEquals("葱烧豆腐", switched.pageMetadata().title());

        loadedIds.clear();
        var unauthorized = resolver.plannerContext(new PreparationContextResolver.Request(UUID.randomUUID(),
                "视频9999近7天评论报告", "视频9999近7天评论报告",
                LocalDate.of(2026, 11, 10), multiOwner, MemoryTypes.View.empty(), null), 9999L, controls, stages);
        assertNull(unauthorized.pageMetadata());
        assertTrue(loadedIds.isEmpty(), loadedIds::toString);
    }
}
