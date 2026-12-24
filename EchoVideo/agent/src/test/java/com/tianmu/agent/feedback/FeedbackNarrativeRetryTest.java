package com.tianmu.agent.feedback;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import com.tianmu.agent.runtime.control.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

class FeedbackNarrativeRetryTest {
    private static final LocalDateTime WINDOW_START = LocalDate.now(DanmakuTypes.ZONE).minusDays(2).atStartOfDay();
    @Test void durableScheduleHonoursTheStatedIntervalAndRefusesWhatItCannotWait(){
        // A stated interval inside the logical call is used exactly, so the durable retry and the
        // row that recorded it can never disagree.
        var stated=FeedbackAnalysisService.durableSchedule(1,3,2,10,
                com.tianmu.agent.model.TransportFault.http(com.tianmu.agent.model.TransportFault.Kind.HTTP_429,429,3000,12));
        assertEquals(3000,stated.waitMillis());assertTrue(stated.retryable());
        // A minute is not truncatable: no wait is scheduled and the entry may not be retried.
        var unpayable=FeedbackAnalysisService.durableSchedule(1,3,2,10,
                com.tianmu.agent.model.TransportFault.http(com.tianmu.agent.model.TransportFault.Kind.HTTP_429,429,60_000,12));
        assertEquals(0,unpayable.waitMillis());assertFalse(unpayable.retryable());
        // A connection fault states no interval, so one short wait applies to all three roles.
        var silent=FeedbackAnalysisService.durableSchedule(1,3,2,10,
                com.tianmu.agent.model.TransportFault.of(com.tianmu.agent.model.TransportFault.Kind.CONNECT_FAILED,7));
        assertEquals(500,silent.waitMillis());assertTrue(silent.retryable());
        // Without a typed fault the historical ladder is unchanged, including its exhaustion.
        assertEquals(4000,FeedbackAnalysisService.durableSchedule(2,3,2,10,null).waitMillis());
        var exhausted=FeedbackAnalysisService.durableSchedule(3,3,2,10,null);
        assertEquals(0,exhausted.waitMillis());assertFalse(exhausted.retryable());
    }

    @Test void badProseIsNeverPublishedAndCorrectionKeepsAllMembers(@TempDir Path directory)throws Exception {
        var calls=new AtomicInteger();var json=new ObjectMapper().findAndRegisterModules();
        var jobs=new MemoryFeedbackJobStore();var objects=new FeedbackObjects(new FileObjectStore(directory),json);
        var source=new FeedbackSnapshotPort(){
            public void authorize(AccessScope caller,long video){}
            public Receipt export(Request request,AccessScope caller,CallControl control,java.util.function.Consumer<List<Unit>> sink){
                var at=WINDOW_START.plusHours(9).atZone(DanmakuTypes.ZONE).toInstant();
                sink.accept(List.of(new Unit("C:1",Source.COMMENT,"1","我补充背景说明","",true,null,"author",at),
                        new Unit("C:2",Source.COMMENT,"2","不加配乐更自然","",false,null,"viewer1",at),
                        new Unit("C:3",Source.COMMENT,"3","轻一点的配乐更好","",false,null,"viewer2",at)));
                return new Receipt(Instant.now(),new Counts(3,0,1,0,2));
            }
        };
        var model=new FeedbackModels(){
            public String modelName(){return "fixture";}public String policyHash(){return "fixture-policy";}
            public List<Proposal> analyze(Input input,CallControl control){
                int call=calls.incrementAndGet();
                if(call==2){assertEquals("NARRATIVE_DATASET_COUNTS",input.correction().issue());assertEquals(1,input.correction().round());}
                return List.of(new Proposal("T1","背景说明与配乐分歧",call==1?"作者两条发言，G1说明背景。":"作者补充了背景，观众对原声与轻配乐意见不同。",
                        "可分别对比原声版与轻配乐版。",input.kind()==WorkKind.CLASSIFY?input.groups().stream().map(Group::id).toList():input.children().stream().map(Topic::id).toList()));
            }
        };
        var policy=FeedbackPolicy.defaults();var service=new FeedbackAnalysisService(jobs,objects,source,model,policy);
        var prep=new FeedbackPreparationService(service,new MemoryFeedbackPreparationStore(),objects,policy,new FeedbackClusters(null,null));
        var owner=new AccessScope("t","u",Set.of(1001L));var deadline=Instant.now().plusSeconds(20);
        var request=new Request(new DanmakuTypes.Query(1001,WINDOW_START,WINDOW_START.plusDays(1)),Set.of(Source.COMMENT),Grounding.FEEDBACK_ONLY,null,null,FeedbackPreparationService.VERSION);
        var job=prep.request(UUID.randomUUID(),owner,request,null,deadline,Source.COMMENT);var token=new CancellationToken();
        prep.advance(job.id(),FeedbackPreparationStore.Step.SNAPSHOT,token);prep.advance(job.id(),FeedbackPreparationStore.Step.COMMENT,token);
        prep.startReport(job.id(),owner,new CallControl(deadline,token));service.advance(job.id());
        assertEquals(0,jobs.get(job.id()).completedWork());assertNotEquals(Phase.READY,jobs.get(job.id()).phase());
        while(jobs.get(job.id()).phase()!=Phase.READY && Instant.now().isBefore(deadline)){service.advance(job.id());Thread.sleep(25);}
        assertEquals(Phase.READY,jobs.get(job.id()).phase());assertEquals(2,calls.get(),"A single accepted observation needs no synthesis model call");
        var asset=service.asset(job.id(),owner,request);var root=service.topics(asset).get(0);
        assertEquals(3,root.messages());assertEquals(1,root.authorMessages());
        String html=new String(service.report(asset),java.nio.charset.StandardCharsets.UTF_8);
        assertFalse(html.contains("作者两条"));assertFalse(html.contains("G1"));assertTrue(html.contains("原声"));assertTrue(html.contains("轻配乐"));
    }
    @Test void correctionRoundSurvivesSerializationWithoutCountingTransportRetries()throws Exception{
        var json=new ObjectMapper();var initial=new Input(WorkKind.CLASSIFY,List.of(),List.of(),null);var failure=new Correction(List.of(),List.of(),List.of(),List.of(),"NARRATIVE_DATASET_COUNTS");
        var first=FeedbackAnalysisService.nextCorrection(initial,failure);assertEquals(1,first.round());var stored=json.readValue(json.writeValueAsBytes(new Input(initial.kind(),List.of(),List.of(),null,first)),Input.class);assertEquals(1,stored.correction().round());
        assertEquals(1,stored.correction().round(),"Network retry reuses the same input");assertEquals(2,FeedbackAnalysisService.nextCorrection(stored,failure).round());
        var old=json.valueToTree(first);((com.fasterxml.jackson.databind.node.ObjectNode)old).remove("round");var legacy=json.treeToValue(old,Correction.class);var legacyInput=new Input(initial.kind(),List.of(),List.of(),null,legacy);assertEquals(0,legacy.round());assertEquals("LEGACY_UNKNOWN",FeedbackAnalysisService.correctionAttributes(legacyInput).get("correction.round_state"));assertFalse(FeedbackAnalysisService.correctionAttributes(legacyInput).containsKey("correction.round"));
    }

    enum WritingFailure { INVALID_PROSE, MISSING_TOPICS_THEN_SUCCESS, MISSING_TOPICS_TWICE }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.EnumSource(WritingFailure.class)
    void rerankedWritingRetriesOnceAndPreservesConfirmedMaterial(WritingFailure failure,@TempDir Path directory)
            throws Exception {
        var writeCalls = new AtomicInteger();
        var json = new ObjectMapper().findAndRegisterModules();
        var jobs = new MemoryFeedbackJobStore();
        var objects = new FeedbackObjects(new FileObjectStore(directory), json);
        var owner = new AccessScope("t", "u", Set.of(730013L));
        FeedbackSnapshotPort source = new FeedbackSnapshotPort() {
            public void authorize(AccessScope caller, long video) {}
            public Receipt export(Request req, AccessScope caller, CallControl c, java.util.function.Consumer<List<Unit>> sink) {
                return new Receipt(Instant.now(), new Counts(1, 0, 0, 0, 1));
            }
        };
        var model = new FeedbackModels() {
            public String modelName() { return "fixture"; }
            public String policyHash() { return "fixture-policy"; }
            public String rerankConfirmationHash() { return "fixture-rerank"; }
            public List<Proposal> analyze(Input in, CallControl c) { return List.of(); }
            public List<Proposal> confirmReranked(Input in, CallControl c) {
                return List.of(new Proposal("T1", "电池兼容性", "观众询问电池兼容。", "",
                        List.of("D:788"), new Selection(List.of("D:788"), List.of(1055_000L), "COHERENT", true, "确认")));
            }
            public ReportDraft writeReportDraft(Input in, CallControl c) {
                int attempt = writeCalls.incrementAndGet();
                assertNotNull(in.video(), "Video facts must survive retry");
                if (attempt == 1) {
                    assertNull(in.correction());
                    if(failure!=WritingFailure.INVALID_PROSE)return new ReportDraft(List.of("已写总览。"),List.of());
                    return new ReportDraft(List.of("参见C1讨论。"), List.of(new Proposal("T1", "电池兼容性",
                            "观众反馈电池限制。", "", List.of(in.children().get(0).id()))));
                }
                assertNotNull(in.correction());
                assertEquals(failure==WritingFailure.INVALID_PROSE?"NARRATIVE_INTERNAL_REFERENCE":FeedbackReportWriting.MISSING_TOPICS,
                        in.correction().issue());
                assertEquals(1, in.correction().round());
                assertEquals(List.of("D:788"),in.children().get(0).members());
                if(failure==WritingFailure.MISSING_TOPICS_TWICE)return new ReportDraft(List.of("仍然只有总览。"),List.of());
                return new ReportDraft(List.of("观众聚焦旧电池兼容性。"), List.of(new Proposal("T1", "电池兼容性",
                        "观众反馈旧电池在机身受到限制。", "", List.of(in.children().get(0).id()),
                        null, "纠结", "", null, "17:35 画面展示LP-E6P电池。")));
            }
        };
        var runtime = new FeedbackRuntimeProperties(90, 60, 30, 2, 0, 0, 600, 2, 4, 30, 500, 8192, 32, 3600,
                5000, 100, 5, 5, 30, 5, 100);
        var service = new FeedbackAnalysisService(jobs, objects, source, model, FeedbackPolicy.defaults(), runtime);
        service.rerankCompressionRevision("rev");
        var video = new VideoContent.Facts("video-content-v1", 730013L, "v1", 0, 1_100_000L, "相机评测。",
                List.of(new VideoContent.Moment(1055_000L, "桌面摆放佳能LP-E6P电池。")), "", "SAMPLED_FRAMES",
                List.of(1055_000L), "vision", Instant.EPOCH);
        var request = new Request(new DanmakuTypes.Query(730013L, WINDOW_START, WINDOW_START.plusDays(1)),
                EnumSet.allOf(Source.class), Grounding.VIDEO_GROUNDED, null, null, FeedbackCompression.RERANK_VERSION);
        var deadline = Instant.now().plusSeconds(20);
        var job = service.submit(UUID.randomUUID(), owner, request, video, deadline);
        var group = new Group("D:788", Source.DANMAKU, "原厂电池限制功能", "", false, 1075_530L, 1,
                List.of("D:788"), "D1");
        var blob = objects.put(job.id(), new Input(WorkKind.CLASSIFY, List.of(group), List.of(), video));
        service.initializeCompressed(job,
                new Snapshot("feedback-snapshot-v1", Instant.now(), new Counts(0, 1, 0, 0, 1), List.of(), "a".repeat(64)),
                video, List.of(blob));

        while (jobs.get(job.id()).phase() != Phase.READY && jobs.get(job.id()).phase() != Phase.FAILED
                && Instant.now().isBefore(deadline)) {
            service.advance(job.id());
            Thread.sleep(10);
        }
        assertEquals(2, writeCalls.get());
        if(failure==WritingFailure.MISSING_TOPICS_TWICE){
            assertEquals(Phase.FAILED,jobs.get(job.id()).phase());
            assertEquals("INVALID_ANALYSIS",jobs.get(job.id()).errorCode());
            assertNull(jobs.get(job.id()).asset());
            service.advance(job.id());
            assertEquals(2,writeCalls.get(),"A third write is never dispatched");
            return;
        }
        assertEquals(Phase.READY, jobs.get(job.id()).phase(), () -> String.valueOf(jobs.get(job.id()).errorCode()));
        var written = objects.get(jobs.completedLevel(job.id(), 1).get(0).result(), ResultNode.class);
        assertEquals("17:35 画面展示LP-E6P电池。", written.topics().get(0).videoComparison());
    }
}
