package com.tianmu.agent.application;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.StopReason;
import com.tianmu.agent.feedback.FeedbackChatSummary;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.FaqAnswer;
import com.tianmu.agent.harness.RuntimeHarness;
import com.tianmu.agent.harness.hook.*;
import com.tianmu.agent.runtime.RunState;
import com.tianmu.agent.runtime.control.TurnControl;
import org.springframework.stereotype.Component;
import java.util.*;

@Component
public class DeliveryService implements com.tianmu.agent.runtime.spi.ResponseDelivery {
    private final RuntimeHarness harness;
    private final com.tianmu.agent.runtime.spi.ArtifactAuthority artifacts;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private TranscriptChatService transcriptChat;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private com.tianmu.agent.feedback.FeedbackPreparationService feedbackPreparation;
    @org.springframework.beans.factory.annotation.Autowired private com.tianmu.agent.runtime.spi.CompletionEvaluator completion=new BusinessCompletionEvaluator();
    public DeliveryService(RuntimeHarness harness) { this(harness, com.tianmu.agent.runtime.spi.ArtifactAuthority.NONE); }
    @org.springframework.beans.factory.annotation.Autowired
    public DeliveryService(RuntimeHarness harness, com.tianmu.agent.runtime.spi.ArtifactAuthority artifacts) {
        this.harness = harness;
        this.artifacts = artifacts;
    }
    /** Host-created acknowledgement after a durable application receipt; no model claim. */
    public void acknowledgement(RunState run,Answer answer){
        var reservation=reserve(run);
        harness.stage(run,"agent.deliver.acknowledgement",HookPoint.PRE_DELIVER,HookPoint.POST_DELIVER,Map.of(),()->{
            if(answer==null || answer.text()==null || answer.text().isBlank() || answer.text().length()>8000 || !answer.evidenceIds().isEmpty())throw new AgentException("INVALID_ANSWER","Invalid host acknowledgement");
            var decision=completion.evaluate(new com.tianmu.agent.runtime.spi.CompletionEvaluator.Input(null,List.of(),Set.of(),answer,null,StopReason.ANSWER));
            if(!(decision instanceof com.tianmu.agent.runtime.spi.CompletionEvaluator.Deliver accepted))throw new AgentException("INVALID_ANSWER","Host acknowledgement rejected");
            run.checkpoint();run.verifyMemory();run.succeed(reservation,accepted.draft(),accepted.reason());return accepted.draft();
        });
    }
    public void clarification(RunState run, String question) { clarification(run, question, reserve(run)); }
    private void verifyContentTerminal(RunState run) {
        if(run.task()!=null && run.task().specification().typed() instanceof com.tianmu.agent.core.TaskConditions.Transcript) {
            if(transcriptChat==null)throw new AgentException("CONTENT_RESULT_UNAVAILABLE","Transcript authority is disabled");
            transcriptChat.verify(run);
        }
    }
    public TurnControl.Reservation reserve(RunState run) {
        run.checkpoint();
        run.verifyMemory();
        TurnControl.Reservation reservation = run.reserveFinalResponse();
        if (reservation == null) { run.checkpoint(); throw new AgentException("FINAL_RESPONSE_BUSY", "Final response already reserved"); }
        return reservation;
    }
    public void faq(RunState run, FaqAnswer faq) {
        TurnControl.Reservation reservation = reserve(run);
        harness.stage(run, "agent.deliver.faq", HookPoint.PRE_DELIVER, HookPoint.POST_DELIVER,
                com.tianmu.agent.harness.trace.TraceSemantics.faq(faq), () -> {
            com.tianmu.agent.harness.trace.TraceDetails.input(faq);
            Answer answer = harness.transform(run, TransformPoint.ANSWER, new Answer(faq.text(), List.of()));
            // Static FAQ answers do not make business data claims.
            if (!answer.evidenceIds().isEmpty()) throw new AgentException("INVALID_EVIDENCE", "FAQ cannot invent evidence");
            run.checkpoint();
            run.verifyMemory();
            run.succeed(reservation, answer, StopReason.FAQ_ANSWER);
            return answer;
        });
    }
    public void clarification(RunState run, String text, TurnControl.Reservation reservation) {
        harness.stage(run, "agent.deliver", HookPoint.PRE_DELIVER, HookPoint.POST_DELIVER, Map.of(), () -> {
            com.tianmu.agent.harness.trace.TraceDetails.input(Map.of("clarification", text));
            String clarification = harness.transform(run, TransformPoint.CLARIFICATION, text);
            run.checkpoint();
            run.verifyMemory();
            verifyContentTerminal(run);
            run.clarify(reservation, clarification);
            return clarification;
        });
    }
    public void answer(RunState run, Answer raw, TurnControl.Reservation reservation, StopReason reason) {
        var selection=ResourceSelection.question(run.task()==null?null:run.task().specification(),run.execution().observations());
        if(selection.isPresent()){clarification(run,selection.get(),reservation);return;}
        if (run.task() != null && run.task().specification().reading() != null && run.task().specification().reading().reportRequired() && reason != StopReason.TOOL_DELIVERY)
            throw new AgentException("REPORT_REQUIRED", "Generate the requested report artifact before delivery");
        if (run.task() != null && "creator.draft".equals(run.task().specification().type()) && reason != StopReason.TOOL_DELIVERY)
            throw new AgentException("DRAFT_REQUIRED", "请先生成可确认的互动草稿。");
        if (run.task() != null && run.task().specification().analysis()==null && Set.of("danmaku.report","audience.report").contains(run.task().specification().type()) && reason != StopReason.TOOL_DELIVERY)
            throw new AgentException("REPORT_REQUIRED", "Create the requested report before delivering an answer");
        boolean toolAnswer=reason==StopReason.TOOL_DELIVERY && raw!=null;
        boolean userOnly = raw != null && raw.userOnlyText();
        if(userOnly && !toolAnswer)throw new AgentException("INVALID_ANSWER","User-only text requires host delivery");
        var emptyMaterials = !toolAnswer ? Optional.<Evidence>empty() : FeedbackMaterialEvidence.empty(run.task(),
                run.execution().exchanges(), run.execution().artifactEvidence(), run.execution().evidence().snapshot())
                .filter(item -> FeedbackMaterialEvidence.matches(run.task(),raw,item,run.execution().evidence().snapshot()));
        boolean emptyReport=toolAnswer
                && run.execution().observations().stream().filter(FeedbackChatSummary::isEmptyReceipt)
                .anyMatch(receipt -> FeedbackChatSummary.answer(receipt.tool(),receipt.data(),receipt.evidenceId()).equals(raw)
                        && !run.execution().hasReport(receipt.evidenceId())
                        && Optional.ofNullable(run.execution().evidence().get(receipt.evidenceId()))
                                .map(Evidence::feedback).isPresent());
        boolean emptyFeedback = emptyReport || emptyMaterials.isPresent();
        harness.stage(run, "agent.deliver", HookPoint.PRE_DELIVER, HookPoint.POST_DELIVER,
                Map.of("answer.evidence_count", raw == null ? 0 : raw.evidenceIds().size()), () -> {
            com.tianmu.agent.harness.trace.TraceDetails.input(userOnly ? Map.of("text",raw.modelText()) : raw);
            Answer answer = emptyFeedback || userOnly ? raw : harness.transform(run, TransformPoint.ANSWER, raw);
            if (!userOnly && answer != null && answer.text() != null)
                answer = new Answer(MemoryReceiptRequirement.withoutUnconfirmedClaims(answer.text()), answer.evidenceIds());
            if (run.task()!=null && run.task().specification().analysis()!=null && run.task().specification().analysis().reportRequired()
                    && !emptyFeedback && !FeedbackReportAuthority.applies(run.task())
                    && (answer==null || answer.evidenceIds().stream().noneMatch(run.execution()::hasReport)))
                throw new AgentException("REPORT_REQUIRED", "No persisted report artifact exists for the delivered evidence");
            if (reason == StopReason.FINALIZED_ANSWER) answer = new Answer("【轮次已达上限，仅基于已获取证据收尾】\n" + answer.text(), answer.evidenceIds());
            String nudge = quickChatReportNudge(run, answer, emptyFeedback, !emptyMaterials.isEmpty(), userOnly, reason);
            if (!nudge.isEmpty()) answer = new Answer(answer.text() + nudge, answer.evidenceIds());
            String boundary = com.tianmu.agent.preparation.AnalysisSourceSelection.mixedBoundaryNotice(run.message);
            if (!boundary.isEmpty() && answer != null && answer.text() != null && !answer.text().contains(boundary))
                answer = new Answer(boundary + "\n\n" + answer.text(), answer.evidenceIds());
            validateAnswer(answer, run);
            EvidenceCompletionRequirement.requireGroupedReferences(answer,run.execution().exchanges());
            if (VideoAnswerBoundary.isVideo(run)) VideoAnswerBoundary.verifyVisibleText(answer.text());
            // Notes are derived from validated, owned evidence rather than model-generated metadata.
            List<Evidence> evidence = answer.evidenceIds().stream().distinct().map(id -> run.execution().evidence().get(id)).toList();
            if (run.task() != null && emptyMaterials.isEmpty()) {
                AnalysisExecutionPolicy.requireComplete(run.task().specification(), evidence, run.execution().exchanges(), run.execution().artifactEvidence());
                AnalysisExecutionPolicy.requireTopicsRead(run.task().specification(), evidence, run.execution().exchanges());
            }
            if(run.task()!=null && run.task().specification().typed() instanceof com.tianmu.agent.core.TaskConditions.Transcript && transcriptChat==null)
                throw new AgentException("CONTENT_RESULT_UNAVAILABLE","Transcript authority is disabled; restart after restoring its policy");
            if(transcriptChat!=null)transcriptChat.verifyDelivery(run,answer);
            List<AnswerNote> notes = emptyFeedback?EvidencePresentation.notes(evidence.stream().filter(e->e.videoContent()!=null).toList()):EvidencePresentation.notes(evidence);
            answer = new Answer(answer.text(), answer.evidenceIds(), notes, userOnly);
            run.checkpoint();
            run.verifyMemory();
            verifyContentTerminal(run);
            if (emptyMaterials.isPresent()) {
                if (feedbackPreparation == null) throw new AgentException("INVALID_EVIDENCE", "Feedback material verification unavailable");
                var facts = emptyMaterials.get().lookup().data();
                var verified=Boolean.TRUE.equals(facts.get("screened_before_vision"))
                        ? feedbackPreparation.verifyEmptyScreening(run.id,run.owner,run.task().specification(),facts.get("job_id"),run.callControl())
                        : feedbackPreparation.verifyEmptyMaterials(run.id,run.owner,run.task().specification(),facts.get("job_id"),facts.get("snapshot_hash"),run.callControl());
                var counts=com.tianmu.agent.core.LookupFacts.normalize(FeedbackChatSummary.emptyCounts(verified.raw()));
                if (!verified.snapshotHash().equals(facts.get("snapshot_hash")) || !facts.entrySet().containsAll(counts.entrySet()))
                    throw new AgentException("INVALID_EVIDENCE","Empty feedback counts differ from the verified export");
            }
            if (!emptyFeedback && FeedbackReportAuthority.applies(run.task())) {
                var delivered = answer;
                boolean verified = artifacts.verify(run.task(), run.execution().exchanges()).stream().anyMatch(receipt ->
                        delivered.evidenceIds().contains(receipt.evidenceId()) && delivered.text().contains("](" + receipt.url() + ")"));
                if (!verified) throw new AgentException("REPORT_REQUIRED", "No stored report matches the delivered evidence and link");
            }
            var plan=com.tianmu.agent.core.ResponsePlan.of(run.preparedRequest());
            if(plan!=null)com.tianmu.agent.harness.trace.TraceAttributes.apply(
                    io.opentelemetry.api.trace.Span.current(),plan.outcome(answer.text()));
            run.succeed(reservation, answer, reason);
            return answer;
        });
    }
    static final String QUICK_CHAT_REPORT_NUDGE =
            "\n\n如果需要完整报告，回复「帮我生成报告」就行。";

    private static String quickChatReportNudge(RunState run, Answer answer, boolean emptyFeedback,
                                               boolean emptyMaterials, boolean userOnly, StopReason reason) {
        if (userOnly || emptyFeedback || emptyMaterials || reason == StopReason.FINALIZED_ANSWER) return "";
        if (run.task() == null || run.task().specification() == null) return "";
        var spec = run.task().specification();
        if (!Set.of("audience.report", "comments.analysis", "danmaku.overview").contains(spec.type())) return "";
        var reading = spec.reading();
        if (reading == null || reading.reportRequired()) return "";
        if (com.tianmu.agent.preparation.AnalysisSourceSelection.explicitlyDeclinesReport(run.message)
                || com.tianmu.agent.preparation.AnalysisSourceSelection.explicitlyDeclinesReport(run.query())) {
            return "";
        }
        if (answer == null || answer.text() == null || answer.text().isBlank()) return "";
        if (answer.evidenceIds().stream().anyMatch(run.execution()::hasReport)) return "";
        String text = answer.text();
        if (text.contains("帮你生成报告") || text.contains("帮我生成报告") || text.contains("整理成报告")) return "";
        if (text.length() + QUICK_CHAT_REPORT_NUDGE.length() > 8000) return "";
        return QUICK_CHAT_REPORT_NUDGE;
    }

    private void validateAnswer(Answer answer, RunState run) {
        boolean conversation = run.task() != null && "conversation".equals(run.task().specification().type());
        if (answer == null || answer.text() == null || answer.text().isBlank() || answer.text().length() > 8000
                || (!conversation && answer.evidenceIds().isEmpty()) || answer.evidenceIds().size() > 10)
            throw new AgentException("INVALID_ANSWER", "A bounded answer with evidence is required");
        for (String id : answer.evidenceIds()) {
            Evidence evidence = run.execution().evidence().get(id);
            if (evidence == null || !evidence.owner().equals(run.owner) || !evidence.runId().equals(run.id))
                throw new AgentException("INVALID_EVIDENCE", "Answer cites unavailable evidence");
        }
    }

}
