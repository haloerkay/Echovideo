package com.tianmu.agent.model;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import com.tianmu.agent.model.deepseek.*;
import com.tianmu.agent.prompt.PromptCatalog;
import com.tianmu.agent.runtime.control.*;
import org.junit.jupiter.api.Test;
import java.net.URI;
import java.time.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class DeepSeekFeedbackAssignmentsTest {
    final ObjectMapper json=new ObjectMapper().findAndRegisterModules();
    final DeepSeekClient client=mock(DeepSeekClient.class);
    Input input(){return new Input(WorkKind.CLASSIFY,List.of(new Group("G1",Source.COMMENT,"first","",false,null,1,List.of("C:1")),
            new Group("G2",Source.COMMENT,"second","",false,null,1,List.of("C:2"))),List.of(),null);}
    List<Proposal> analyze(String assignments,Input input)throws Exception {
        var response=json.readTree("{\"topics\":[{\"key\":\"T1\",\"title\":\"topic\",\"observation\":\"observed\",\"recommendation\":\"\"}],\"assignments\":"+assignments+"}");
        return respond(response,input);
    }
    private com.fasterxml.jackson.databind.JsonNode grouped(String... ids) {
        return json.valueToTree(Map.of("topics",List.of(Map.of("key","T1","title","topic",
                "observation","observed","recommendation","","members",List.of(ids)))));
    }
    @Test void correctionUsesLocalIdsAndRestoresOnlyVerifiedMembers() throws Exception {
        var groups = List.of("G81","G82").stream().map(id ->
                new Group(id,Source.COMMENT,"text","",false,null,1,List.of("C:"+id))).toList();
        var retry = new Input(WorkKind.CLASSIFY,groups,List.of(),null,new Correction(List.of(),List.of(),
                List.of(),List.of("T1"),FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC));
        assertEquals(List.of("G81","G82"),respond(grouped("G1","G2"),retry).get(0).members());
        var capture = org.mockito.ArgumentCaptor.forClass(Map.class);
        verify(client).messages(anyString(),capture.capture());
        var sent = json.valueToTree(capture.getValue()).path("groups");
        assertEquals("G1",sent.get(0).path("id").asText());
        assertEquals("G2",sent.get(1).path("id").asText());
        var span = mock(io.opentelemetry.api.trace.Span.class);
        doCallRealMethod().when(span).storeInContext(any());
        try (var scope = io.opentelemetry.context.Context.current().with(span).makeCurrent()) {
            assertThrows(AgentException.class, () -> respond(grouped("G1"),retry));
        }
        verify(span).setAttribute("model.validation_error", "REGROUP_MISSING");
        verify(span).setAttribute("analysis.regroup_expected", 2L);
        verify(span).setAttribute("analysis.regroup_matched", 1L);
        var cases = Map.of("REGROUP_DUPLICATE",grouped("G1","G1"), "REGROUP_UNKNOWN",grouped("private-value"),
                "REGROUP_MISSING",grouped("G2"), "REGROUP_EMPTY",grouped(), "REGROUP_ROOT_FIELDS",json.createObjectNode());
        for (var entry : cases.entrySet()) {
            var error = assertThrows(AgentException.class,()->respond(entry.getValue(),retry));
            assertEquals("INVALID_ANALYSIS",error.code());
            assertEquals("Provider analysis validation failed: " + entry.getKey(),error.getMessage());
        }
    }
    @Test void correctionAcceptsOnlyTheFixedFormatMarkerAndStillChecksEveryId() throws Exception {
        var base = input();
        var retry = new Input(base.kind(),base.groups(),List.of(),null,new Correction(List.of(),List.of(),
                List.of(),List.of("T1"),FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC));
        var clean = grouped("G1","G2");
        var marked = ((com.fasterxml.jackson.databind.node.ObjectNode)clean.deepCopy()).put("type","json_object");
        assertEquals(respond(clean,retry),respond(marked,retry));
        assertIssue("REGROUP_ROOT_FIELDS", marked.deepCopy().put("extra",true), retry);
        assertIssue("REGROUP_ROOT_FIELDS", marked.deepCopy().put("type","other"), retry);
        assertIssue("REGROUP_MISSING", ((com.fasterxml.jackson.databind.node.ObjectNode)grouped("G1")).put("type","json_object"), retry);
        assertIssue("REGROUP_TOPICS",json.createObjectNode().put("topics","bad"),retry);
        var topic = (com.fasterxml.jackson.databind.node.ObjectNode)marked.path("topics").get(0);
        topic.put("members","G1");
        assertIssue("REGROUP_MEMBERS",marked,retry);
        topic.remove("key");
        assertIssue("REGROUP_TOPIC_FIELDS",marked,retry);
    }
    private void assertIssue(String reason,com.fasterxml.jackson.databind.JsonNode body,Input retry) {
        var error = assertThrows(AgentException.class,()->respond(body,retry));
        assertEquals("Provider analysis validation failed: " + reason,error.getMessage());
    }
    @Test void groupedCorrectionRejectsAmbiguousOrIncompleteCoverage() throws Exception {
        var base=input();
        var retry=new Input(base.kind(),base.groups(),List.of(),null,new Correction(List.of(),List.of(),
                List.of(),List.of("T1"),FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC));
        var mixed=grouped("G1","G2");
        ((com.fasterxml.jackson.databind.node.ObjectNode)mixed).putObject("assignments");
        for(var bad:List.of(grouped("G1","G1","G2"),grouped("G1"),grouped("G1","G3"),grouped(),mixed))
            assertThrows(AgentException.class,()->respond(bad,retry));
        assertThrows(AgentException.class,()->respond(grouped("G1","G2"),base));
        assertEquals(List.of("G1","G2"),respond(grouped("G1","G2"),retry).get(0).members());
    }
    private List<Proposal> respond(com.fasterxml.jackson.databind.JsonNode response,Input input)throws Exception {
        when(client.messages(anyString(),anyMap())).thenReturn(List.of(Map.of("role","user","content","fixture")));

        when(client.complete(anyString(),anyList(),eq(16384),any(CallControl.class),eq(true))).thenReturn(response);
        var config=new DeepSeekProperties(URI.create("http://localhost"),"fixture","fixture","fixture",Duration.ofSeconds(1),384,3072);
        return new DeepSeekFeedbackModels(client,config,json,new PromptCatalog()).analyze(input,new CallControl(Instant.now().plusSeconds(30),new CancellationToken()));
    }
    @Test void hostBuildsDisjointMembersFromOneTopicKeyPerInputId()throws Exception {
        var proposals=analyze("{\"G1\":\"T1\",\"G2\":\"T1\"}",input());
        assertEquals(List.of("G1","G2"),proposals.get(0).members());
        var objects=new FeedbackObjects(mock(com.tianmu.agent.runtime.store.ObjectStore.class),json);
        var result=new FeedbackPlanner(objects,FeedbackPolicy.defaults()).validate("work",input(),proposals);
        assertEquals(2,result.covered());
    }
    @Test void unassignedCatalogDeclarationsAreIgnoredWithoutAcceptingUnsupportedProseOrRetrying()throws Exception {
        when(client.messages(anyString(),anyMap())).thenReturn(List.of(Map.of("role","user","content","fixture")));
        var response=json.readTree("{\"topics\":[{\"key\":\"T1\",\"title\":\"当前主题\",\"observation\":\"本批观点\",\"recommendation\":\"\"},{\"key\":\"T9\",\"title\":\"旧目录主题\",\"observation\":\"没有本批依据的文字\",\"recommendation\":\"\"}],\"assignments\":{\"G1\":\"T1\",\"G2\":\"T1\"}}");
        when(client.complete(anyString(),anyList(),eq(16384),any(CallControl.class),eq(true))).thenReturn(response);
        var config=new DeepSeekProperties(URI.create("http://localhost"),"fixture","fixture","fixture",Duration.ofSeconds(1),384,3072);
        var proposals=new DeepSeekFeedbackModels(client,config,json,new PromptCatalog()).analyze(input(),new CallControl(Instant.now().plusSeconds(30),new CancellationToken()));
        assertEquals(1,proposals.size());assertEquals("T1",proposals.get(0).key());
        var result=new FeedbackPlanner(new FeedbackObjects(mock(com.tianmu.agent.runtime.store.ObjectStore.class),json),FeedbackPolicy.defaults()).validate("work",input(),proposals);
        assertEquals(2,result.covered());assertEquals(List.of("G1","G2"),result.topics().get(0).members());
        verify(client,times(1)).complete(anyString(),anyList(),eq(16384),any(CallControl.class),eq(true));
    }
    @Test void missingAndUnknownIdsRemainRejectedInsteadOfAutoClassified()throws Exception {
        var objects=new FeedbackObjects(mock(com.tianmu.agent.runtime.store.ObjectStore.class),json);var planner=new FeedbackPlanner(objects,FeedbackPolicy.defaults());
        for(String assignments:List.of("{\"G1\":\"T1\"}","{\"G1\":\"T1\",\"G2\":\"T1\",\"G3\":\"T1\"}")) {
            var proposed=analyze(assignments,input());assertEquals("INVALID_ANALYSIS",assertThrows(AgentException.class,()->planner.validate("work",input(),proposed)).code());
        }
    }
    @Test void multipleTopicValuesAndUnknownTopicKeysAreInvalid() {
        for(String assignments:List.of("{\"G1\":[\"T1\",\"T2\"]}","{\"G1\":\"T99\"}"))
            assertEquals("INVALID_ANALYSIS",assertThrows(AgentException.class,()->analyze(assignments,input())).code());
    }
    @Test void undeclaredCatalogTopicRequiresACompleteCorrectedBatch() throws Exception {
        var base = input();
        var known = new Topic("T9", "prior topic", "prior evidence", "", List.of("prior:T9"), 3, 0);
        var failure = assertThrows(AgentException.class, () -> analyze("{\"G1\":\"T1\",\"G2\":\"T9\"}",
                new Input(base.kind(), base.groups(), List.of(known), null)));
        assertEquals("INVALID_ANALYSIS", failure.code());
        assertTrue(failure.getMessage().contains(FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC));

        var correction = new Correction(List.of(), List.of(), List.of(), List.of(),
                FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC);
        var corrected = new Input(base.kind(), base.groups(), List.of(known), null, correction);
        var proposals = respond(grouped("G1","G2"),corrected);
        assertEquals(List.of("G1", "G2"), proposals.get(0).members());
        var capture = org.mockito.ArgumentCaptor.forClass(Map.class);
        verify(client, times(2)).messages(anyString(), capture.capture());
        var retry = json.valueToTree(capture.getValue()).path("correction");
        assertEquals(FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC, retry.path("issue").asText());
        assertTrue(retry.path("instruction").asText().contains("即使该键来自 known_topics"));
        assertTrue(retry.path("instruction").asText().contains("每个本批输入 ID 必须且只能分配一次"));
    }
    @Test void correctionCarriesAssignmentsAndMissingIdsWithoutRepeatingRejectedProse()throws Exception {
        var base=input();var correction=new Correction(List.of(new Proposal("T1","topic","observed","",List.of("G1"))),List.of("G2"),List.of(),List.of());
        analyze("{\"G1\":\"T1\",\"G2\":\"T1\"}",new Input(base.kind(),base.groups(),base.children(),null,correction));
        var capture=org.mockito.ArgumentCaptor.forClass(Map.class);verify(client).messages(anyString(),capture.capture());
        var payload=json.valueToTree(capture.getValue());assertEquals("G2",payload.path("correction").path("missing").get(0).asText());
        assertEquals("T1",payload.path("correction").path("previous_assignments").path("G1").asText());
        assertFalse(payload.path("correction").has("previous_topics"));
        assertEquals(0,payload.path("correction").path("unknown_count").asInt());
        assertFalse(payload.toString().contains("originalIds"));
    }
    @Test void knownTopicsAreIdentityCatalogsRatherThanCuttableHistoricalProse()throws Exception {
        var base=input();var previous=new Topic("T1","字幕可读性","早期观察。".repeat(170)+"末尾的反对意见。","先保持原设置。",List.of("prior:T1"),40,0);
        analyze("{\"G1\":\"T1\",\"G2\":\"T1\"}",new Input(base.kind(),base.groups(),List.of(previous),null));
        var capture=org.mockito.ArgumentCaptor.forClass(Map.class);verify(client).messages(anyString(),capture.capture());
        var known=json.valueToTree(capture.getValue()).path("known_topics").get(0);
        assertEquals("T1",known.path("key").asText());assertEquals("字幕可读性",known.path("title").asText());
        assertFalse(known.has("observation"));assertFalse(known.has("recommendation"));assertEquals(40,known.path("messages").asInt());
    }
    @Test void selectionRejectsFractionalFramePositionsAndCoercedIds()throws Exception {
        when(client.messages(anyString(),anyMap())).thenReturn(List.of(Map.of("role","user","content","fixture")));
        var config=new DeepSeekProperties(URI.create("http://localhost"),"fixture","fixture","fixture",Duration.ofSeconds(1),384,3072);
        var model=new DeepSeekFeedbackModels(client,config,json,new PromptCatalog());
        for(String selection:List.of("{\"representativeIds\":[\"C:1\"],\"frameMs\":[1000.9],\"coherence\":\"COHERENT\",\"distinct\":true,\"reason\":\"依据\"}","{\"representativeIds\":[123],\"frameMs\":[],\"coherence\":\"COHERENT\",\"distinct\":true,\"reason\":\"依据\"}")){
            var response=json.readTree("{\"topics\":[{\"key\":\"T1\",\"title\":\"声音\",\"observation\":\"观察\",\"recommendation\":\"建议\",\"selection\":"+selection+"}],\"assignments\":{\"G1\":\"T1\",\"G2\":\"T1\"}}");
            when(client.complete(anyString(),anyList(),eq(16384),any(CallControl.class),eq(true))).thenReturn(response);
            assertThrows(AgentException.class,()->model.analyzePipeline(input(),new CallControl(Instant.now().plusSeconds(30),new CancellationToken())));
        }
    }

    @Test void retryNamesOnlyBoundedUndeclaredKeysAndStillRequiresFullMembership() throws Exception {
        var base=input();
        var correction=new Correction(List.of(),List.of(),List.of(),
                List.of("T9","T9","T0","T100","T101","arbitrary text"),FeedbackPlanner.ASSIGNMENT_UNKNOWN_TOPIC);
        var retry=new Input(base.kind(),base.groups(),List.of(),null,correction);
        var result=respond(grouped("G1","G2"),retry);
        assertEquals(List.of("G1","G2"),result.get(0).members());
        var capture=org.mockito.ArgumentCaptor.forClass(Map.class);
        verify(client).messages(anyString(),capture.capture());
        var sent=json.valueToTree(capture.getValue()).path("correction");
        assertEquals(json.readTree("[\"T9\",\"T100\"]"),sent.path("undeclared_topic_keys"));
        assertFalse(sent.toString().contains("arbitrary text"));
        assertThrows(AgentException.class,()->analyze("{\"G1\":\"T9\",\"G2\":\"T1\"}",retry));
    }
}
