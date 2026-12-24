package com.tianmu.agent.feedback;

import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import org.junit.jupiter.api.Test;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class FeedbackNarrativePolicyTest {
    Input source(String text){return new Input(WorkKind.CLASSIFY,List.of(new Group("G1",Source.COMMENT,text,"",true,null,3,List.of("C:1","C:2","C:3"))),List.of(),null);}
    List<Proposal> prose(String observation){return List.of(new Proposal("T1","作者说明与观众意见",observation,"可对比两种剪辑方案。",List.of("G1")));}
    @Test void observedContradictionAndEvenCorrectDatasetCountsRequireHostRendering(){
        for(String text:List.of("作者两条发言承担不同功能，三条均为作者自述。","作者共有3条发言。","作者发言共三条。","三条均为作者自述。","80%的观众希望保留原声。")){
            var failure=assertThrows(FeedbackCorrectionException.class,()->FeedbackNarrativePolicy.validate(source("说明背景"),prose(text)));
            assertEquals("NARRATIVE_DATASET_COUNTS",failure.correction().issue());
        }
    }
    @Test void internalReferencesAreCorrectedInsteadOfStrippedOrAccepted(){
        for(String text:List.of("G1补充背景。","来自C1和C2的反馈有分歧。","K2聚类包含反对意见。","引用5372178a-45e0-4f9b-95cf-bb8e2dfd3488:T1。"))
            assertEquals("NARRATIVE_INTERNAL_REFERENCE",assertThrows(FeedbackCorrectionException.class,()->FeedbackNarrativePolicy.validate(source("不加配乐更自然"),prose(text))).correction().issue());
    }
    @Test void sourceNumbersModelsAndConditionalRecommendationsRemainIntact(){
        var input=source("G1相机价格1200元，视频30秒，音乐音量50%。我发了两条评论。");
        assertDoesNotThrow(()->FeedbackNarrativePolicy.validate(input,prose("使用G1相机，价格1200元，片段30秒。观众说“我发了两条评论”，这是其自述。可以把音量调至50%。")));
        assertThrows(FeedbackCorrectionException.class,()->FeedbackNarrativePolicy.validate(input,prose("观众说“作者共有999条发言”。")),"Invented quotation is not evidence");
    }
    @Test void groundedVideoDurationCanBeComparedWithAudienceFeedback() {
        var video = new com.tianmu.agent.core.VideoContent.Facts("video-content-v1", 730013L, "fixture", 0, 600_000,
                "录制过热测试画面", List.of(new com.tianmu.agent.core.VideoContent.Moment(456_000,
                "屏幕提示过热关机，字幕写着13分钟左右它就会因为过热自动关机。")), "", "SAMPLED_FRAMES",
                List.of(456_000L), "test", java.time.Instant.EPOCH);
        var input = new Input(WorkKind.CLASSIFY, source("希望高规格录像能录久一点").groups(), List.of(), video);
        assertDoesNotThrow(() -> FeedbackNarrativePolicy.validate(input, prose(
                "片中画面显示，约13分钟过热自动关机。观众反馈希望高规格录像能录久一点。")));
        assertEquals("NARRATIVE_DATASET_COUNTS", assertThrows(FeedbackCorrectionException.class,
                () -> FeedbackNarrativePolicy.validate(input, prose(
                        "片中画面显示，约13分钟过热自动关机。观众有13条评论要求延长录制。"))).correction().issue());
    }
    @Test void realModelIdentifiersDoNotExemptPrefixCollisions(){
        assertThrows(FeedbackCorrectionException.class,()->FeedbackNarrativePolicy.validate(source("G10相机"),prose("G1补充背景")));
    }
    @Test void audienceWideClaimsAreBlockedUnlessActuallyQuotedFromAnOriginal(){
        for(String phrase:List.of("大多数观众","绝大部分观众","多数观众","一半观众","半数以上","全网都在骂","全网都在",
                "普遍不满","普遍认为","几乎所有观众","几乎所有人","清一色","一边倒","一致认为")){
            assertEquals("NARRATIVE_EXAGGERATION",assertThrows(FeedbackCorrectionException.class,()->
                    FeedbackNarrativePolicy.validate(source("字幕出现太晚"),prose("这期"+phrase+"找不到字幕。"))).correction().issue());
            assertThrows(FeedbackCorrectionException.class,()->
                    FeedbackNarrativePolicy.validate(source("字幕出现太晚"),prose("有评论写道“"+phrase+"”。")));
            assertDoesNotThrow(()->FeedbackNarrativePolicy.validate(source("这期"+phrase+"找不到字幕"),
                    prose("有评论写道“"+phrase+"”。")));
        }
        var child=new Topic("work:T1","字幕","有人说“一边倒”。","",List.of("G1"),3,1);
        var summaryOnly=new Input(WorkKind.MERGE,List.of(),List.of(child),null);
        assertThrows(FeedbackCorrectionException.class,()->FeedbackNarrativePolicy.validate(summaryOnly,prose("有人说“一边倒”。")));
    }
    @Test void acceptedQuotesSurviveHierarchicalSynthesis(){
        var child=new Topic("work:T1","原声分歧","观众说“我发了两条评论”，另一种观点希望增加轻配乐。","可保留原声版与配乐版。",List.of("G1"),3,1);
        var input=new Input(WorkKind.MERGE,List.of(),List.of(child),null);
        assertDoesNotThrow(()->FeedbackNarrativePolicy.validate(input,prose("观众自述“我发了两条评论”，与另一种轻配乐偏好并存。")));
        assertThrows(FeedbackCorrectionException.class,()->FeedbackNarrativePolicy.validate(input,prose("C1包含原声分歧。")));
    }
    @Test void negatedExaggerationsAreAllowedWhileAffirmativeAndMixedClaimsRemainBlocked(){
        var input=source("字幕出现太晚");
        var proseInput=new Input(WorkKind.MERGE,input.groups(),List.of(new Topic("work:T1","讨论","字幕出现太晚。","",List.of("G1"),3,1)),null);
        for(String allowed:List.of(
                "观众对R5 Mark II的讨论集中在电池兼容、视频规格取舍和升级预算上，情绪以纠结和观望为主，并非一边倒叫好或批评。",
                "情绪不算一边倒。",
                "评论区并不是清一色差评。",
                "谈不上普遍认为值得升级。",
                "讨论并非是一边倒的吹捧。",
                "评论远算不上大多数观众的统一立场。",
                "反馈算不上 的 一边倒。",
                "远非全网一致认可。",
                "并未一致认为必须换代。",
                "没有所有人都买账。",
                "倒不是清一色吐槽。",
                "并不普遍不满，未必一致认为。")){
            assertDoesNotThrow(()->FeedbackNarrativePolicy.validate(input,prose(allowed)),allowed);
            assertDoesNotThrow(()->FeedbackNarrativePolicy.validateSourceProse(proseInput.groups(),null,prose("平稳反馈。"),allowed),allowed);
        }
        for(String blocked:List.of(
                "一边倒吐槽。",
                "清一色差评。",
                "大多数观众都很不满。",
                "普遍认为价格偏高。",
                "全网一致吐槽。",
                "一致认为不值。",
                "所有人都觉得太贵。",
                "情绪并非一边倒，但评论区清一色差评。",
                "不是，一边倒吐槽很明显。",
                "并非如此，大多数观众都在抱怨。")){
            assertEquals("NARRATIVE_EXAGGERATION",assertThrows(FeedbackCorrectionException.class,
                    ()->FeedbackNarrativePolicy.validate(input,prose(blocked)),blocked).correction().issue());
            assertEquals("NARRATIVE_EXAGGERATION",assertThrows(FeedbackCorrectionException.class,
                    ()->FeedbackNarrativePolicy.validateSourceProse(proseInput.groups(),null,prose("平稳反馈。"),blocked),blocked).correction().issue());
        }
    }
}
