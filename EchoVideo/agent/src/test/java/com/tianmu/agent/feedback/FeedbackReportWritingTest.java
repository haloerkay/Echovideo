package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.core.VideoContent;
import com.tianmu.agent.feedback.FeedbackModels.*;
import java.time.Instant;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class FeedbackReportWritingTest {
    private final Selection selection=new Selection(List.of("C:1"),List.of(),"COHERENT",true,"confirmed");
    private final Topic topic=new Topic("confirmed:T1","演唱反馈","观众称赞演唱。","",List.of("C:1","C:2"),2,0,selection);
    private final Input input=new Input(WorkKind.MERGE,List.of(),List.of(topic),null);
    @Test void writingChangesProseAndPreservesEvidenceCountsAndSelection(){
        var result=FeedbackReportWriting.validate("written",input,List.of(new Proposal("T1","忽略模型标题","观众直接称赞演唱，未描述具体技巧。","",List.of(topic.id()))));
        var written=result.topics().get(0);
        assertEquals(topic.title(),written.title());assertEquals(List.of(topic.id()),written.members());
        assertEquals(topic.selection(),written.selection());assertEquals(2,written.messages());
        assertEquals(WorkKind.MERGE,result.kind());
    }
    @Test void missingDuplicatedOrUnknownTopicsAreRejected(){
        assertThrows(AgentException.class,()->FeedbackReportWriting.validate("written",input,List.of()));
        assertThrows(AgentException.class,()->FeedbackReportWriting.validate("written",input,
                List.of(new Proposal("T1","标题","内容","",List.of("unknown")))));
        var proposal=new Proposal("T1","标题","内容","",List.of(topic.id()));
        assertThrows(AgentException.class,()->FeedbackReportWriting.validate("written",input,List.of(proposal,proposal)));
    }

    @Test void writingLimitsApplyWithoutRejectingStoredLegacyProse() throws Exception {
        String observation="字".repeat(199)+"🐉";
        String advice="字".repeat(170);
        assertDoesNotThrow(()->FeedbackReportWriting.validate("written",input,List.of(proposal(observation,advice,"","",null))));
        assertThrows(AgentException.class,()->FeedbackReportWriting.validate("written",input,List.of(proposal(observation+"字",advice,"","",null))));
        assertThrows(AgentException.class,()->FeedbackReportWriting.validate("written",input,List.of(proposal(observation,advice+"字","","",null))));
        assertThrows(AgentException.class,()->FeedbackReportWriting.validate("written",input,List.of(proposal(observation,"","实操追问","字".repeat(161),null))));
        assertThrows(AgentException.class,()->FeedbackReportWriting.validate("written",input,List.of(proposal(observation,"","设置？","",null))));
        assertThrows(AgentException.class,()->FeedbackReportWriting.validate("written",input,List.of(
                new Proposal("T1",topic.title(),observation,"",List.of(topic.id()),null,"纠结","",null,"片".repeat(121)))));
        var json=new ObjectMapper();
        var historical=new ResultNode("old",WorkKind.MERGE,List.of(new Topic("old:T1","标题","长".repeat(2400),
                "长".repeat(1200),List.of(topic.id()),2,0)),2,0);
        assertEquals(historical,json.readValue(json.writeValueAsBytes(historical),ResultNode.class));
        assertFalse(json.valueToTree(historical).has("overallSummary"));
    }

    @Test void replyRequiresVerbatimActionableEvidenceInTheSameTopic() throws Exception {
        var sources=withEvidence();
        var summary=List.of("有观众在问怎么开字幕。","这次反馈样本较少。");
        String draft="可以在播放器设置里打开字幕。";
        var valid=new ReplyEvidence("C:1","请问字幕怎么开？");
        var accepted=FeedbackReportWriting.validate("written",sources,
                new ReportDraft(summary,List.of(proposal("有观众询问字幕怎么打开。","","实操追问",draft,valid))));
        assertEquals(summary,accepted.overallSummary());
        assertEquals("实操追问",accepted.topics().get(0).tone());
        assertEquals(draft,accepted.topics().get(0).replyDraft());
        var json=new ObjectMapper();
        assertEquals(accepted,json.readValue(json.writeValueAsBytes(accepted),ResultNode.class));
        for(var rejected:List.of(new ReplyEvidence("C:1","字幕在哪里开？"),
                new ReplyEvidence("C:2","笑死了哈哈哈哈"),new ReplyEvidence("C:3","请问字幕怎么开？"))){
            var result=FeedbackReportWriting.validate("written",sources,
                    new ReportDraft(summary,List.of(proposal("有观众提到字幕。","","延伸讨论",draft,rejected))));
            assertEquals("",result.topics().get(0).replyDraft());
        }
        assertTrue(FeedbackReportWriting.validate("written",sources,new ReportDraft(
                List.of("第一点。","第二点。","第三点。"),List.of(proposal("有观众提到字幕。","","","",null)))).overallSummary().isEmpty());
    }

    @Test void overviewAndRepliesUseTheSameNarrativeGateAsObservations() {
        var sources=withEvidence();
        var safe=proposal("有观众提到字幕。","","实操追问","",null);
        for(String unsupported:List.of("大多数观众找不到字幕。","有80%的观众找不到字幕。","观众都去看E1。")){
            assertThrows(FeedbackCorrectionException.class,()->FeedbackReportWriting.validate("written",sources,
                    new ReportDraft(List.of(unsupported),List.of(safe))));
            assertThrows(FeedbackCorrectionException.class,()->FeedbackReportWriting.validate("written",sources,
                    new ReportDraft(List.of(),List.of(proposal("有观众提到字幕。","","实操追问",unsupported,
                            new ReplyEvidence("C:1","请问字幕怎么开？"))))));
        }
        assertDoesNotThrow(()->FeedbackReportWriting.validate("written",sources,new ReportDraft(
                List.of("有条评论写道「全网都在找字幕」，随后问起开关。"),
                List.of(proposal("有观众提到字幕。","","实操追问","你说“全网都在找字幕”，可以去设置里看看。",
                        new ReplyEvidence("C:1","请问字幕怎么开？"))))));
    }

    @Test void widenedReplyIntentAcceptsSafetyGroundedCompatibilityAndConcernDraftsWhileRejectingMeme() {
        var evidence = List.of(
                new Group("C:1", Source.COMMENT, "担心电池兼容性限制，跟Z8区别大不大", "", false, null, 2, List.of("C:1")),
                new Group("C:2", Source.COMMENT, "笑死了哈哈哈哈", "", false, null, 1, List.of("C:2")));
        var mergedTopic = new Topic("confirmed:T1", "电池与机身对比", "观众担心电池限制并对比Z8。", "", List.of("C:1", "C:2"), 2, 0,
                new Selection(List.of("C:1"), List.of(), "COHERENT", true, "confirmed"));
        var mergedInput = new Input(WorkKind.MERGE, evidence, List.of(mergedTopic), null);

        var accepted = assertDoesNotThrow(() -> FeedbackReportWriting.validate("written", mergedInput,
                new ReportDraft(List.of(), List.of(new Proposal("T1", mergedTopic.title(),
                        "观众关心电池兼容性并与Z8做对比。", "下期补充两台机器的电池实测",
                        List.of(mergedTopic.id()), null, "纠结",
                        "针对「电池兼容性」：具体兼容清单我补充在置顶评论【请补充兼容型号】，Z8对比体验下期再细聊。",
                        new ReplyEvidence("C:1", "担心电池兼容性限制，跟Z8区别大不大"))))));
        assertTrue(accepted.topics().get(0).replyDraft().contains("【请补充兼容型号】"));

        var rejected = assertDoesNotThrow(() -> FeedbackReportWriting.validate("written", mergedInput,
                new ReportDraft(List.of(), List.of(new Proposal("T1", mergedTopic.title(),
                        "观众玩梗调侃。", "", List.of(mergedTopic.id()), null, "买账",
                        "哈哈我也觉得挺逗。", new ReplyEvidence("C:2", "笑死了哈哈哈哈"))))));
        assertEquals("", rejected.topics().get(0).replyDraft());

        var polishEvidence = List.of(
                new Group("C:10", Source.COMMENT, "鲍里斯什么军衔?", "", false, null, 1, List.of("C:10")),
                new Group("C:11", Source.COMMENT, "这样反复折不会坏吗[doge]", "", false, null, 1, List.of("C:11")),
                new Group("C:12", Source.COMMENT, "大概要加几勺调味汁呢[思考]", "", false, null, 1, List.of("C:12")),
                new Group("C:13", Source.COMMENT, "这个设计缺陷太差了，希望下一版能改掉", "", false, null, 1, List.of("C:13")),
                new Group("C:14", Source.COMMENT, "冒泡", "", false, null, 1, List.of("C:14")),
                new Group("C:15", Source.COMMENT, "6666", "", false, null, 1, List.of("C:15")));
        var polishTopic = new Topic("confirmed:T2", "追问与反馈", "观众提问并提出意见。", "",
                List.of("C:10", "C:11", "C:12", "C:13", "C:14", "C:15"), 6, 0,
                new Selection(List.of("C:10"), List.of(), "COHERENT", true, "confirmed"));
        var polishInput = new Input(WorkKind.MERGE, polishEvidence, List.of(polishTopic), null);

        for (var valid : List.of(
                new ReplyEvidence("C:10", "鲍里斯什么军衔?"),
                new ReplyEvidence("C:11", "这样反复折不会坏吗[doge]"),
                new ReplyEvidence("C:12", "大概要加几勺调味汁呢[思考]"),
                new ReplyEvidence("C:13", "这个设计缺陷太差了，希望下一版能改掉"))) {
            var res = assertDoesNotThrow(() -> FeedbackReportWriting.validate("written", polishInput,
                    new ReportDraft(List.of("大家提问很具体。", "同时对设计细节提出改进期待。"),
                            List.of(new Proposal("T1", polishTopic.title(),
                                    "部分观众直接追问设定细节，也有人指出体验不足并期待后续改进。",
                                    "针对具体提问补充说明", List.of(polishTopic.id()), null, "纠结",
                                    "感谢反馈，这里补充说明一下【请补充细节】。", valid)))));
            assertFalse(res.topics().get(0).replyDraft().isBlank(), "Expected replyDraft accepted for: " + valid.quote());
        }

        for (var blocked : List.of(
                new ReplyEvidence("C:14", "冒泡"),
                new ReplyEvidence("C:15", "6666"),
                new ReplyEvidence("C:10", "不在原话里的假问题?"),
                new ReplyEvidence("C:99", "鲍里斯什么军衔?"))) {
            var res = assertDoesNotThrow(() -> FeedbackReportWriting.validate("written", polishInput,
                    new ReportDraft(List.of(),
                            List.of(new Proposal("T1", polishTopic.title(),
                                    "观众留言互动。", "", List.of(polishTopic.id()), null, "买账",
                                    "谢谢支持！", blocked)))));
            assertEquals("", res.topics().get(0).replyDraft(), "Expected replyDraft rejected for: " + blocked.quote());
        }
    }

    @Test void videoComparisonRequiresVideoFactsAndUsesNarrativeGate() throws Exception {
        var sources = withEvidence();
        var comparisonProposal = new Proposal("T1", topic.title(), "观众问字幕怎么开。", "把开关步骤置顶。",
                List.of(topic.id()), null, "纠结", "", null, "00:33 屏幕右上角显示字幕开关。");
        var noVideo = new Input(WorkKind.MERGE, sources.groups(), List.of(topic), null);
        var zeroed = FeedbackReportWriting.validate("written", noVideo, new ReportDraft(List.of("观众聚焦字幕操作。"), List.of(comparisonProposal)));
        assertEquals("", zeroed.topics().get(0).videoComparison());

        var facts = new VideoContent.Facts("video-content-v1", 7L, "v1", 0, 60_000L, "字幕演示",
                List.of(new VideoContent.Moment(33_000L, "屏幕右上角出现字幕开关。")), "", "SAMPLED_FRAMES",
                List.of(33_000L), "vision", Instant.EPOCH);
        var withVideo = new Input(WorkKind.MERGE, sources.groups(), List.of(topic), facts);
        var kept = FeedbackReportWriting.validate("written", withVideo, new ReportDraft(List.of("观众聚焦字幕操作。"), List.of(comparisonProposal)));
        assertEquals("00:33 屏幕右上角显示字幕开关。", kept.topics().get(0).videoComparison());
        var json = new ObjectMapper();
        assertEquals(kept, json.readValue(json.writeValueAsBytes(kept), ResultNode.class));

        for (String bad : List.of("大多数观众都没找到。", "详见E1说明。")) {
            var badProposal = new Proposal("T1", topic.title(), "观众问字幕怎么开。", "",
                    List.of(topic.id()), null, "纠结", "", null, bad);
            assertThrows(FeedbackCorrectionException.class,
                    () -> FeedbackReportWriting.validate("written", withVideo, new ReportDraft(List.of(), List.of(badProposal))));
        }

        // Video-sourced model identifier (e.g. LP-E6 -> E6) in video facts must pass while invented T1/C1 still fails.
        var batteryFacts = new VideoContent.Facts("video-content-v1", 730013L, "v1", 0, 1_100_000L,
                "评测介绍电池型号 LP-E6P。", List.of(new VideoContent.Moment(1055_000L, "桌面摆放佳能 LP-E6 电池与相机。")),
                "", "SAMPLED_FRAMES", List.of(1055_000L), "vision", Instant.EPOCH);
        var withBatteryVideo = new Input(WorkKind.MERGE, sources.groups(), List.of(topic), batteryFacts);
        var acceptedBattery = assertDoesNotThrow(() -> FeedbackReportWriting.validate("written", withBatteryVideo,
                new ReportDraft(List.of("观众聚焦电池与字幕。"), List.of(new Proposal("T1", topic.title(),
                        "观众关心LP-E6兼容与字幕设置。", "下期补充LP-E6兼容说明。", List.of(topic.id()),
                        null, "纠结", "", null, "17:35 画面展示佳能 LP-E6 电池。")))));
        assertEquals("17:35 画面展示佳能 LP-E6 电池。", acceptedBattery.topics().get(0).videoComparison());
        for (String inventedRef : List.of("如T1所示。", "参考C1意见。")) {
            assertThrows(FeedbackCorrectionException.class, () -> FeedbackReportWriting.validate("written",
                    withBatteryVideo, new ReportDraft(List.of(), List.of(new Proposal("T1", topic.title(),
                            inventedRef, "", List.of(topic.id()), null, "纠结", "", null, "")))));
        }
    }

    private Input withEvidence(){
        var sources=List.of(
                new Group("C:1",Source.COMMENT,"有人也没找到字幕","",false,null,2,List.of("C:1","C:4"),"D1",null,
                        List.of(new Reply("C:4","C:1","全网都在找字幕，请问字幕怎么开？",0L))),
                new Group("C:2",Source.COMMENT,"笑死了哈哈哈哈","",false,null,1,List.of("C:2")),
                new Group("C:3",Source.COMMENT,"请问字幕怎么开？","",false,null,1,List.of("C:3")));
        return new Input(WorkKind.MERGE,sources,List.of(topic),null);
    }
    private Proposal proposal(String observation,String advice,String tone,String reply,ReplyEvidence evidence){
        return new Proposal("T1",topic.title(),observation,advice,List.of(topic.id()),null,tone,reply,evidence);
    }

    @Test void confirmationCanReplaceAnOverstatementWithAnExactRepresentativeOnly() {
        var comment = new Group("C:1",Source.COMMENT,"字幕很清楚。","",false,null,1,List.of("C:1"),"D1");
        var classify = new Input(WorkKind.CLASSIFY,List.of(comment),List.of(),null);
        var claim = new Proposal("T1","字幕体验","观众普遍认可字幕样式。","",List.of("C:1"),selection);
        var confirmed = FeedbackRerankConfirmation.validate("test",classify,List.of(claim)).topics().get(0);
        assertEquals("留言举例：「字幕很清楚。」",confirmed.observation());
        assertEquals(List.of("C:1"),confirmed.members());
        assertEquals(1,confirmed.messages());
        var badTitle = new Proposal("T1","全网都在称赞","观众普遍认可字幕。","",List.of("C:1"),selection);
        assertThrows(FeedbackCorrectionException.class,()->FeedbackRerankConfirmation.validate("test",classify,List.of(badTitle)));
        var tooMany = assertThrows(FeedbackCorrectionException.class,()->FeedbackRerankConfirmation.validate(
                "test",classify,List.of(claim,claim,claim)));
        assertEquals(FeedbackRerankConfirmation.CONFIRMATION_TOPIC_LIMIT,tooMany.correction().issue());
    }

    @Test void inventedSweepingQuoteFallsBackToTheConfirmedObservationOfThatTopic() {
        var source = new Group("C:1",Source.COMMENT,"声音很动听。","",false,null,1,List.of("C:1"));
        var material = new Input(WorkKind.MERGE,List.of(source),List.of(topic),null);
        String bad = "有人说“全网都在夸这首歌”。";
        var written = FeedbackReportWriting.validate("test",material,List.of(proposal(bad,"","","",null)));
        assertEquals(topic.observation(),written.topics().get(0).observation());
        assertThrows(FeedbackCorrectionException.class,()->FeedbackReportWriting.validate("test",material,
                List.of(proposal(bad,"全网都在要求重录。","","",null))));
        assertThrows(FeedbackCorrectionException.class,()->FeedbackReportWriting.validate("test",input,
                List.of(proposal(bad,"","","",null))));
    }

    @Test void referencesToOtherTopicsNeverLeakAndGenuineModelNamesSurvive() {
        var companion = new Topic("confirmed:T2","舞台","留言提到灯光。","",List.of("C:3"),1,0);
        var material = new Input(WorkKind.MERGE,List.of(
                new Group("C:1",Source.COMMENT,"歌声很动人","",false,null,1,List.of("C:1")),
                new Group("C:2",Source.COMMENT,"我喜欢这首歌","",false,null,1,List.of("C:2")),
                new Group("C:3",Source.COMMENT,"这盏灯是T3型号","",false,null,1,List.of("C:3"))),
                List.of(topic,companion),null);
        var first = proposal("有人喜欢这首歌。","","","",null);
        var leaked = new Proposal("T2","舞台","灯光问题和T1的讨论有关。","",List.of(companion.id()));
        var result = FeedbackReportWriting.validate("test",material,List.of(first,leaked));
        assertEquals(companion.observation(),result.topics().get(1).observation());
        var real = new Proposal("T2","舞台","留言提到T3型号。","",List.of(companion.id()));
        assertEquals(real.observation(),FeedbackReportWriting.validate("test",material,List.of(first,real))
                .topics().get(1).observation());
    }

    @Test
    void slice4_pinnedCopySectionAndSummaryAppearWhenRequestedAndStayAbsentOtherwise() throws Exception {
        var sources = withEvidence();
        var rep = new com.tianmu.agent.feedback.FeedbackCompression.Representative(
                "C:1", Source.COMMENT, "到底怎么开开关？", "", null, 12L, 1L, false, null, null);
        var counts = new Counts(1, 0, 0, 0, 1);
        var blob = new com.tianmu.agent.core.FeedbackAnalysis.Blob("fb_" + "a".repeat(32) + ".json", 1, "b".repeat(64));
        var group = new Group("C:1", Source.COMMENT, "到底怎么开开关？", "", false, null, 1L, List.of("C:1"), "CL1", 12L);
        var t1 = new Topic("T1", "字幕开关", "观众询问开关。", "补充置顶说明", List.of("C:1"), 1, 0,
                new Selection(List.of("C:1"), List.of(), "COHERENT", true, "confirmed"), "纠结",
                "第一条置顶文案：在设置里打开字幕开关即可。", "", null);
        var material = new FeedbackCompression.Material(FeedbackCompression.RERANK_VERSION, FeedbackCompressionProperties.defaults(),
                "rev1", blob, counts, counts, List.of(), 1, List.of(new FeedbackCompression.Cluster("CL1", List.of("C:1"), List.of(rep))),
                List.of(new Input(WorkKind.MERGE, List.of(group), List.of(t1), null)), 1, 128, List.of(), List.of(rep), null, null);
        var snapshot = new Snapshot("feedback-snapshot-v1", Instant.EPOCH, counts, List.of(), blob.sha256());
        var pinnedReq = new Request(new com.tianmu.agent.core.DanmakuTypes.Query(10005L,
                java.time.LocalDateTime.of(2026, 11, 3, 0, 0), java.time.LocalDateTime.of(2026, 11, 10, 0, 0)),
                Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null, FeedbackCompression.RERANK_VERSION, false, "置顶避坑文案");
        var pinnedAsset = new Asset(UUID.randomUUID(), UUID.randomUUID(), "t", "u", pinnedReq, snapshot, List.of(), "m", "p", null, List.of());
        var pinnedJson = FeedbackReportJson.build(pinnedAsset, material, List.of(t1), t -> List.of(group));
        String pinnedHtml = new String(FeedbackReportHtml.renderSnapshot(pinnedJson, sink -> {}), java.nio.charset.StandardCharsets.UTF_8);
        assertTrue(pinnedHtml.contains("三、评论区置顶文案"));
        assertTrue(pinnedHtml.contains("复制置顶文案"));
        assertTrue(pinnedHtml.contains("copy-btn"));
        assertTrue(pinnedHtml.contains("第一条置顶文案：在设置里打开字幕开关即可。"));
        String pinnedSummary = FeedbackChatSummary.fromReport(pinnedJson);
        assertTrue(pinnedSummary.contains("可直接复制置顶的文案"));
        assertTrue(pinnedSummary.contains("第一条置顶文案"));

        var normalReq = new Request(pinnedReq.query(), Set.of(Source.COMMENT), Grounding.FEEDBACK_ONLY, null, null,
                FeedbackCompression.RERANK_VERSION, false, "产品体验");
        var normalAsset = new Asset(UUID.randomUUID(), UUID.randomUUID(), "t", "u", normalReq, snapshot, List.of(), "m", "p", null, List.of());
        var normalJson = FeedbackReportJson.build(normalAsset, material, List.of(t1), t -> List.of(group));
        String normalHtml = new String(FeedbackReportHtml.renderSnapshot(normalJson, sink -> {}), java.nio.charset.StandardCharsets.UTF_8);
        assertFalse(normalHtml.contains("三、评论区置顶文案"));
        assertFalse(FeedbackChatSummary.fromReport(normalJson).contains("可直接复制置顶的文案"));
    }
}
