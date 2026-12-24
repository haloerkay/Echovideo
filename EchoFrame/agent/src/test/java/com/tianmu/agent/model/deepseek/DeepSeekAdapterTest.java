package com.tianmu.agent.model.deepseek;

import com.tianmu.agent.core.StopReason;
import com.tianmu.agent.core.AdaptivePolicy;
import com.tianmu.agent.core.TurnScope;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.ExecutionPolicySnapshot;
import com.tianmu.agent.core.FeedbackAnalysis.Source;
import com.tianmu.agent.core.FeedbackAnalysis.WorkKind;
import com.tianmu.agent.core.MemoryTypes;
import com.tianmu.agent.core.ModelInstructions;
import com.tianmu.agent.core.TaskTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.feedback.FeedbackModels;
import com.tianmu.agent.feedback.FeedbackReportWriting;
import com.tianmu.agent.feedback.FeedbackRerankConfirmation;
import com.tianmu.agent.runtime.control.*;
import com.tianmu.agent.prompt.PromptCatalog;
import com.fasterxml.jackson.databind.*;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.Function;
import static org.junit.jupiter.api.Assertions.*;

class DeepSeekAdapterTest {
    final ObjectMapper mapper = new ObjectMapper().findAndRegisterModules();

    @Test void preparationAcceptsAnEmptyClarificationFlagOnlyWithAnExplicitNoQuestionShape() throws Exception {
        var value = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree("""
                {
                  "primary": "audience-report", "related": [], "matchedVideoIds": ["21"],
                  "sources": ["video", "comment"], "deliveryMode": "report", "reportFocus": "",
                  "timeRange": {"mode": "all_time", "start": null, "end": null}, "playbackRange": null,
                  "forceReanalysis": true, "forceVideoRefresh": true, "screenTextOnly": false, "continuePriorFocus": true,
                  "needsClarification": null, "clarificationQuestion": null, "issue": "NONE", "missingFields": []
                }
                """);
        var plan = DeepSeekPreparationModel.parsePlan(value);
        assertFalse(plan.needsClarification());
        assertTrue(plan.forceVideoRefresh());

        var withMissing = value.deepCopy();
        withMissing.put("issue", "MISSING_FIELDS");
        withMissing.putArray("missingFields").add("time_range");
        assertThrows(IllegalArgumentException.class, () -> DeepSeekPreparationModel.parsePlan(withMissing));

        var withQuestion = value.deepCopy();
        withQuestion.put("clarificationQuestion", "要处理哪段视频？");
        assertThrows(IllegalArgumentException.class, () -> DeepSeekPreparationModel.parsePlan(withQuestion));

        value.remove("needsClarification");
        assertThrows(IllegalArgumentException.class, () -> DeepSeekPreparationModel.parsePlan(value));
    }

    HttpServer server;
    DeepSeekProperties properties;
    DeepSeekClient client;
    final List<JsonNode> requests = new CopyOnWriteArrayList<>();
    final List<String> auth = new CopyOnWriteArrayList<>();
    @org.junit.jupiter.api.io.TempDir java.nio.file.Path detailDirectory;
    Function<JsonNode, String> answer = input -> "{\"kind\":\"CLARIFY\",\"clarification\":\"Date?\"}";
    Function<JsonNode,Map<String,Object>> nativeAnswer;
    int status = 200;
    boolean streamingFixture;
    String finishReason;
    CountDownLatch entered, release;
    @BeforeEach void start() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/chat/completions", exchange -> {
            JsonNode request = mapper.readTree(exchange.getRequestBody().readAllBytes()); requests.add(request);
            auth.add(exchange.getRequestHeaders().getFirst("Authorization"));
            if (entered != null) entered.countDown();
            if (release != null) try { release.await(3, TimeUnit.SECONDS); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
            if (streamingFixture) {
                byte[] body = ("data: {\"choices\":[{\"delta\":{\"content\":\"Hello\"}}]}\n\n" +
                        "data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"stop\"}]}\n\n" +
                        "data: [DONE]\n\n").getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type", "text/event-stream");
                try { exchange.sendResponseHeaders(200, body.length); exchange.getResponseBody().write(body); }
                finally { exchange.close(); }
                return;
            }
            var message=nativeAnswer==null ? Map.<String,Object>of("content",answer.apply(request)):nativeAnswer.apply(request);
            byte[] body = mapper.writeValueAsBytes(Map.of("choices", List.of(Map.of("finish_reason", finishReason!=null?finishReason:message.containsKey("tool_calls")?"tool_calls":"stop",
                    "message", message)), "usage", Map.of("prompt_tokens", 10, "completion_tokens", 5)));
            try { exchange.sendResponseHeaders(status, body.length); exchange.getResponseBody().write(body); }
            finally { exchange.close(); }
        });
        server.start();
        // Stage 4B-2A: the thinking field is chosen by the declared protocol, not by the model name.
        // These cases verify the deepseek.com wire mapping, so they declare it; a loopback host under
        // `auto` resolves to none and would silently send neither family's field.
        properties = new DeepSeekProperties(URI.create("http://127.0.0.1:" + server.getAddress().getPort()), "test-secret",
                "deepseek-flash", "deepseek-v4-pro", Duration.ofMillis(300), 384, 1536,
                "deepseek-flash", true, "high", "low", 16384, "deepseek");
        client = new DeepSeekClient(properties, mapper);
    }
    @AfterEach void stop() { if (release != null) release.countDown(); server.stop(0); }
    CallControl control() { return new CallControl(Instant.now().plusSeconds(2), new CancellationToken()); }
    @Test void structuredOnceUsesTheSharedTransportAndRejectsOversizedInputBeforeSend() {
        answer=request->"{\"passed\":true,\"majorIssues\":[]}";
        var messages=List.of(Map.of("role","user","content","Return JSON"));
        assertTrue(client.completeStructuredOnce(properties.analysisModel(),messages,2048,4096,control()).path("passed").booleanValue());
        assertEquals(1,requests.size());assertEquals(2048,requests.get(0).path("max_tokens").intValue());
        assertEquals("disabled",requests.get(0).path("thinking").path("type").asText());
        assertThrows(AgentException.class,()->client.completeStructuredOnce(properties.analysisModel(),List.of(Map.of("role","user","content","x".repeat(5000))),2048,4096,control()));
        assertEquals(1,requests.size());
    }
    @Test void structuredOnceRevocationBarrierPreventsAnyHttpCall() {
        var revoked=control().withDispatchBarrier(()->{throw new AgentException("FORBIDDEN","revoked");});
        assertThrows(AgentException.class,()->client.completeStructuredOnce(properties.analysisModel(),List.of(Map.of("role","user","content","Return JSON")),2048,4096,revoked));
        assertTrue(requests.isEmpty());
    }
    @Test void mainAndBatchAnalysisSendTheirOwnThinkingEffortAndBudget(){
        client.complete(properties.analysisModel(),List.of(Map.of("role","user","content","Return JSON")),properties.analysisMaxTokens(),control(),true);
        assertEquals("enabled",requests.get(0).path("thinking").path("type").asText());assertEquals("low",requests.get(0).path("reasoning_effort").asText());assertEquals(16384,requests.get(0).path("max_tokens").asInt());
        client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","Answer")),List.of(),properties.harnessMaxTokens(),control());
        assertEquals("high",requests.get(1).path("reasoning_effort").asText());
    }
    @Test void outputExhaustedByThinkingIsExplicitAndNeverAcceptedAsStructuredResult(){
        finishReason="length";nativeAnswer=request->Map.of("reasoning_content","still reasoning","content","{\"topics\":");
        var error=assertThrows(AgentException.class,()->client.complete(properties.analysisModel(),List.of(Map.of("role","user","content","Return JSON")),properties.analysisMaxTokens(),control(),true));
        assertEquals("MODEL_OUTPUT_LIMIT",error.code());
    }
    Input input() { return new Input("视频1001昨天的弹幕数", LocalDate.of(2026, 10, 21), new AccessScope("private-tenant", "private-user", Set.of(1001L))); }
    @org.junit.jupiter.params.ParameterizedTest @org.junit.jupiter.params.provider.ValueSource(booleans={false,true})
    void revokedContextBarrierPreventsAnyActualHttpDispatch(boolean streaming){
        var rejected=control().withDispatchBarrier(()->{throw new AgentException("MEMORY_CONTEXT_INVALIDATED","revoked");});
        var messages=client.messages("rules",Map.of("query","fabricated private source"));
        var error=assertThrows(AgentException.class,()->{if(streaming)client.completeHarness("deepseek-flash",messages,List.of(),128,rejected.withTextOutput(text->{}));else client.complete("deepseek-flash",messages,128,rejected);});
        assertEquals("MEMORY_CONTEXT_INVALIDATED",error.code());assertTrue(requests.isEmpty());
    }
    @Test void confirmationRecoversWrongGroupButRejectsInventedExpressionsWithoutRetry(){
        var models=new DeepSeekFeedbackModels(client,properties,mapper,new PromptCatalog());
        var comment=new com.tianmu.agent.feedback.FeedbackModels.Group("C:1",
                com.tianmu.agent.core.FeedbackAnalysis.Source.COMMENT,"观众希望展示相机菜单的具体位置。","",false,null,1,
                List.of("C:1"),"D1",10L);
        var input=new com.tianmu.agent.feedback.FeedbackModels.Input(com.tianmu.agent.core.FeedbackAnalysis.WorkKind.CLASSIFY,
                List.of(comment),List.of(),null);
        String result="""
                {"topics":[{"title":"菜单说明","observation":"观众希望看到菜单的具体位置。","evidence":[{"groupId":"写错的分组","expressionId":"E1"}],"quotes":["E1"],"frameMs":[]}]}
                """;
        answer=request->result;
        assertEquals(List.of("C:1"),models.confirmReranked(input,control()).get(0).members());
        assertEquals(1,requests.size());
        answer=request->result.replace("E1","E999");
        assertEquals("INVALID_ANALYSIS",assertThrows(AgentException.class,()->models.confirmReranked(input,control())).code());
        assertEquals(2,requests.size());
        answer=request->"{\"topics\":[]}";
        assertEquals(List.of(),models.confirmReranked(input,control()));
        assertEquals(3,requests.size());
    }
    @Test void rerankedConfirmationAcceptsFiveKilobytesButKeepsABound() {
        var normal=List.of(Map.of("role","user","content","a".repeat(5000)));
        assertDoesNotThrow(() -> client.completeFeedbackOnce(properties.analysisModel(),normal,control()));
        assertEquals(1,requests.size());
        var excessive=List.of(Map.of("role","user","content","a".repeat(DeepSeekClient.FEEDBACK_CONFIRMATION_MAX_INPUT_BYTES+1024)));
        var error=assertThrows(AgentException.class,() -> client.completeFeedbackOnce(properties.analysisModel(),excessive,control()));
        assertEquals("MODEL_CONTEXT_TOO_LARGE",error.code());
        assertEquals(1,requests.size());
    }
    @Test void summaryWithoutRequiredTopicsIsRejectedBeforeASeparateCorrectedWrite() throws Exception {
        var models=new DeepSeekFeedbackModels(client,properties,mapper,new PromptCatalog());
        var topic=new com.tianmu.agent.core.FeedbackAnalysis.Topic("confirmed-topic","流畅度","希望改善滚动流畅度","",
                List.of("C:1"),1,0);
        var group=new FeedbackModels.Group("C:1",Source.COMMENT,"希望滚动更流畅。","",false,null,1,List.of("C:1"),"G1");
        var input=new FeedbackModels.Input(WorkKind.MERGE,List.of(group),List.of(topic),null);
        answer=request->"{\"overallSummary\":[\"反馈涉及滚动流畅度。\"]}";
        var rejected=assertThrows(AgentException.class,()->models.writeReportDraft(input,control()));
        assertTrue(rejected.getMessage().contains(FeedbackReportWriting.MISSING_TOPICS));
        assertEquals(1,requests.size(),"The provider adapter must not retry on its own");
        var correction=new FeedbackModels.Correction(List.of(),List.of(),List.of(),List.of(),FeedbackReportWriting.MISSING_TOPICS,1);
        var corrected=new FeedbackModels.Input(WorkKind.MERGE,input.groups(),input.children(),null,correction);
        answer=request->"{\"topics\":[{\"topicId\":\"T1\",\"observation\":\"观众希望滚动更流畅。\",\"recommendation\":\"\"}]}";
        assertEquals(List.of(topic.id()),models.writeReportDraft(corrected,control()).topics().get(0).members());
        assertEquals(2,requests.size());
        var payload=mapper.readTree(requests.get(1).path("messages").get(1).path("content").asText());
        assertEquals(FeedbackReportWriting.MISSING_TOPICS,payload.path("correction").path("issue").asText());
        assertEquals("T1",payload.path("topics").get(0).path("topicId").asText());
        assertTrue(payload.path("correction").path("instruction").asText().contains("总览不能代替主题正文"));
    }
    @Test void exaggerationCorrectionGuidesReportWritingWithExplicitBannedWords() throws Exception {
        var models=new DeepSeekFeedbackModels(client,properties,mapper,new PromptCatalog());
        var topic=new com.tianmu.agent.core.FeedbackAnalysis.Topic("confirmed-topic","情绪讨论","情绪并不一边倒","",
                List.of("C:1"),1,0);
        var group=new FeedbackModels.Group("C:1",Source.COMMENT,"有人喜欢也有人犹豫。","",false,null,1,List.of("C:1"),"G1");
        var correction=new FeedbackModels.Correction(List.of(),List.of(),List.of(),List.of(),"NARRATIVE_EXAGGERATION",1);
        var corrected=new FeedbackModels.Input(WorkKind.MERGE,List.of(group),List.of(topic),null,correction);
        answer=request->"{\"overallSummary\":[\"观众既有肯定也有犹豫。\"],\"topics\":[{\"topicId\":\"T1\",\"observation\":\"观众对不同点各有看法。\",\"recommendation\":\"\"}]}";
        assertEquals(List.of(topic.id()),models.writeReportDraft(corrected,control()).topics().get(0).members());
        assertEquals(1,requests.size());
        var payload=mapper.readTree(requests.get(0).path("messages").get(1).path("content").asText());
        assertEquals("NARRATIVE_EXAGGERATION",payload.path("correction").path("issue").asText());
        String instruction=payload.path("correction").path("instruction").asText();
        for(String hint:List.of("overallSummary","大多数","清一色","一边倒","普遍认为","所有人都","完整输出所有确认主题")){
            assertTrue(instruction.contains(hint),"Missing hint "+hint+" in "+instruction);
        }
    }
    @Test void largeCommentThreadsKeepTheirFullEvidenceInsideTheRerankedConfirmationLimit() throws Exception {
        var groups=new ArrayList<FeedbackModels.Group>();
        for(int i=0;i<28;i++){
            String root="C:"+i+"00123456789", first="C:"+i+"00234567890", next="C:"+i+"00345678901";
            var replies=List.of(new FeedbackModels.Reply(first,root,"建议在说明里补一张尺寸表。",null),
                    new FeedbackModels.Reply(next,first,"我更关心这两个接口能否同时使用。",0L,true));
            groups.add(new FeedbackModels.Group(root,Source.COMMENT,"希望在下一期解释不同规格的接口和用法。",
                    i%5==0?"同一串讨论中有补充信息。":"",false,null,3,List.of(root,first,next),"G1",null,replies));
        }
        var expected=mapper.readTree(mapper.writeValueAsBytes(FeedbackRerankConfirmation.confirmationEvidence(groups)));
        var prompts=new PromptCatalog();
        var original=client.messages(prompts.text("feedback.confirm-reranked"),Map.of("evidence",expected,"max_topics",5));
        assertTrue(mapper.writeValueAsBytes(original).length>DeepSeekClient.FEEDBACK_CONFIRMATION_INPUT_BYTES);
        answer=request->"{\"topics\":[]}";
        var models=new DeepSeekFeedbackModels(client,properties,mapper,prompts);
        assertEquals(List.of(),models.confirmReranked(new FeedbackModels.Input(WorkKind.CLASSIFY,groups,List.of(),null),control()));

        assertEquals(1,requests.size());
        var messages=requests.get(0).required("messages");
        assertTrue(mapper.writeValueAsBytes(messages).length<=DeepSeekClient.FEEDBACK_CONFIRMATION_INPUT_BYTES);
        var payload=mapper.readTree(messages.get(1).required("content").asText());
        var fields=payload.required("evidenceFields");
        var replyFields=payload.required("replyFields");
        var compactRows=payload.required("evidence");
        assertEquals(expected.size(),compactRows.size());
        for(int i=0;i<compactRows.size();i++){
            var originalRow=expected.get(i);
            var compactRow=compactRows.get(i);
            for(int j=0;j<fields.size();j++){
                String field=fields.get(j).asText();
                if("replies".equals(field)){
                    var originalReplies=originalRow.required(field);
                    var compactReplies=compactRow.get(j);
                    assertEquals(originalReplies.size(),compactReplies.size());
                    for(int k=0;k<originalReplies.size();k++)
                        for(int l=0;l<replyFields.size();l++)
                            assertEquals(originalReplies.get(k).required(replyFields.get(l).asText()),compactReplies.get(k).get(l));
                }else{
                    assertEquals(originalRow.required(field),compactRow.get(j));
                }
            }
        }
    }
    Input candidateInput() {
        var old=input();var catalog=new com.tianmu.agent.preparation.IntentCandidateCatalog(new com.tianmu.agent.skill.SkillCatalog(),new com.tianmu.agent.tool.ToolCatalog());
        return new Input(old.query(),old.businessDate(),old.scope(),old.memory(),old.requestedAt(),catalog.candidates(old.scope()));
    }
    @Test void plannerReceivesHostRollingRangeAtSecondPrecision() throws Exception {
        var model = new DeepSeekPreparationModel(client,properties,mapper,new PromptCatalog());
        var base = candidateInput();
        answer = request -> """
                {"primary":"audience-report","related":[],"matchedVideoIds":[],"sources":["comment"],
                 "deliveryMode":"report","reportFocus":"","timeRange":{"mode":"all_time","start":null,"end":null},
                 "playbackRange":null,"forceReanalysis":false,"forceVideoRefresh":false,"screenTextOnly":false,
                 "continuePriorFocus":false,"needsClarification":false,"clarificationQuestion":null,"issue":"NONE","missingFields":[]}
                """;
        for (String query : List.of("过去一个月的评论", "上个月的评论", "评论中有人说过“过去一个月”吗", "过去31天的评论")) {
            model.plan(new Input(query,LocalDate.of(2026,11,10),base.scope(),base.memory(),
                    Instant.parse("2026-11-10T03:25:15.123Z"),base.intentCandidates()), List.of(),control());
            var messages = requests.get(requests.size()-1).path("messages");
            var payload = mapper.readTree(messages.get(messages.size()-1).path("content").asText());
            if (query.startsWith("过去一个月")) {
                var hint = payload.required("rollingFeedbackRange");
                assertEquals("2026-10-11T11:25:15",hint.required("start").asText());
                assertEquals("2026-11-10T11:25:15",hint.required("end").asText());
            } else assertFalse(payload.has("rollingFeedbackRange"));
        }

        // Friday 2026-11-13 15:00+08:00 (= 07:00Z): weekday hints resolve only to that single completed day.
        var fridayDate = LocalDate.of(2026, 11, 13);
        var fridayAt = Instant.parse("2026-11-13T07:00:00Z");
        for (var entry : Map.of(
                "视频21本周三的评论", List.of("2026-11-11T00:00:00", "2026-11-12T00:00:00"),
                "视频21这周一的评论", List.of("2026-11-09T00:00:00", "2026-11-10T00:00:00"),
                "视频21本周的评论", List.of("2026-11-09T00:00:00", "2026-11-13T15:00:00")).entrySet()) {
            model.plan(new Input(entry.getKey(), fridayDate, base.scope(), base.memory(), fridayAt, base.intentCandidates()),
                    List.of(), control());
            var messages = requests.get(requests.size() - 1).path("messages");
            var payload = mapper.readTree(messages.get(messages.size() - 1).path("content").asText());
            var hint = payload.required("rollingFeedbackRange");
            assertEquals(entry.getValue().get(0), hint.required("start").asText(), entry.getKey());
            assertEquals(entry.getValue().get(1), hint.required("end").asText(), entry.getKey());
        }
        for (String clarifyQuery : List.of("视频21本周末的评论", "视频21本周日的评论", "视频21本周三四的评论")) {
            model.plan(new Input(clarifyQuery, fridayDate, base.scope(), base.memory(), fridayAt, base.intentCandidates()),
                    List.of(), control());
            var messages = requests.get(requests.size() - 1).path("messages");
            var payload = mapper.readTree(messages.get(messages.size() - 1).path("content").asText());
            assertFalse(payload.has("rollingFeedbackRange"), clarifyQuery);
        }
    }

    @Test void capabilityIntentReceivesTheSnapshotAndReturnsBoundedPrimaryAndRelatedGoals() throws Exception {
        answer=request->"{\"primary\":\"audience-report\",\"related\":[\"video-content\",\"comment-analysis\"]}";
        var model=new DeepSeekPreparationModel(client,properties,mapper,new PromptCatalog());
        var result=model.recognizeIntent(candidateInput(),control());
        assertEquals(Intent.DANMAKU_REPORT,result.intent());assertEquals("audience-report",result.primary());
        assertEquals(List.of("video-content","comment-analysis"),result.related());
        var messages=requests.get(0).path("messages");var payload=mapper.readTree(messages.get(messages.size()-1).path("content").asText());
        assertEquals(12,payload.path("intentCandidates").size());
        assertTrue(java.util.stream.StreamSupport.stream(payload.path("intentCandidates").spliterator(),false)
                .noneMatch(candidate->candidate.has("tools")));
        assertEquals("视频1001昨天的弹幕数",payload.path("query").asText());
    }
    @Test void jointV2KeepsValidatedGoalWhenOnlyEmotionIsInvalid() throws Exception {
        var tuning=new AdaptivePolicy.Tuning(true,true,true,0,AdaptivePolicy.Dynamic.ENFORCE,70,85,false);
        var policy=new AdaptivePolicy(AdaptivePolicy.Routing.ADAPTIVE,AdaptivePolicy.Scope.ENFORCE,AdaptivePolicy.Projection.SCOPED,
                AdaptivePolicy.Window.OFF,0,512,"utf8-upper-v1",true,tuning);
        var frozen=new ExecutionPolicySnapshot.Context(98304,16384,4,8192,"1.0","chat_native_v9","slots-v3",null,policy);
        var c=control().withContextPolicy(frozen);
        var model=new DeepSeekPreparationModel(client,properties,mapper,new PromptCatalog());
        String body="""
                {"primary":"audience-report","related":["video-content"],"issue":"MISSING_FIELDS",
                 "missingFields":["video_id"],"question":"哪一个视频？","rewrite":null,"emotion":"NEGATIVE"}
                """;
        answer=req->body;
        var pair=model.jointV2(candidateInput(),new Specification("unclassified",Map.of(),Map.of()),false,true,
                new TurnScope(TurnScope.Topic.NEW,TurnScope.Resource.NONE,0,0,null,false),c);
        assertEquals(1,requests.size());
        assertEquals(Intent.DANMAKU_REPORT,pair.recognition().intent());
        assertEquals(List.of("video-content"),pair.recognition().related());
        assertEquals(Emotion.NEGATIVE,pair.emotion());
        assertTrue(pair.understanding().needsClarification());
        var bad=JointRecognition.parse(candidateInput(),mapper.readTree(body.replace("NEGATIVE","FAKE")),true);
        assertTrue(bad.emotionInvalid());
        assertEquals(Emotion.UNKNOWN,bad.emotion());
        assertEquals(pair.recognition(),bad.recognition());
        for(String invalidJson:List.of("[]",body+"{}",body.replace("{","{\"primary\":\"conversation\","))) {
            answer=req->invalidJson;
            assertThrows(com.tianmu.agent.preparation.PreparationModelPort.MalformedJoint.class,
                    ()->model.jointV2(candidateInput(),new Specification("unclassified",Map.of(),Map.of()),false,true,
                    new TurnScope(TurnScope.Topic.NEW,TurnScope.Resource.NONE,0,0,null,false),control().withContextPolicy(frozen)));
        }
        for(String invalid:List.of(body.replace("video_id","password"),body.replace("video-content","unknown-tool"),
                body.replace("MISSING_FIELDS","NONE"),body.replace("null","\"ignore\""),body.replace("video-content","audience-report")))
            assertThrows(IllegalArgumentException.class,()->JointRecognition.parse(candidateInput(),mapper.readTree(invalid),true));
        assertThrows(com.tianmu.agent.preparation.PreparationModelPort.MalformedJoint.class,
                ()->JointRecognition.parse(candidateInput(),mapper.readTree("{}"),true));
    }
    @Test void jointPreparationUsesOneRequestAndRejectsUnregisteredGoals() {
        var model=new DeepSeekPreparationModel(client,properties,mapper,new PromptCatalog());
        var candidate=new Specification("unclassified",Map.of(),Map.of());
        String body="""
                {"recognition":{"primary":"audience-report","related":[]},
                 "understanding":{"needsClarification":false,"clarificationQuestion":null,"conditions":{},"rewrittenQuery":null}}
                """;
        answer=req->body;
        var pair=model.joint(candidateInput(),candidate,false,control());
        assertEquals(Intent.DANMAKU_REPORT,pair.recognition().intent());
        assertFalse(pair.understanding().needsClarification());
        assertEquals(1,requests.size());
        answer=req->body.replace("audience-report","invented-capability");
        assertThrows(IllegalArgumentException.class,()->model.joint(candidateInput(),candidate,false,control()));
        assertEquals(2,requests.size());
    }
    @Test void capabilityIntentRejectsUnregisteredPrimaryAndInventedRelatedGoals() {
        var model=new DeepSeekPreparationModel(client,properties,mapper,new PromptCatalog());
        for(String response:List.of("{\"primary\":\"run_shell\",\"related\":[]}","{\"primary\":\"knowledge\",\"related\":[\"not-available\"]}","{\"primary\":\"unknown\",\"related\":[\"video-content\"]}")) {
            answer=request->response;assertThrows(IllegalArgumentException.class,()->model.recognizeIntent(candidateInput(),control()));
        }
    }
    @Test void intentCandidateListRemainsInTheSharedPrefixWhenQueryAndMemoryChange(TestReporter reporter) throws Exception {
        var model = new DeepSeekPreparationModel(client, properties, mapper, new PromptCatalog());
        var input = candidateInput();
        answer = request -> "{\"primary\":\"video-metrics\",\"related\":[]}";
        model.recognizeIntent(input, control());
        var nextMemory = new MemoryTypes.View(2, "刚查过视频 1001 的弹幕数。", List.of(), false);
        model.recognizeIntent(new Input("查今天的弹幕数", input.businessDate(), input.scope(),
                nextMemory, input.requestedAt(), input.intentCandidates()), control());

        var previousOrder = new ArrayList<String>();
        var candidateFirst = new ArrayList<String>();
        for (var request : requests) {
            String content = request.path("messages").get(1).path("content").asText();
            var payload = mapper.readTree(content);
            var baseline = mapper.createObjectNode();
            for (String key : List.of("memory", "query", "intentCandidates")) {
                baseline.set(key, payload.get(key));
            }
            assertEquals(payload, baseline);
            previousOrder.add(mapper.writeValueAsString(baseline));
            candidateFirst.add(content);
        }
        assertEquals(requests.get(0).path("messages").get(0), requests.get(1).path("messages").get(0));
        String candidates = mapper.readTree(candidateFirst.get(0)).path("intentCandidates").toString();
        int candidatePrefixBytes = ("{\"intentCandidates\":" + candidates).getBytes(StandardCharsets.UTF_8).length;
        int before = Arrays.mismatch(previousOrder.get(0).getBytes(StandardCharsets.UTF_8), previousOrder.get(1).getBytes(StandardCharsets.UTF_8));
        int after = Arrays.mismatch(candidateFirst.get(0).getBytes(StandardCharsets.UTF_8), candidateFirst.get(1).getBytes(StandardCharsets.UTF_8));
        assertTrue(before < candidatePrefixBytes);
        assertTrue(after >= candidatePrefixBytes);
        reporter.publishEntry("intentCacheUserPrefixBytes", before + " -> " + after);
    }
    ModelContext context() { return new ModelContext(input().query(), input().businessDate(), input().scope(), Set.of(), List.of(), List.of(), 6); }
    @Test void plainAnswerRetainsAllMaterialEvidenceReferences(){
        answer=request->"这里可以这样理解。";
        var source=new ToolResult("analyze_video_content",Map.of("materials",List.of()),"first",null,null,null,List.of("second"));
        var context=new ModelContext("解释这里",input().businessDate(),input().scope(),Set.of(),List.of(source),List.of(),6);
        var result=new DeepSeekHarnessModel(client,properties,mapper,new PromptCatalog()).decide(context,control());
        assertEquals(List.of("first","second"),result.answer().evidenceIds());
    }
    @Test void applicationInstructionsRequireNativeToolsInsteadOfTextPreview() {
        String query="生成智能弹幕草稿"; var scope=input().scope(); var date=input().businessDate();
        var tool=new ToolDefinition("prepare_danmaku_draft","保存草稿",Map.of("type","object"));
        var prep=new PreparedRequest(query,query,Emotion.NEUTRAL,Set.of(),Set.of(),Intent.OTHER);
        var task=new PreparedTask(UUID.randomUUID(),query,query,date,"Asia/Shanghai",scope,prep,
                new Specification("creator.draft",Map.of("video_id",1001L,"kind","DANMAKU"),Map.of()),Map.of(),
                Set.of(tool.name()),Instant.now().plusSeconds(30),6);
        var context=new ModelContext(query,date,scope,Set.of("smart-danmaku"),List.of(),List.of(tool),3,false,"",
                null,task,MemoryTypes.View.empty(),List.of(),null,new CapabilityDirectory(List.of(),List.of()));
        var model = new DeepSeekHarnessModel(client, properties, mapper, new PromptCatalog());
        model.decide(context,control());
        assertEquals("auto", requests.get(0).path("tool_choice").asText(), "The adapter uses the supplied instructions");
        nativeAnswer=request->{
            assertEquals("required",request.path("tool_choice").asText());
            return Map.of("role","assistant","tool_calls",List.of(Map.of("id","draft-call-1","type","function","function",Map.of("name",tool.name(),"arguments","{}"))));
        };
        assertEquals(Kind.TOOL,model.decide(context.withInstructions(ModelInstructions.requireAny()),control()).kind());
    }
    ModelContext nativeContext(List<ToolResult> results,List<ToolExchange> exchanges) {
        return new ModelContext(input().query(),input().businessDate(),input().scope(),Set.of(),results,
                List.of(new ToolDefinition("analyze_video_content","video",Map.of("type","object","properties",Map.of("video_id",Map.of("type","integer")))),new ToolDefinition("query_audience","audience",Map.of("type","object"))),6,false,"",null,null,com.tianmu.agent.core.MemoryTypes.View.empty(),exchanges);
    }
    @Test void nativeToolDefinitionsAndActualProviderIdSurviveTheNextTurn() {
        nativeAnswer=request->Map.of("reasoning_content","先核对视频来源。","tool_calls",List.of(Map.of("id","provider-call-731","type","function","function",Map.of("name","analyze_video_content","arguments","{\"video_id\":2114367144786530304,\"focus\":\"观众反馈中提到的画面\"}"))));
        var model=new DeepSeekHarnessModel(client,properties,mapper,new PromptCatalog());
        var decision=model.decide(nativeContext(List.of(),List.of()).withInstructions(ModelInstructions.automatic().withParallelToolCalls(true)),control());
        assertEquals(2114367144786530304L,((Number)decision.call().arguments().get("video_id")).longValue());
        assertEquals("provider-call-731",decision.call().providerCallId());assertEquals("先核对视频来源。",decision.call().reasoningContent());
        assertEquals("analyze_video_content",requests.get(0).path("tools").get(0).path("function").path("name").asText());
        assertFalse(requests.get(0).has("response_format"));assertTrue(requests.get(0).path("parallel_tool_calls").asBoolean());
        nativeAnswer=null;answer=request->"已读取，这是基于画面的建议。";
        var result=new ToolResult(decision.call().name(),Map.of("summary","鸭子"),"ev_1");
        var finalDecision=model.decide(nativeContext(List.of(result),List.of(new ToolExchange(decision.call(),result))),control());
        assertEquals("已读取，这是基于画面的建议。",finalDecision.answer().text());assertEquals(List.of("ev_1"),finalDecision.answer().evidenceIds());
        var messages=requests.get(1).path("messages");
        assertEquals("provider-call-731",messages.get(messages.size()-4).path("tool_calls").get(0).path("id").asText());
        assertEquals("provider-call-731",messages.get(messages.size()-3).path("tool_call_id").asText());
        assertTrue(messages.get(messages.size()-4).path("content").asText().isEmpty());assertEquals("先核对视频来源。",messages.get(messages.size()-4).path("reasoning_content").asText());
        assertNotEquals(new ToolCall("x",Map.of("a",1),"first"),new ToolCall("x",Map.of("a",1),"second"));
    }
    @Test void parameterDescriptionsAndDynamicNamesReachTheActualNativeRequestUnchanged() {
        var catalog=new com.tianmu.agent.tool.ToolCatalog();var skills=new com.tianmu.agent.skill.SkillCatalog();
        var declared=catalog.all().values().stream().map(t->t.name().equals("read_skill")?
                new com.tianmu.agent.tool.builtin.ReadSkillTool().describe(t,skills):t).toList();
        client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","Inspect available tools")),declared,128,control());
        var functions=new HashMap<String,JsonNode>();
        for(var tool:requests.get(0).path("tools"))functions.put(tool.path("function").path("name").asText(),tool.path("function"));
        for(var definition:declared)assertEquals(mapper.valueToTree(definition.inputSchema()),functions.get(definition.name()).path("parameters"));
        var name=functions.get("read_skill").path("parameters").path("properties").path("name");
        assertFalse(name.path("description").asText().isBlank());assertEquals(mapper.valueToTree(skills.names().stream().sorted().toList()),name.path("enum"));
        assertFalse(functions.get("prepare_creator_interactions").path("parameters").path("properties").path("items").path("items").path("properties").path("playback_ms").path("description").asText().isBlank());
    }
    @Test void sameReportQueryKeepsTheStablePrefixAcrossSkillDisclosureInTheActualRequest() {
        var date = input().businessDate();
        var scope = input().scope();
        var query = "上次报告里观众主要在吐槽什么？";
        var prior = UUID.randomUUID();
        var link = "/api/agent/runs/00000000-0000-4000-8000-000000000001/reports/rp_00000000-0000-4000-8000-000000000002";
        var history = new MemoryTypes.View(1, "", List.of(
                new MemoryTypes.Message(UUID.randomUUID(),prior,2,"user","上次的报告是哪份？",Instant.EPOCH),
                new MemoryTypes.Message(UUID.randomUUID(),prior,3,"assistant",link,Instant.EPOCH)),false)
                .withCompaction(List.of(new MemoryTypes.Compaction(UUID.randomUUID(),1,1,1,1,Map.of("summary","旧会话摘要"))))
                .withPersistent(List.of(new MemoryTypes.Persistent(UUID.randomUUID(),1,"USER","test","PREFERENCE","先给结论")));
        var publicTool = new ToolDefinition("read_skill","读取技能",Map.of("type","object"));
        var reportTool = new ToolDefinition("read_report","读取已有报告",Map.of("type","object"));
        var directory = new CapabilityDirectory(List.of(new CapabilitySummary(publicTool.name(),publicTool.description())),
                List.of(new CapabilitySummary("resource-discovery","查找历史产物")));
        var prep = new PreparedRequest(query,query,Emotion.NEUTRAL,Set.of(),Set.of(),Intent.OTHER);
        var task = new PreparedTask(UUID.randomUUID(),query,query,date,"Asia/Shanghai",scope,prep,
                new Specification("resource.lookup",Map.of("report_reference_required",true),Map.of()),Map.of(),
                Set.of(publicTool.name(),reportTool.name()),Instant.now().plusSeconds(30),6);
        var skillCall = new ToolCall("read_skill",Map.of("name","resource-discovery"),"skill-1");
        var skillResult = new ToolResult("read_skill",Map.of("instructions","读取报告主题"),null);
        var first = new ModelContext(query,date,scope,Set.of(),List.of(),List.of(publicTool),4,false,"",
                null,task,history,List.of(),null,directory)
                .withInstructions(ModelInstructions.requireNamed("read_skill", "本轮先读取资源技能。"));
        var next = new ModelContext(query,date,scope,Set.of("resource-discovery"),List.of(skillResult),List.of(reportTool,publicTool),3,false,"",
                null,task,history,List.of(new ToolExchange(skillCall,skillResult)),null,directory)
                .withInstructions(ModelInstructions.requireNamed("read_report", "读取已定位的历史报告。"));
        var finish = new ModelContext(query,date,scope,Set.of("resource-discovery"),List.of(skillResult),List.of(),0,true,"use evidence",
                null,task,history,List.of(new ToolExchange(skillCall,skillResult)),null,directory);
        var report = new ToolResult("read_report",Map.of("topics",List.of("字幕延迟")),"ev_report");
        var reportCall = new ToolCall("read_report",Map.of("section","topics"),"report-1");
        var afterReport = new ModelContext(query,date,scope,Set.of("resource-discovery"),List.of(skillResult,report),next.availableTools(),2,false,"",
                null,task,history,List.of(new ToolExchange(skillCall,skillResult),new ToolExchange(reportCall,report)),null,directory);
        var model = new DeepSeekHarnessModel(client,properties,mapper,new PromptCatalog());
        for (String projection : List.of(ExecutionPolicySnapshot.Context.LEGACY_PROJECTION,ExecutionPolicySnapshot.Context.CURRENT_PROJECTION)) {
            var policy = new ExecutionPolicySnapshot.Context(98304,16384,4,8192,"1.0",projection,"slots-v1");
            nativeAnswer = request -> {
                var name=request.path("tool_choice").path("function").path("name").asText();
                return Map.of("tool_calls",List.of(Map.of("id","provider-1","type","function","function",Map.of("name",name,"arguments","{}"))));
            };
            model.decide(first,control().withContextPolicy(policy));
            model.decide(next,control().withContextPolicy(policy));
        }
        nativeAnswer=null;
        model.decide(afterReport,control());
        model.decide(finish,control());
        var oldFirst=requests.get(0).path("messages");
        var oldNext=requests.get(1).path("messages");
        var newFirst=requests.get(2).path("messages");
        var newNext=requests.get(3).path("messages");
        var thirdRequest=requests.get(4);
        var finalRequest=requests.get(5);
        assertNotEquals(oldFirst.get(0),oldNext.get(0));
        assertTrue(oldFirst.get(0).path("content").asText().contains("本轮先读取"));
        assertTrue(newFirst.get(0).path("content").asText().contains("<public_tools>"));
        assertTrue(newFirst.get(0).path("content").asText().contains("<available_skills>"));
        assertFalse(newFirst.get(0).path("content").asText().contains("本轮先读取"));
        assertTrue(newFirst.get(1).path("content").asText().startsWith("<compaction>"));
        assertEquals("上次的报告是哪份？",newFirst.get(2).path("content").asText());
        assertEquals(link,newFirst.get(3).path("content").asText());
        int userIndex=newFirst.size()-2;
        assertEquals(query,newFirst.get(userIndex).path("content").asText());
        assertTrue(newFirst.get(userIndex-1).path("content").asText().startsWith("<memory_context>"));
        for(int i=0;i<=userIndex;i++)assertEquals(newFirst.get(i),newNext.get(i),"shared prefix at "+i);
        assertEquals("skill-1",newNext.get(userIndex+1).path("tool_calls").get(0).path("id").asText());
        assertEquals("skill-1",newNext.get(userIndex+2).path("tool_call_id").asText());
        assertTrue(newNext.get(userIndex+3).path("content").asText().contains("required_action"));
        assertTrue(newNext.get(userIndex+3).path("content").asText().contains("\"business_date\":\"2026-10-21\""));
        assertTrue(newNext.get(userIndex+3).path("content").asText().contains("\"timezone\":\"Asia/Shanghai\""));
        assertFalse(newNext.toString().contains("<execution_context>"));
        assertTrue(newNext.get(userIndex+4).path("content").asText().startsWith("<disclosed_tools>"));
        assertEquals("read_report",requests.get(3).path("tool_choice").path("function").path("name").asText());
        assertEquals("read_skill",requests.get(3).path("tools").get(0).path("function").path("name").asText());
        assertEquals("read_report",requests.get(3).path("tools").get(1).path("function").path("name").asText());
        assertEquals(requests.get(3).path("tools"),thirdRequest.path("tools"));
        for(int i=0;i<=userIndex+2;i++)assertEquals(newNext.get(i),thirdRequest.path("messages").get(i),"shared prefix including skill result at "+i);
        assertFalse(finalRequest.has("tools"));
        assertEquals(newFirst.get(0),finalRequest.path("messages").get(0));
        assertTrue(finalRequest.path("messages").get(finalRequest.path("messages").size()-1).path("content").asText().startsWith("<output_contract>"));
    }
    @Test void nativeParallelFlagComesFromTheHost() {
        var tools=List.of(new ToolDefinition("analyze_comments","comments",Map.of("type","object")),
                new ToolDefinition("analyze_danmaku","danmaku",Map.of("type","object")));
        client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","prepare")),tools,128,control());
        assertFalse(requests.get(0).path("parallel_tool_calls").asBoolean(true));
        var custom = new ToolDefinition("custom_lookup", "lookup", Map.of("type", "object"));
        client.completeHarnessRequest(properties.harnessModel(),List.of(Map.of("role","user","content","prepare")),List.of(custom),128,control(),
                ModelInstructions.automatic().withParallelToolCalls(true));
        assertTrue(requests.get(1).path("parallel_tool_calls").asBoolean());
    }
    @Test void aNamedToolDoesNotUseTheProvidersRequiredSentinel() {
        var tool = new ToolDefinition("required", "lookup", Map.of("type", "object"));
        nativeAnswer = request -> Map.of("tool_calls", List.of(Map.of("id","call-1","type","function",
                "function",Map.of("name",tool.name(),"arguments","{}"))));
        client.completeHarnessRequest(properties.harnessModel(), List.of(Map.of("role","user","content","read")),
                List.of(tool), 128, control(), ModelInstructions.requireNamed(tool.name(), ""));
        assertEquals("required", requests.get(0).path("tool_choice").path("function").path("name").asText());
        assertFalse(requests.get(0).path("parallel_tool_calls").asBoolean(true));
    }
    @Test void nativeToolArrayPreservesPreviouslyDisclosedToolsBeforeNewTools() {
        var catalog = new com.tianmu.agent.tool.ToolCatalog().all();
        var common = catalog.get("read_skill");
        var first = catalog.get("read_report");
        var added = catalog.get("query_video_metrics");
        var model = new DeepSeekHarnessModel(client, properties, mapper, new PromptCatalog());
        var input = input();
        var context = new ModelContext("你好", input.businessDate(), input.scope(), Set.of(), List.of(),
                List.of(added, first, common), 3)
                .withCapabilities(new CapabilityDirectory(List.of(new CapabilitySummary(common.name(), common.description())),
                        List.of(), new ToolOrder(List.of(common.name()), List.of(first.name(), added.name()))));
        answer = request -> "你好。";
        var oldPolicy = new ExecutionPolicySnapshot.Context(98304, 16384, 4, 8192, "1.0",
                ExecutionPolicySnapshot.Context.DATE_TAIL_PROJECTION, "slots-v1");
        model.decide(context, control().withContextPolicy(oldPolicy));
        model.decide(context, control());
        var oldTools = requests.get(0).path("tools");
        var newTools = requests.get(1).path("tools");
        assertEquals(oldTools.get(0), newTools.get(0));
        assertEquals(oldTools.get(1), newTools.get(2));
        assertEquals(oldTools.get(2), newTools.get(1));
        assertEquals("read_report", newTools.get(1).path("function").path("name").asText());
        assertEquals("query_video_metrics", newTools.get(2).path("function").path("name").asText());
        assertEquals(requests.get(0).path("messages"), requests.get(1).path("messages"));
    }
    @Test void requiredResourceReadsReachTheProviderAsRequiredAndReleaseAfterTheRead(){
        var tools=nativeContext(List.of(),List.of()).availableTools();
        nativeAnswer=request->Map.of("tool_calls",List.of(Map.of("id","required-read","type","function","function",Map.of("name","analyze_video_content","arguments","{\"video_id\":1001}"))));
        client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","read")),tools,128,control(),true);
        assertEquals("required",requests.get(0).path("tool_choice").asText());assertEquals("disabled",requests.get(0).path("thinking").path("type").asText());
        nativeAnswer=null;answer=request->"已读取。";
        client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","answer")),tools,128,control(),false);
        assertEquals("auto",requests.get(1).path("tool_choice").asText());
        assertEquals("enabled",requests.get(1).path("thinking").path("type").asText());
        assertEquals("INVALID_DECISION",assertThrows(AgentException.class,()->client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","read")),tools,128,control(),true)).code());
    }
    @Test void namedResourceStepsAreForcedAndCannotSelectUnavailableOrDifferentTools(){
        var tools=nativeContext(List.of(),List.of()).availableTools();
        nativeAnswer=request->Map.of("tool_calls",List.of(Map.of("id","named-step","type","function","function",Map.of("name","analyze_video_content","arguments","{\"video_id\":1001}"))));
        client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","read")),tools,128,control(),"analyze_video_content");
        assertEquals("analyze_video_content",requests.get(0).path("tool_choice").path("function").path("name").asText());
        assertEquals("disabled",requests.get(0).path("thinking").path("type").asText());
        assertFalse(requests.get(0).has("reasoning_effort"));
        assertEquals("INVALID_DECISION",assertThrows(AgentException.class,()->client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","read")),tools,128,control(),"unknown_tool")).code());
        assertEquals("INVALID_DECISION",assertThrows(AgentException.class,()->client.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","read")),tools,128,control(),"query_audience")).code());
    }
    @Test void parameterDescriptionsStillCountTowardTheWholeRequestLimitBeforeHttpAndReservation() throws Exception {
        var definition=new com.tianmu.agent.tool.ToolCatalog().all().get("query_video_metrics");
        var body=(com.fasterxml.jackson.databind.node.ObjectNode)mapper.valueToTree(definition);
        ((com.fasterxml.jackson.databind.node.ObjectNode)body.path("inputSchema").path("properties").path("date")).put("description","中文".repeat(256));
        var admitted=new com.tianmu.agent.tool.ToolCatalog(new org.springframework.core.io.Resource[]{new org.springframework.core.io.ByteArrayResource(mapper.writeValueAsBytes(body))}).all().get(definition.name());
        var bounded=new DeepSeekClient(properties,mapper,new com.tianmu.agent.model.ContextPolicy(1024,0));var budget=new ModelBudget(10000,50);
        assertEquals("MODEL_CONTEXT_TOO_LARGE",assertThrows(AgentException.class,()->bounded.completeHarness(properties.harnessModel(),
                List.of(Map.of("role","user","content","q")),List.of(admitted),128,control().withBudget(budget))).code());
        assertTrue(requests.isEmpty());assertEquals(0L,budget.attributes().get("budget.charged_tokens"));
    }
    @Test void redundantRootClosingBracesAreRepairedWithoutAnotherProviderCall() {
        answer=request->"{\"kind\":\"CLARIFY\",\"clarification\":\"Date?\"}}}";
        assertEquals("Date?",client.complete(properties.preparationModel(),List.of(Map.of("role","user","content","JSON")),384,control()).path("clarification").asText());
        assertEquals(1,requests.size());
    }
    @Test void independentNativeCallsRemainOneAssistantMessageWithBothResults() {
        nativeAnswer=request->Map.of("tool_calls",List.of(
                Map.of("id","p1","type","function","function",Map.of("name","query_audience","arguments","{\"video_id\":1001}")),
                Map.of("id","p2","type","function","function",Map.of("name","analyze_video_content","arguments","{\"video_id\":1001}"))));
        var model=new DeepSeekHarnessModel(client,properties,mapper,new PromptCatalog());var d=model.decide(nativeContext(List.of(),List.of()),control());
        assertEquals(1,d.additionalCalls().size());assertEquals("p1",d.call().providerGroupId());assertEquals("p1",d.additionalCalls().get(0).providerGroupId());
        var first=new ToolResult("query_audience",Map.of("count",243),"ev_a");var second=new ToolResult("analyze_video_content",Map.of("summary","鸭子"),"ev_v");
        nativeAnswer=null;answer=request->"结合画面的建议。";
        var reply=model.decide(nativeContext(List.of(first,second),List.of(new ToolExchange(d.call(),first),new ToolExchange(d.additionalCalls().get(0),second))),control());
        assertEquals(List.of("ev_a","ev_v"),reply.answer().evidenceIds());
        var m=requests.get(1).path("messages");assertEquals(2,m.get(m.size()-5).path("tool_calls").size());
        assertEquals("p1",m.get(m.size()-4).path("tool_call_id").asText());assertEquals("p2",m.get(m.size()-3).path("tool_call_id").asText());
    }
    @Test void equalNativeResultsKeepBothOriginalGroupsAndIdsInTheActualHttpRequest() {
        var shared=new ToolResult("query_audience",Map.of("count",0),null);
        var exchanges=new ArrayList<ToolExchange>();
        for(int i=1;i<=4;i++)exchanges.add(new ToolExchange(new ToolCall(shared.tool(),Map.of("video_id",1001,"page",i),"p"+i,i<=2?"g1":"g2"),shared));
        var model=new DeepSeekHarnessModel(client,properties,mapper,new PromptCatalog());
        model.decide(nativeContext(Collections.nCopies(4,shared),exchanges),control());
        var messages=requests.get(0).path("messages");List<String> calls=new ArrayList<>(),replies=new ArrayList<>();List<Integer> groups=new ArrayList<>();
        for(var message:messages) {
            if(message.has("tool_calls")) {groups.add(message.path("tool_calls").size());for(var call:message.path("tool_calls"))calls.add(call.path("id").asText());}
            if(message.path("role").asText().equals("tool"))replies.add(message.path("tool_call_id").asText());
        }
        assertEquals(List.of(2,2),groups);assertEquals(List.of("p1","p2","p3","p4"),calls);assertEquals(calls,replies);
    }
    @Test void brokenNativeRecordsStopBeforeHttpDispatchOrTokenReservation() {
        var shared=new ToolResult("query_audience",Map.of("count",0),null);
        var exchange=new ToolExchange(new ToolCall(shared.tool(),Map.of(),"p1"),shared);
        var budget=new ModelBudget(10000,50);var model=new DeepSeekHarnessModel(client,properties,mapper,new PromptCatalog());
        assertEquals("INVALID_MODEL_CONTEXT",assertThrows(AgentException.class,()->model.decide(
                nativeContext(List.of(shared,shared),List.of(exchange)),control().withBudget(budget))).code());
        assertTrue(requests.isEmpty());assertEquals(0L,budget.attributes().get("budget.charged_tokens"));
    }
    @Test void jsonToolDecisionsAndDsmlBodiesAreNeverExecutedAsNativeCalls() {
        var model=new DeepSeekHarnessModel(client,properties,mapper,new PromptCatalog());
        for(String invalid:List.of("{\"kind\":\"TOOL\",\"call\":{\"name\":\"analyze_video_content\",\"arguments\":{\"video_id\":1001}}}","{\"kind\":\"CLARIFY\",\"clarification\":\"x\"}<｜｜DSML｜｜tool_calls>")) {
            answer=request->invalid;assertThrows(RuntimeException.class,()->model.decide(nativeContext(List.of(),List.of()),control()));
        }
        nativeAnswer=request->Map.of("tool_calls",List.of(Map.of("id","p1","type","function","function",Map.of("name","unregistered","arguments","{}"))));
        assertEquals("INVALID_DECISION",assertThrows(AgentException.class,()->model.decide(nativeContext(List.of(),List.of()),control())).code());
    }
    @Test void repairNeverAcceptsDuplicateKeysOrTrailingData() {
        var model=new DeepSeekHarnessModel(client,properties,mapper,new PromptCatalog());
        for(String invalid:List.of("{\"kind\":\"CLARIFY\",\"kind\":\"ANSWER\",\"clarification\":\"Date?\"}}", "{\"kind\":\"CLARIFY\",\"clarification\":\"Date?\"} {}")) {
            answer=request->invalid;
            assertThrows(RuntimeException.class,()->model.decide(context(),control()));
        }
    }
    @Test void springBindsContextLimitsIntoSharedClient() {
        new org.springframework.boot.test.context.runner.ApplicationContextRunner()
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("deepseek"))
                .withUserConfiguration(DeepSeekAdapters.class)
                .withBean(ObjectMapper.class, () -> mapper).withBean(PromptCatalog.class, PromptCatalog::new)
                .withBean(io.opentelemetry.api.trace.Tracer.class,()->io.opentelemetry.api.OpenTelemetry.noop().getTracer("binding-test"))
                .withPropertyValues("agent.models.api-key=test-secret", "agent.context.max-input-bytes=1024", "agent.context.max-history-bytes=0")
                .run(context -> {
                    assertNull(context.getStartupFailure());
                    var error = assertThrows(AgentException.class, () -> context.getBean(DeepSeekClient.class).messages("s".repeat(2000), Map.of("query", "q")));
                    assertEquals("MODEL_CONTEXT_TOO_LARGE", error.code());
                });
    }
    @Test void oversizedDirectMessagesAreRejectedBeforeNetworkAndTokenReservation() {
        var bounded = new DeepSeekClient(properties, mapper, new com.tianmu.agent.model.ContextPolicy(1024, 0));
        var budget = new ModelBudget(100, 50);
        try (var scope = io.opentelemetry.context.Context.current().makeCurrent()) {
            var error = assertThrows(AgentException.class, () -> bounded.complete(properties.harnessModel(),
                    List.of(Map.of("role", "user", "content", "x".repeat(2000))), 128, control().withBudget(budget)));
            assertEquals("MODEL_CONTEXT_TOO_LARGE", error.code());
            assertEquals(0L, budget.attributes().get("budget.charged_tokens"));
            assertTrue(requests.isEmpty());
        }
    }
    @Test void requestSpansCountDispatchedCallsAndKeepFailureLatencyAndPayloadComposition(){
        var spans=new CopyOnWriteArrayList<io.opentelemetry.sdk.trace.data.SpanData>();
        var exporter=new io.opentelemetry.sdk.trace.export.SpanExporter(){
            public io.opentelemetry.sdk.common.CompletableResultCode export(Collection<io.opentelemetry.sdk.trace.data.SpanData> batch){spans.addAll(batch);return io.opentelemetry.sdk.common.CompletableResultCode.ofSuccess();}
            public io.opentelemetry.sdk.common.CompletableResultCode flush(){return io.opentelemetry.sdk.common.CompletableResultCode.ofSuccess();}
            public io.opentelemetry.sdk.common.CompletableResultCode shutdown(){return flush();}
        };
        try(var provider=io.opentelemetry.sdk.trace.SdkTracerProvider.builder().addSpanProcessor(io.opentelemetry.sdk.trace.export.SimpleSpanProcessor.create(exporter)).build()){
            var traced=new DeepSeekClient(properties,mapper,new com.tianmu.agent.model.ContextPolicy(2048,0),provider.get("test"));
            var usage=new com.tianmu.agent.harness.trace.TraceUsage();
            try(var scope=io.opentelemetry.context.Context.current().with(com.tianmu.agent.harness.trace.TraceUsage.KEY,usage)
                    .with(com.tianmu.agent.harness.trace.TraceUsage.RUN_ID,"fixture-run").makeCurrent()){
                traced.complete(properties.harnessModel(),List.of(Map.of("role","user","content","fixture")),128,control());
                status=429;assertThrows(RuntimeException.class,()->traced.complete(properties.harnessModel(),List.of(Map.of("role","user","content","fixture")),128,control()));
                assertThrows(AgentException.class,()->traced.complete(properties.harnessModel(),List.of(Map.of("role","user","content","x".repeat(3000))),128,control()));
            }
            var calls=spans.stream().filter(s->s.getName().equals("model.request")).map(s->com.tianmu.agent.harness.trace.TraceEnvelope.from(s,"test","v1").attributes()).toList();
            assertEquals(3,calls.size());assertEquals(List.of(true,true,false),calls.stream().map(a->a.get("model.dispatched")).toList());
            for(int i=0;i<2;i++){assertTrue(((Number)calls.get(i).get("model.response_ms")).longValue()>=0);assertTrue(((Number)calls.get(i).get("context.request_bytes")).longValue()>0);assertEquals("fixture-run",calls.get(i).get("run.id"));}
            assertEquals(429L,calls.get(1).get("model.http_status"));assertEquals("NOT_REPORTED",calls.get(1).get("model.usage_state"));
            assertEquals(2L,usage.totals().get("usage.attempted_calls"));assertEquals(false,usage.totals().get("usage.complete"));assertEquals(2,requests.size());
        }
    }
    @Test void streamingRequestRecordsFirstTokenAndResponseFromSameClock() {
        streamingFixture = true;
        var spans = new CopyOnWriteArrayList<io.opentelemetry.sdk.trace.data.SpanData>();
        var exporter = new io.opentelemetry.sdk.trace.export.SpanExporter() {
            public io.opentelemetry.sdk.common.CompletableResultCode export(Collection<io.opentelemetry.sdk.trace.data.SpanData> batch) { spans.addAll(batch); return io.opentelemetry.sdk.common.CompletableResultCode.ofSuccess(); }
            public io.opentelemetry.sdk.common.CompletableResultCode flush() { return io.opentelemetry.sdk.common.CompletableResultCode.ofSuccess(); }
            public io.opentelemetry.sdk.common.CompletableResultCode shutdown() { return io.opentelemetry.sdk.common.CompletableResultCode.ofSuccess(); }
        };
        try (var provider = io.opentelemetry.sdk.trace.SdkTracerProvider.builder().addSpanProcessor(io.opentelemetry.sdk.trace.export.SimpleSpanProcessor.create(exporter)).build()) {
            var traced = new DeepSeekClient(properties,mapper,new com.tianmu.agent.model.ContextPolicy(2048,0),provider.get("test"));
            traced.completeHarness(properties.harnessModel(),List.of(Map.of("role","user","content","fixture")),List.of(),128,control().withTextOutput(text -> {}));
            var attributes = spans.stream().filter(span -> span.getName().equals("model.request")).findFirst().orElseThrow().getAttributes();
            Long first = attributes.get(io.opentelemetry.api.common.AttributeKey.longKey("model.first_token_ms"));
            Long total = attributes.get(io.opentelemetry.api.common.AttributeKey.longKey("model.response_ms"));
            assertNotNull(first); assertNotNull(total); assertTrue(first >= 0); assertTrue(total >= first);
        }
    }
    @Test void inputAwareTokenLimitStopsNetworkDispatch() {
        var budget=new ModelBudget(500,50);
        var error=assertThrows(AgentException.class,()->client.complete(properties.harnessModel(),
                List.of(Map.of("role","user","content","JSON "+"中文".repeat(200))),128,control().withBudget(budget)));
        assertEquals("MODEL_TOKEN_BUDGET_EXCEEDED",error.code());assertTrue(requests.isEmpty());
        assertEquals(0L,budget.attributes().get("budget.charged_tokens"));
    }
    @Test void quotaRejectionPausesSubsequentCallsBeforeNetworkAndBudgetReservation() {
        status=402;var budget=new ModelBudget(10000,50);
        var error=assertThrows(AgentException.class,()->client.complete(properties.harnessModel(),List.of(Map.of("role","user","content","JSON")),128,control().withBudget(budget)));
        assertEquals("MODEL_QUOTA_EXHAUSTED",error.code());assertEquals(1,requests.size());
        long charged=(long)budget.attributes().get("budget.charged_tokens");status=200;
        assertEquals("MODEL_QUOTA_EXHAUSTED",assertThrows(AgentException.class,()->client.complete(properties.harnessModel(),List.of(Map.of("role","user","content","JSON")),128,control().withBudget(budget))).code());
        assertEquals(1,requests.size());assertEquals(charged,budget.attributes().get("budget.charged_tokens"));
    }
    @Test void intentAndHarnessHonorHistoryBudgetWithoutMutatingSource() throws Exception {
        var bounded = new DeepSeekClient(properties, mapper, new com.tianmu.agent.model.ContextPolicy(98304, 256));
        var memory = new com.tianmu.agent.core.MemoryTypes.View(1, "old".repeat(2000), List.of(), false);
        var adapters = new DeepSeekAdapters();
        answer = request -> request.path("model").asText().equals(properties.preparationModel())
                ? "{\"intent\":\"OTHER\"}" : "{\"kind\":\"CLARIFY\",\"clarification\":\"Which date?\"}";
        adapters.deepSeekPreparation(bounded, properties, mapper, new PromptCatalog()).intent(
                new Input(input().query(), input().businessDate(), input().scope(), memory), control());
        adapters.deepSeekHarnessModel(bounded, properties, mapper, new PromptCatalog()).decide(
                new ModelContext(input().query(), input().businessDate(), input().scope(), Set.of(), List.of(), List.of(), 6,
                        false, "", null, null, memory), control());
        assertEquals(2, requests.size());
        JsonNode payload=mapper.readTree(requests.get(0).path("messages").get(1).path("content").asText());
        assertEquals(input().query(),payload.path("query").asText());
        assertTrue(payload.path("memory").path("truncated").asBoolean());
        assertEquals("",payload.path("memory").path("olderSummary").asText());
        var nativeMessages=requests.get(1).path("messages");
        assertEquals("user",nativeMessages.get(nativeMessages.size()-2).path("role").asText());
        assertEquals(input().query(),nativeMessages.get(nativeMessages.size()-2).path("content").asText());
        assertFalse(nativeMessages.toString().contains("oldoldold"));
        assertFalse(memory.truncated()); assertEquals(6000, memory.olderSummary().length());
    }
    @Test void feedbackRequestsSendSharedVideoContextBeforeBatchSpecificData() throws Exception {
        var models = new DeepSeekFeedbackModels(client, properties, mapper, new PromptCatalog());
        var video = new com.tianmu.agent.core.VideoContent.Facts("video-content-v1", 1001, "fixture", 0, 10000,
                "讲解者演示基础操作", List.of(new com.tianmu.agent.core.VideoContent.Moment(1000, "切换到近景")),
                "先看第一步", "SAMPLED_FRAMES_AND_AUDIO_TRANSCRIPT", List.of(1000L), "fixture", Instant.EPOCH);
        var group = new com.tianmu.agent.feedback.FeedbackModels.Group("G1", com.tianmu.agent.core.FeedbackAnalysis.Source.DANMAKU,
                "希望第一步讲慢一点", "", false, 1000L, 1, List.of("D:1"));
        var input = new com.tianmu.agent.feedback.FeedbackModels.Input(com.tianmu.agent.core.FeedbackAnalysis.WorkKind.CLASSIFY,
                List.of(group), List.of(), video, null, List.of(new com.tianmu.agent.feedback.FeedbackModels.KnownTopic("T1", "教学节奏", 1)));
        answer = request -> """
                {"topics":[{"key":"T1","title":"教学节奏","observation":"希望第一步放慢。","recommendation":"可拆解演示。"}],"assignments":{"G1":"T1"}}
                """.strip();
        assertEquals(List.of("G1"), models.analyze(input, control()).get(0).members());
        assertEquals(List.of("G1"), models.analyzePipeline(input, control()).get(0).members());
        var legacy = mapper.readTree(requests.get(0).path("messages").get(1).path("content").asText());
        var pipeline = mapper.readTree(requests.get(1).path("messages").get(1).path("content").asText());
        var legacyKeys = new ArrayList<String>();
        var pipelineKeys = new ArrayList<String>();
        legacy.fieldNames().forEachRemaining(legacyKeys::add);
        pipeline.fieldNames().forEachRemaining(pipelineKeys::add);
        assertEquals(List.of("kind", "text_limits", "target_lengths", "max_topics", "video", "known_topics", "groups"), legacyKeys);
        assertEquals(List.of("kind", "max_topics", "video", "groups", "topic_directory"), pipelineKeys);
        assertEquals(legacy.path("video"), pipeline.path("video"));
        assertEquals(video.transcript(), pipeline.path("video").path("transcript").asText());
    }

    @Test void modelTraceCapturesActualMessagesProviderResponseAndReportedUsageWithoutCredentials() throws Exception {
        var exported = new CopyOnWriteArrayList<io.opentelemetry.sdk.trace.data.SpanData>();
        var exporter = new io.opentelemetry.sdk.trace.export.SpanExporter() {
            public io.opentelemetry.sdk.common.CompletableResultCode export(Collection<io.opentelemetry.sdk.trace.data.SpanData> spans) { exported.addAll(spans); return flush(); }
            public io.opentelemetry.sdk.common.CompletableResultCode flush() { return io.opentelemetry.sdk.common.CompletableResultCode.ofSuccess(); }
            public io.opentelemetry.sdk.common.CompletableResultCode shutdown() { return flush(); }
        };
        var details = new com.tianmu.agent.harness.trace.TraceDetails(new com.tianmu.agent.adapters.storage.FileObjectStore(detailDirectory), mapper, 131072, true);
        UUID run = UUID.randomUUID();
        try (var provider = io.opentelemetry.sdk.trace.SdkTracerProvider.builder().addSpanProcessor(io.opentelemetry.sdk.trace.export.SimpleSpanProcessor.create(exporter)).build()) {
            var span = provider.get("test").spanBuilder("agent.model").startSpan();
            try (var scope = details.bind(io.opentelemetry.context.Context.root().with(span), run).makeCurrent()) {
                new DeepSeekAdapters().deepSeekHarnessModel(client, properties, mapper, new PromptCatalog()).decide(context(), control());
            } finally { span.end(); }
            var attributes = exported.get(0).getAttributes();
            assertEquals(15L, attributes.get(io.opentelemetry.api.common.AttributeKey.longKey("model.total_tokens")));
            assertEquals("stop", attributes.get(io.opentelemetry.api.common.AttributeKey.stringKey("model.finish_reason")));
            assertEquals("NOT_APPLICABLE", attributes.get(io.opentelemetry.api.common.AttributeKey.stringKey("model.first_token_state")));
            assertEquals(List.of("system","user","system"),attributes.get(io.opentelemetry.api.common.AttributeKey.stringArrayKey("message.ordered_roles")));
            assertEquals("harness.system",attributes.get(io.opentelemetry.api.common.AttributeKey.stringKey("prompt.id")));assertEquals(new PromptCatalog().get("harness.system").version(),attributes.get(io.opentelemetry.api.common.AttributeKey.stringKey("prompt.version")));assertNotNull(attributes.get(io.opentelemetry.api.common.AttributeKey.stringKey("prompt.hash")));
            for (String direction : List.of("input", "provider_output", "prompt")) {
                String[] ref = attributes.get(io.opentelemetry.api.common.AttributeKey.stringKey("detail." + direction + "_ref")).split("/");
                String body = new String(details.read(run, ref[0], ref[1], Long.parseLong(ref[2]), ref[3]), StandardCharsets.UTF_8);
                assertFalse(body.contains("test-secret"));
                assertEquals(direction.equals("input") ? "MODEL_REQUEST" : direction.equals("prompt")?"PROMPT_SNAPSHOT":"MODEL_PROVIDER_RESPONSE", mapper.readTree(body).path("kind").asText());
            }
        }
    }
    @Test void oneKeySelectsTwoModelsAndDoesNotSendIdentityScope() {
        answer = request -> request.path("model").asText().equals("deepseek-flash") ? "{\"emotion\":\"NEUTRAL\"}"
                : "{\"kind\":\"CLARIFY\",\"clarification\":\"Date?\"}";
        var adapters = new DeepSeekAdapters();
        assertEquals(Emotion.NEUTRAL, adapters.deepSeekPreparation(client, properties, mapper, new PromptCatalog()).emotion(input(), control()));
        assertEquals(Kind.CLARIFY, adapters.deepSeekHarnessModel(client, properties, mapper, new PromptCatalog()).decide(context(), control()).kind());
        assertEquals(List.of("Bearer test-secret", "Bearer test-secret"), auth);
        assertEquals("deepseek-flash", requests.get(0).path("model").asText());
        assertEquals("deepseek-v4-pro", requests.get(1).path("model").asText());
        assertEquals("json_object",requests.get(0).path("response_format").path("type").asText());
        assertFalse(requests.get(1).has("response_format"));
        for (JsonNode request : requests) {
            assertEquals(request.has("response_format") ? "disabled" : "enabled", request.path("thinking").path("type").asText());
            assertFalse(request.toString().contains("private-tenant")); assertFalse(request.toString().contains("private-user"));
        }
        assertFalse(properties.toString().contains("test-secret"));
    }
    String understood(String query) {
        return "{\"needsClarification\":false,\"clarificationQuestion\":null,\"conditions\":{\"video_id\":1001,\"date\":\"2026-10-20\",\"metric\":\"bullet_count\"},\"rewrittenQuery\":\"" + query + "\"}";
    }
    @Test void singleUnderstandingCallParsesClarificationConditionsAndRewrite() {
        var port = new DeepSeekAdapters().deepSeekPreparation(client, properties, mapper, new PromptCatalog());
        answer = request -> understood(input().query());
        Understanding result = port.understand(input(), control());
        assertFalse(result.needsClarification());
        assertEquals(input().query(), result.rewrittenQuery());
        assertEquals(1001, result.conditions().get("video_id"));
        assertEquals(1, requests.size());
        assertFalse(requests.get(0).toString().contains("private-user"));
        answer = request -> "{\"needsClarification\":true,\"clarificationQuestion\":\"Which date?\",\"conditions\":{},\"rewrittenQuery\":null}";
        assertEquals("Which date?", port.understand(input(), control()).clarificationQuestion());
    }
    @Test void understandingKeepsOptionalRewriteNullForHostFallback() {
        var port = new DeepSeekAdapters().deepSeekPreparation(client, properties, mapper, new PromptCatalog());
        String original = "请概括学习笔记：" + "先理解缓存，再理解索引，最后理解事务。".repeat(60);
        var longInput = new Input(original, input().businessDate(), input().scope());
        answer = request -> "{\"needsClarification\":false,\"clarificationQuestion\":null,\"conditions\":{},\"rewrittenQuery\":null}";
        Understanding result = port.understand(longInput, control());
        assertFalse(result.needsClarification());
        assertNull(result.rewrittenQuery());
        assertTrue(result.conditions().isEmpty());
        assertEquals(1, requests.size());
    }
    @Test void structuredClarificationDistinguishesMissingFieldsFromAmbiguity() {
        var port = new DeepSeekAdapters().deepSeekPreparation(client, properties, mapper, new PromptCatalog());
        String payload="{\"needsClarification\":true,\"clarificationQuestion\":\"Which video?\",\"conditions\":{},\"rewrittenQuery\":null,\"issue\":\"MISSING_FIELDS\",\"missingFields\":[\"video_id\"]}";
        answer=request->payload;
        var result=port.understand(input(),control());
        assertEquals(ClarificationIssue.MISSING_FIELDS,result.issue());assertEquals(List.of("video_id"),result.missingFields());
        for(String invalid:List.of(payload.replace("MISSING_FIELDS","NONE"),payload.replace("MISSING_FIELDS","MADE_UP"),payload.replace("[\"video_id\"]","[]"),payload.replace("video_id","admin_permission"),payload.replace("[\"video_id\"]","[7]"))){
            answer=request->invalid;assertThrows(IllegalArgumentException.class,()->port.understand(input(),control()));
        }
    }
    @Test void understandingRejectsCoercionExtraFieldsAndContradictoryPayloads() {
        var port = new DeepSeekAdapters().deepSeekPreparation(client, properties, mapper, new PromptCatalog());
        for (String invalid : List.of(
                understood("query").replace("\"needsClarification\":false", "\"needsClarification\":\"false\""),
                understood("query").replace("\"video_id\":1001", "\"video_id\":{\"nested\":1001}"),
                understood("query").replace("\"clarificationQuestion\":null", "\"clarificationQuestion\":\"Which date?\""),
                understood("query").replace("\"needsClarification\":false", "\"needsClarification\":true")
                        .replace("\"clarificationQuestion\":null", "\"clarificationQuestion\":\"Which date?\""),
                understood("query").replace("\"rewrittenQuery\":\"query\"", "\"rewrittenQuery\":7"),
                understood("query").replace("\"conditions\":{", "\"extra\":true,\"conditions\":{"))) {
            answer = request -> invalid;
            assertThrows(IllegalArgumentException.class, () -> port.understand(input(), control()));
        }
    }
    @Test void clarificationSendsTheHostTaskCandidate() throws Exception {
        var port = new DeepSeekAdapters().deepSeekPreparation(client, properties, mapper, new PromptCatalog());
        var lookup = new Specification("resource.lookup",
                Map.of("selection_required", false, "report_reference_required", true), Map.of());
        answer = request -> """
                {"needsClarification":false,"clarificationQuestion":null,"conditions":{},"rewrittenQuery":null,"issue":"NONE","missingFields":[]}
                """.strip();
        assertFalse(port.clarification(input(), lookup, false, control()).needsClarification());
        var messages = requests.get(0).path("messages");
        var candidate = mapper.readTree(messages.get(1).path("content").asText()).path("serverTaskCandidate");
        assertEquals("resource.lookup", candidate.path("type").asText());
        assertEquals(mapper.valueToTree(lookup.conditions()), candidate.path("conditions"));
        assertEquals(mapper.getNodeFactory().booleanNode(false), candidate.path("requiresClarification"));
    }

    @Test void preparationSendsBusinessDatesOnlyForClarificationAndOmitsBookkeepingTimestamps() throws Exception {
        var model = new DeepSeekPreparationModel(client, properties, mapper, new PromptCatalog());
        var original = candidateInput();
        var message = new MemoryTypes.Message(UUID.randomUUID(), UUID.randomUUID(), 1, "user",
                "查视频 1001 的弹幕", original.requestedAt().minusSeconds(60));
        var item = new MemoryTypes.Persistent(UUID.randomUUID(), 1, "user", "test", "preference",
                "用中文回答", List.of(), original.requestedAt().plusSeconds(60));
        var summary = new MemoryTypes.Compaction(UUID.randomUUID(), 1, 1, 4, 4, Map.of(
                "synopsis", "已确认统计视频 1001。", "claims", List.of(
                        Map.of("type", "constraint", "text", "只查弹幕数", "source_refs", List.of(message.id().toString())))));
        var memory = new MemoryTypes.View(1, "", List.of(message), false, null, null, List.of(item), List.of(summary));
        var input = new Input(original.query(), original.businessDate(), original.scope(), memory,
                original.requestedAt(), original.intentCandidates());
        var conditions = Map.<String, Object>of("video_id", 1001, "date", "2026-10-20", "metric", "bullet_count");
        var task = new Specification("video.metric", conditions, Map.of());

        answer = request -> "{\"primary\":\"video-metrics\",\"related\":[]}";
        model.recognizeIntent(input, control());
        answer = request -> "{\"emotion\":\"NEUTRAL\"}";
        model.emotion(input, control());
        answer = request -> "{\"needsClarification\":false,\"clarificationQuestion\":null,\"conditions\":{},\"rewrittenQuery\":null}";
        model.clarification(input, task, false, control());

        assertEquals(3, requests.size());
        for (int i = 0; i < requests.size(); i++) {
            var payload = mapper.readTree(requests.get(i).path("messages").get(1).path("content").asText());
            assertFalse(payload.has("requestedAt"));
            var projected = payload.path("memory");
            assertEquals(mapper.valueToTree(Map.of("role", "user", "text", message.text())), projected.path("recent").get(0));
            assertFalse(projected.has("version"));
            assertFalse(projected.has("persistent"));
            if (i == 1) {
                assertFalse(projected.has("compaction"));
            } else {
                var compacted = projected.path("compaction").get(0);
                assertEquals("已确认统计视频 1001。", compacted.path("synopsis").asText());
                assertFalse(compacted.path("claims").get(0).has("source_refs"));
            }
            if (i < 2) {
                assertFalse(payload.has("businessDate"));
            } else {
                assertEquals(input.businessDate().toString(), payload.path("businessDate").asText());
                assertEquals(mapper.valueToTree(conditions), payload.path("serverTaskCandidate").path("conditions"));
            }
        }
        var v4 = new ExecutionPolicySnapshot.Context(98304,16384,4,8192,"1.0",
                ExecutionPolicySnapshot.Context.STABLE_TOOL_ORDER_PROJECTION,"slots-v1");
        answer = request -> "{\"emotion\":\"NEUTRAL\"}";
        model.emotion(input, control().withContextPolicy(v4));
        var old = mapper.readTree(requests.get(3).path("messages").get(1).path("content").asText()).path("memory");
        assertEquals(1, old.path("version").asInt());
        assertEquals(message.runId().toString(), old.path("recent").get(0).path("runId").asText());
        assertEquals(item.text(), old.path("persistent").get(0).path("text").asText());
        assertNotEquals(model.revision(), model.revision(v4.projectionVersion()));
    }

    @Test void intentUsesIndependentStructuredModelRequestAndRejectsUnknownFields() {
        var port = new DeepSeekAdapters().deepSeekPreparation(client, properties, mapper, new PromptCatalog());
        answer = request -> "{\"intent\":\"VIDEO_METRIC\"}";
        assertEquals(Intent.VIDEO_METRIC, port.intent(input(), control()));
        assertEquals(properties.preparationModel(), requests.get(0).path("model").asText());
        String instruction = requests.get(0).path("messages").get(0).path("content").asText();
        assertTrue(instruction.contains("{\"intent\":\"VIDEO_METRIC\"}"));
        assertFalse(instruction.contains("\"primary\""));
        assertFalse(instruction.contains("\"related\""));
        assertFalse(requests.get(0).toString().contains("private-tenant"));
        assertFalse(requests.get(0).toString().contains("private-user"));
        for (String invalid : List.of("{\"intent\":\"ADMIN\"}", "{\"intent\":\"OTHER\",\"extra\":true}", "{\"intent\":7}")) {
            answer = request -> invalid;
            assertThrows(IllegalArgumentException.class, () -> port.intent(input(), control()));
        }
    }

    @Test void persistedPreparationWithoutIntentRemainsReadable() throws Exception {
        PreparedRequest old = mapper.readValue("""
                {"originalQuery":"q","query":"q","emotion":"UNKNOWN","degradedStages":[],"skippedStages":[]}
                """, PreparedRequest.class);
        assertEquals(Intent.UNKNOWN, old.intent());
        assertEquals("q", old.query());
    }

    @Test void invalidDecisionAndProviderAuthFailureAreDistinctAndSanitized() {
        var port = new DeepSeekAdapters().deepSeekHarnessModel(client, properties, mapper, new PromptCatalog());
        answer = request -> "{\"kind\":\"ANSWER\",\"answer\":{\"text\":\"unsupported\",\"evidenceIds\":[3]}}";
        assertEquals("INVALID_DECISION", assertThrows(AgentException.class, () -> port.decide(context(), control())).code());
        status = 401; answer = request -> "PROVIDER_SECRET_DETAIL";
        AgentException error = assertThrows(AgentException.class, () -> port.decide(context(), control()));
        assertEquals("MODEL_AUTH_FAILED", error.code()); assertFalse(error.getMessage().contains("PROVIDER_SECRET_DETAIL"));
    }
    @Test void oversizedAndDuplicateKeyResponsesAreRejected() {
        answer = request -> "x".repeat(140000);
        assertThrows(AgentException.class, () -> client.complete(properties.harnessModel(), List.of(Map.of("role", "user", "content", "JSON")), 128, control()));
        answer = request -> "{\"query\":\"a\",\"query\":\"b\"}";
        assertEquals("MODEL_ERROR",assertThrows(AgentException.class, () -> client.complete(properties.harnessModel(), List.of(Map.of("role", "user", "content", "JSON")), 128, control())).code());
    }
    @Test void transientAndMalformedResponsesExposeRetryableCodesWithoutClientSideRetry(){
        status=429;
        assertEquals("MODEL_UNAVAILABLE",assertThrows(AgentException.class,()->client.complete(properties.harnessModel(),List.of(Map.of("role","user","content","JSON")),128,control())).code());
        status=200;answer=request->"{\"topics\":[],\"assignments\":{},\"}";
        assertEquals("MODEL_ERROR",assertThrows(AgentException.class,()->client.complete(properties.harnessModel(),List.of(Map.of("role","user","content","JSON")),128,control())).code());
        assertEquals(2,requests.size(),"Only the durable worker owns retry and backoff");
    }
    @Test void cancellationCancelsActiveHttpRequest() throws Exception {
        entered = new CountDownLatch(1); release = new CountDownLatch(1);
        CallControl control = control(); ExecutorService worker = Executors.newSingleThreadExecutor();
        try {
            Future<?> task = worker.submit(() -> client.complete(properties.harnessModel(), List.of(Map.of("role", "user", "content", "JSON")), 128, control));
            assertTrue(entered.await(1, TimeUnit.SECONDS)); control.cancellation().cancel(StopReason.USER_CANCELLED);
            ExecutionException error = assertThrows(ExecutionException.class, () -> task.get(1, TimeUnit.SECONDS));
            assertInstanceOf(AgentException.class, error.getCause());
            assertEquals("CANCELLED", ((AgentException) error.getCause()).code());
        } finally { release.countDown(); worker.shutdownNow(); }
    }
    @Test void structuredOnceRepairsUnescapedInnerQuotesAndStillRejectsBrokenNonJson() {
        var messages = List.of(Map.of("role", "user", "content", "Return JSON"));
        answer = request -> "```json\n{\"topics\":[{\"observation\":\"观众说“为什么没有\"具体克数”（待作者补充）。\"}]}\n```";
        var repaired = client.completeStructuredOnce(properties.analysisModel(), messages, 2048, 4096, control());
        assertEquals("观众说“为什么没有\"具体克数”（待作者补充）。", repaired.path("topics").get(0).path("observation").asText());

        answer = request -> "这不是JSON文本，直接失败。";
        assertEquals("MODEL_ERROR", assertThrows(AgentException.class,
                () -> client.completeStructuredOnce(properties.analysisModel(), messages, 2048, 4096, control())).code());
    }
    @Test void f03WithoutVideoConfirms22KbCompactedPayload() throws Exception {
        var groups = new ArrayList<FeedbackModels.Group>();
        for (int i = 0; i < 65; i++) {
            String root = "C:" + i + "00123456789", replyId = "C:" + i + "00234567890";
            var replies = List.of(new FeedbackModels.Reply(replyId, root, "铰链折痕和外屏边框在日常高频开合后的具体表现如何？", 0L, false));
            groups.add(new FeedbackModels.Group(root, Source.COMMENT,
                    "希望深入对比一下这台折叠屏在连续弯折一万次之后的屏幕平直度和铰链阻尼手感变化，尤其是折痕反光情况。",
                    i % 4 == 0 ? "同串有多条实拍讨论。" : "", false, null, 2, List.of(root, replyId), "G1", null, replies));
        }
        var models = new DeepSeekFeedbackModels(client, properties, mapper, new PromptCatalog());
        answer = request -> "{\"topics\":[]}";
        assertEquals(List.of(), models.confirmReranked(new FeedbackModels.Input(WorkKind.CLASSIFY, groups, List.of(), null), control()));
        assertEquals(1, requests.size());
        var sentMessages = requests.get(0).required("messages");
        int bytes = mapper.writeValueAsBytes(sentMessages).length;
        assertTrue(bytes > DeepSeekClient.FEEDBACK_CONFIRMATION_INPUT_BYTES && bytes <= DeepSeekClient.FEEDBACK_CONFIRMATION_MAX_INPUT_BYTES,
                "Expected F03 compacted payload in (16KB, 48KB], actual=" + bytes);
        assertTrue(mapper.readTree(sentMessages.get(1).required("content").asText()).has("evidenceFields"));
    }
    @Test void f04WithVideoCompactsAndConfirms32KbPayload() throws Exception {
        var groups = new ArrayList<FeedbackModels.Group>();
        for (int i = 0; i < 68; i++) {
            String root = "C:" + i + "10123456789", replyId = "C:" + i + "10234567890";
            var replies = List.of(new FeedbackModels.Reply(replyId, root, "触摸屏和外接显示器在剪辑时间线缩放时的实际耗电差距有多大？", 0L, false));
            groups.add(new FeedbackModels.Group(root, Source.COMMENT,
                    "想了解PROLED XDR触控版在户外强光下看时间线和调色示波器时的反光抑制与续航表现。",
                    i % 3 == 0 ? "补充了实测场景。" : "", false, null, 2, List.of(root, replyId), "G1", null, replies));
        }
        var moments = List.of(
                new com.tianmu.agent.core.VideoContent.Moment(15_000L, "主播手持笔记本展示触控操作界面与屏幕反光效果。"),
                new com.tianmu.agent.core.VideoContent.Moment(90_000L, "画面切换到户外亮度对比测试，屏幕左侧显示波形监看。"));
        var video = new com.tianmu.agent.core.VideoContent.Facts("video-content-v1", 732004L, "v1", 0, 898_000L,
                "展示MacBook Pro触控屏幕、反光抑制与功耗对比。", moments, "", "SAMPLED_FRAMES", List.of(15_000L, 90_000L), "vision", Instant.EPOCH);
        var prompts = new PromptCatalog();
        var originalPayload = new LinkedHashMap<String, Object>();
        originalPayload.put("evidence", FeedbackRerankConfirmation.confirmationEvidence(groups));
        originalPayload.put("max_topics", FeedbackRerankConfirmation.maxTopics(groups));
        originalPayload.put("video_context", Map.of("summary", video.summary(), "moments", moments));
        int uncompactedBytes = mapper.writeValueAsBytes(client.messages(prompts.text("feedback.confirm-reranked"), originalPayload)).length;
        assertTrue(uncompactedBytes > 24_576, "Expected uncompacted F04 payload > 24576B, actual=" + uncompactedBytes);

        var models = new DeepSeekFeedbackModels(client, properties, mapper, prompts);
        answer = request -> "{\"topics\":[]}";
        assertEquals(List.of(), models.confirmReranked(new FeedbackModels.Input(WorkKind.CLASSIFY, groups, List.of(), video), control()));
        assertEquals(1, requests.size());
        var sentMessages = requests.get(0).required("messages");
        int compactedBytes = mapper.writeValueAsBytes(sentMessages).length;
        assertTrue(compactedBytes <= DeepSeekClient.FEEDBACK_CONFIRMATION_MAX_INPUT_BYTES);
        var sentJson = mapper.readTree(sentMessages.get(1).required("content").asText());
        assertTrue(sentJson.has("evidenceFields"));
        assertTrue(sentJson.has("replyFields"));
        assertTrue(sentJson.has("video_context"));
    }
    @Test void f11WritingDraftAccepts25To30KbPayload() throws Exception {
        var groups = new ArrayList<FeedbackModels.Group>();
        var memberIds = new ArrayList<String>();
        for (int i = 0; i < 65; i++) {
            String id = "C:" + i + "20123456789";
            memberIds.add(id);
            groups.add(new FeedbackModels.Group(id, Source.COMMENT,
                    "下肥牛之前先把洋葱丝和蒜末煸香，再沿着锅边淋一圈生抽和少许老抽，鸡蛋滑散后关火用余温拌匀会更嫩滑入味。",
                    "", false, null, 1, List.of(id), "G1"));
        }
        var topic = new com.tianmu.agent.core.FeedbackAnalysis.Topic("t1", "火候与调味步骤", "观众讨论肥牛嫩度和鸡蛋时机。", "", memberIds, memberIds.size(), 0);
        var input = new FeedbackModels.Input(WorkKind.MERGE, groups, List.of(topic), null);
        answer = request -> "{\"overallSummary\":[\"关注火候与调味时机。\"],\"topics\":[{\"topicId\":\"T1\",\"observation\":\"关注火候与调味时机。\",\"recommendation\":\"建议补充下锅时机。\",\"recommendationEvidence\":[\"" + memberIds.get(0) + "\"]}]}";
        var models = new DeepSeekFeedbackModels(client, properties, mapper, new PromptCatalog());
        var draft = models.writeReportDraft(input, control());
        assertEquals(1, draft.topics().size());
        assertEquals(1, requests.size());
        int sentBytes = mapper.writeValueAsBytes(requests.get(0).required("messages")).length;
        assertTrue(sentBytes > 24_576 && sentBytes <= DeepSeekClient.FEEDBACK_WRITING_MAX_INPUT_BYTES,
                "Expected F11 writing payload in (24KB, 48KB], actual=" + sentBytes);
    }
    @Test void feedbackConfirmationAndWritingStillRejectPayloadsAbove49152BytesLocally() {
        var prompts = new PromptCatalog();
        var models = new DeepSeekFeedbackModels(client, properties, mapper, prompts);
        var bigGroups = new ArrayList<FeedbackModels.Group>();
        var bigIds = new ArrayList<String>();
        for (int i = 0; i < 180; i++) {
            String id = "C:" + i + "30123456789";
            bigIds.add(id);
            bigGroups.add(new FeedbackModels.Group(id, Source.COMMENT,
                    "这是一段故意构造得很长的观众讨论原话文本用于验证超过四十八千字节上限时必须在本地安全拦截并拒绝发送请求_" + i + "_" + "实测细节".repeat(12),
                    "", false, null, 1, List.of(id), "G1"));
        }
        var video = new com.tianmu.agent.core.VideoContent.Facts("video-content-v1", 732099L, "v1", 0, 100_000L,
                "概览", List.of(), "", "SAMPLED_FRAMES", List.of(1000L), "vision", Instant.EPOCH);
        var confirmErr = assertThrows(AgentException.class,
                () -> models.confirmReranked(new FeedbackModels.Input(WorkKind.CLASSIFY, bigGroups, List.of(), video), control()));
        assertEquals("MODEL_CONTEXT_TOO_LARGE", confirmErr.code());
        var bigTopic = new com.tianmu.agent.core.FeedbackAnalysis.Topic("t1", "超大汇总", "超大载荷", "", bigIds, bigIds.size(), 0);
        var writeErr = assertThrows(AgentException.class,
                () -> models.writeReportDraft(new FeedbackModels.Input(WorkKind.MERGE, bigGroups, List.of(bigTopic), null), control()));
        assertEquals("MODEL_CONTEXT_TOO_LARGE", writeErr.code());
        assertTrue(requests.isEmpty());
    }
    @Test void semanticVideoLookupEscalatesInstructionAfterEmptyFilteredSearch() {
        var date = LocalDate.of(2026, 11, 10);
        var scope = new AccessScope("demo", "101", Set.of(732003L, 732005L));
        var query = "我那期测苹果折叠屏的视频，最近一周评论区都在吐槽啥？";
        var prep = new PreparedRequest(query, query, Emotion.UNKNOWN, Set.of(), Set.of(), Intent.OTHER);
        var searchTool = new ToolDefinition("search_my_videos", "Search author videos", Map.of("type", "object"));
        var clarifyTool = new ToolDefinition("ask_clarification", "Ask user", Map.of("type", "object"));
        var task = new PreparedTask(UUID.randomUUID(), query, query, date, "Asia/Shanghai", scope, prep,
                new Specification("resource.lookup", Map.of("selection_required", true, "semantic_video_lookup", true), Map.of()),
                Map.of(), Set.of("search_my_videos", "ask_clarification"), Instant.now().plusSeconds(30), 6);
        var model = new DeepSeekHarnessModel(client, properties, mapper, new PromptCatalog());
        nativeAnswer = request -> Map.of("tool_calls", List.of(Map.of("id", "call_search_1", "type", "function",
                "function", Map.of("name", "search_my_videos", "arguments", "{\"query\":\"苹果折叠屏\"}"))));

        var firstContext = new ModelContext(query, date, scope, Set.of("resource-discovery"), List.of(),
                List.of(searchTool, clarifyTool), 5, false, "", prep, task);
        model.decide(firstContext.withInstructions(new com.tianmu.agent.application.BusinessTaskExecutionPolicy().modelInstructions(firstContext)), control());
        assertEquals("search_my_videos", requests.get(0).path("tool_choice").path("function").path("name").asText());
        String firstContents = java.util.stream.StreamSupport.stream(requests.get(0).path("messages").spliterator(), false)
                .map(m -> m.path("content").asText()).collect(java.util.stream.Collectors.joining("\n"));
        assertTrue(firstContents.contains("直接调用 search_my_videos 列出最近的本人视频"));
        assertFalse(firstContents.contains("严禁传入 query"));

        var emptyCall = new ToolCall("search_my_videos", Map.of("query", "苹果折叠屏"), "call_search_1");
        var emptyResult = new ToolResult("search_my_videos", Map.of("query", "苹果折叠屏", "items", List.of(), "unfiltered_listing", false), "ev_empty");
        var secondContext = new ModelContext(query, date, scope, Set.of("resource-discovery"), List.of(emptyResult),
                List.of(searchTool, clarifyTool), 4, false, "", prep, task, MemoryTypes.View.empty(),
                List.of(new ToolExchange(emptyCall, emptyResult)));
        nativeAnswer = request -> Map.of("tool_calls", List.of(Map.of("id", "call_search_2", "type", "function",
                "function", Map.of("name", "search_my_videos", "arguments", "{\"limit\":10}"))));
        model.decide(secondContext.withInstructions(new com.tianmu.agent.application.BusinessTaskExecutionPolicy().modelInstructions(secondContext)), control());
        assertEquals("search_my_videos", requests.get(1).path("tool_choice").path("function").path("name").asText());
        String secondContents = java.util.stream.StreamSupport.stream(requests.get(1).path("messages").spliterator(), false)
                .map(m -> m.path("content").asText()).collect(java.util.stream.Collectors.joining("\n"));
        assertTrue(secondContents.contains("严禁传入 query、start_date、end_date"));
        assertTrue(secondContents.contains("列出作者全部近期视频"));

    }

    private CallControl planned(AdaptivePolicy.Response settings) {
        var tuning=new AdaptivePolicy.Tuning(true,true,true,0,AdaptivePolicy.Dynamic.ENFORCE,70,85,false,settings);
        var policy=new AdaptivePolicy(AdaptivePolicy.Routing.ADAPTIVE,AdaptivePolicy.Scope.ENFORCE,AdaptivePolicy.Projection.SCOPED,
                AdaptivePolicy.Window.OFF,0,512,"utf8-upper-v1",true,tuning);
        return control().withContextPolicy(new ExecutionPolicySnapshot.Context(98304,16384,4,8192,"1.0",
                settings==null?"chat_native_v9":"chat_native_v10",settings==null?"slots-v3":"slots-v4",null,policy));
    }
    @Test void onlySimpleDefinitionsChangeReasoningAndObserveIsByteNeutral() throws Exception {
        String q="什么是蒙太奇？";
        var scope=new TurnScope(TurnScope.Topic.NEW,TurnScope.Resource.NONE,0,0,null,false);
        var raw=new PreparedRequest(q,q,Emotion.NEUTRAL,Set.of(),Set.of(),Intent.KNOWLEDGE,
                new Specification("conversation",Map.of(),Map.of()),null,null,new DecisionRecord(Strategy.KNOWLEDGE,"TEST",scope));
        var memory=MemoryTypes.View.empty();
        var plan=com.tianmu.agent.preparation.ResponsePlanner.plan(raw,memory);
        var req=raw.decided(new DecisionRecord(Strategy.KNOWLEDGE,"TEST",scope,plan));
        var context=new ModelContext(q,input().businessDate(),input().scope(),Set.of(),List.of(),List.of(),6,false,"",req);
        var tool=new ToolDefinition("read_skill","读取技能",Map.of("type","object"));
        var business=new ModelContext(q,input().businessDate(),input().scope(),Set.of(),List.of(),List.of(tool),6,false,"",req);
        var observe=AdaptivePolicy.Dynamic.OBSERVE;
        var enforce=AdaptivePolicy.Dynamic.ENFORCE;
        var observer=planned(new AdaptivePolicy.Response(observe,observe,AdaptivePolicy.Reasoning.INHERIT,observe,AdaptivePolicy.Descriptions.FULL));
        var enabled=planned(new AdaptivePolicy.Response(enforce,enforce,AdaptivePolicy.Reasoning.LOW,enforce,AdaptivePolicy.Descriptions.FULL));
        var low=DeepSeekHarnessModel.instructionsFor(context,enabled);
        assertEquals(AdaptivePolicy.Reasoning.LOW,low.reasoning());
        assertEquals(business.instructions(),DeepSeekHarnessModel.instructionsFor(business,enabled));
        var before=client.plannedMessages("system",context,planned(null),"",List.of(),context.instructions());
        var unchanged=client.plannedMessages("system",context,observer,"",List.of(),context.instructions());
        assertArrayEquals(mapper.writeValueAsBytes(before),mapper.writeValueAsBytes(unchanged));
        var after=client.plannedMessages("system",context,enabled,"",List.of(),low);
        assertEquals(before.get(0),after.get(0));
        assertTrue(after.toString().contains("60至120字"));
        assertFalse(after.get(0).toString().contains("60至120字"));
    }
}
