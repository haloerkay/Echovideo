package com.tianmu.agent.model;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.*;
import com.tianmu.agent.application.*;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.MemoryTypes.*;
import com.tianmu.agent.runtime.store.ConversationStore;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ScopedContextTest {
    final ObjectMapper json=new ObjectMapper().findAndRegisterModules();
    final UUID id=UUID.randomUUID();
    final Focus focus=new Focus("分析视频1001",id,"1001");
    Message msg(long seq,String text) {
        return new Message(UUID.randomUUID(),seq<=2?id:UUID.randomUUID(),seq,"user",text,Instant.EPOCH);
    }

    @ParameterizedTest
    @ValueSource(strings={"换个话题，什么是长镜头","换一个话题","先不说这个","另一个问题","不聊这个"})
    void resetIsPreservedAfterRecentWindowTurnsOver(String query) {
        var source=List.of(msg(1,"old"),msg(2,"old2"),msg(3,query),msg(4,"new"),msg(5,"new2"),msg(6,"new3"));
        var view=new MemoryBuilder().scoped(7,source,focus,null);
        assertEquals(3,view.historyFloor());
        assertNull(view.focus());
        assertTrue(view.recent().stream().noneMatch(m->m.text().startsWith("old")));
        assertEquals(2,view.recent().size());
        var scope=PreparationContextResolver.scope(query,4,view,null,false);
        assertEquals(7,scope.historyFloor());
        assertTrue(scope.filter(view,false).recent().isEmpty());
    }
    @Test void switchedResourceAndResetExcludeRecalledMaterials() {
        var prior=new View(9,"summary",List.of(msg(1,"private")),false,null,focus,
                List.of(new Persistent(id,1,"USER","","PROFILE","hidden",List.of(),Instant.MAX)),
                List.of(new Compaction(id,1,1,2,2,Map.of("text","old"))));
        for(String query:List.of("分析视频1002","换个话题，解释构图")) {
            var scope=PreparationContextResolver.scope(query,2,prior,null,false);
            var filtered=scope.filter(prior,false);
            assertTrue(filtered.recent().isEmpty());
            assertTrue(filtered.olderSummary().isEmpty());
            assertTrue(filtered.persistent().isEmpty());
            assertTrue(filtered.compaction().isEmpty());
            assertEquals(filtered,scope.filter(filtered,false));
        }
    }
    @Test void explicitHistorySelectionDoesNotRelaxSessionCursor() {
        var store=mock(ConversationStore.class);
        var owner=new AgentTypes.AccessScope("demo","user",Set.of(1001L));
        when(store.messages(id,owner,7)).thenReturn(List.of(msg(1,"secret"),msg(3,"other"),msg(5,"allowed")));
        var service=new HistoryQueryService(store,id,owner,4,List::copyOf,5);
        var page=service.read(100,1,"secret");
        assertFalse(page.toString().contains("secret"));
        assertTrue(service.read(100,1,"").toString().contains("allowed"));
        verify(store,times(2)).messages(id,owner,7);
    }

    ArrayNode result(String name,boolean reverse) {
        var records=json.createArrayNode();
        var first=records.addObject().put("tool",name).put("evidenceId","e1");
        var data=first.putObject("data");
        if(!reverse)data.put("video_id",42);
        for(int i=0;i<30;i++)data.put("other"+i,i);
        data.put("body","x".repeat(6400));
        data.put("metric","bullet_count").put("date","2026-11-01").put("value",37);
        if(reverse)data.put("video_id",42);
        for(int i=0;i<4;i++)records.addObject().put("tool","noop");
        return records;
    }

    @Test void scopedFactsIgnoreJsonFieldOrderAndRetainEvidenceIdentity() {
        var projector=new ToolResultProjector(json);
        var first=result("query_video_metrics",true);
        var second=result("query_video_metrics",false);
        var legacy=first.deepCopy();
        assertEquals(1,projector.compact(legacy,true));
        assertFalse(legacy.get(0).path("data").path("facts").has("value"));
        assertEquals(1,projector.compact(first,true,true,false));
        assertEquals(1,projector.compact(second,true,true,false));
        assertEquals(first,second);
        var summary=first.get(0).path("data");
        assertEquals(37,summary.path("facts").path("value").asInt());
        assertEquals("e1",summary.path("readback").path("arguments").path("result_id").asText());
        assertFalse(summary.path("complete").asBoolean());
        assertEquals(0,projector.compact(first,true,true,true));
    }
    @ParameterizedTest
    @ValueSource(strings={"pending","terminalAnswer","terminalClarification","input_validation","error_code",
            "batch_validation","no_readback","read_result","unregistered","no_evidence","incomplete","no_value"})
    void neverDiscardProtectedOrUnrecoverableResults(String kind) {
        var rows=result("query_video_metrics",false);
        var row=(ObjectNode)rows.get(0);
        var data=(ObjectNode)row.path("data");
        switch(kind) {
            case "pending","terminalAnswer","terminalClarification" -> row.put(kind,"protected");
            case "read_result","unregistered" -> row.put("tool",kind);
            case "no_evidence" -> row.remove("evidenceId");
            case "incomplete" -> data.put("complete",false);
            case "no_value" -> data.remove("value");
            case "no_readback" -> {}
            default -> data.put(kind,"problem");
        }
        var original=rows.deepCopy();
        assertEquals(0,new ToolResultProjector(json).compact(rows,!kind.equals("no_readback"),true,true));
        assertEquals(original,rows);
    }
    @Test void onlyPressureCanCompactRecentRecoverableRead() {
        var rows=result("query_video_metrics",false);
        rows.remove(4);
        var projector=new ToolResultProjector(json);
        assertEquals(0,projector.compact(rows,true,true,false));
        assertEquals(1,projector.compact(rows,true,true,true));
    }
}
