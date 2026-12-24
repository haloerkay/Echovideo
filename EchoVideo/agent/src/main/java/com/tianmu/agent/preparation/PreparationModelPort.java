package com.tianmu.agent.preparation;

import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.runtime.control.CallControl;
import java.util.List;

/** Independent intent and clarification/condition candidates, plus optional emotion. */
public interface PreparationModelPort {
    record Joint(IntentRecognition recognition, Understanding understanding, Emotion emotion, boolean emotionInvalid) {
        public Joint(IntentRecognition recognition, Understanding understanding) {
            this(recognition, understanding, Emotion.UNKNOWN, false);
        }
    }
    /** Only malformed structure in a completed response is eligible for a bounded repair. */
    final class MalformedJoint extends RuntimeException {}
    default boolean supportsJointV2(){return false;}
    default Joint jointV2(Input input,Specification candidate,boolean required,boolean emotion,
                          com.tianmu.agent.core.TurnScope scope,CallControl control) {
        throw new UnsupportedOperationException("No joint v2 adapter");
    }
    /** Shadow routing still invokes the installed planner, so its prompt remains pinned. */
    default String effectiveRevision(String projection,com.tianmu.agent.core.AdaptivePolicy policy,
                                     PreparationPolicy preparation) {
        return policy==null || !policy.adaptive()
                ? revision(projection,preparation.aiFirst())
                : policyRevision(projection,policy,preparation.emotionEnabled());
    }
    default String policyRevision(String projection,com.tianmu.agent.core.AdaptivePolicy policy,boolean emotion) {
        return policy!=null && policy.jointRecognition() ? revision(projection)+"-joint-v1" : revision(projection);
    }
    default boolean supportsJoint(){return false;}
    default Joint joint(Input input,Specification candidate,boolean required,CallControl control) {
        throw new UnsupportedOperationException("No joint recognition adapter");
    }

    default String revision(){return "preparation-v1";}
    default String revision(String projection){return revision();}
    default String revision(String projection, boolean aiFirst) { return revision(projection); }
    default PreparationPlan plan(Input input, List<VideoSearchPort.Candidate> candidates, CallControl control) {
        throw new com.tianmu.agent.core.AgentException("MODEL_UNAVAILABLE", "Unified preparation is not configured");
    }
    default PreparationPlan plan(Input input, List<VideoSearchPort.Candidate> candidates,
                                   com.tianmu.agent.query.VideoPagePort.Page targetPage, CallControl control) {
        return plan(input, candidates, control);
    }
    Intent intent(Input input, CallControl control);
    default IntentRecognition recognizeIntent(Input input, CallControl control) {
        return new IntentRecognition(intent(input,control),null,java.util.List.of(),input.intentCandidates());
    }
    Understanding understand(Input input, CallControl control);
    /** Independent clarification recognition; older adapters retain their structured condition contract. */
    default Understanding clarification(Input input, CallControl control) { return understand(input, control); }
    default Understanding clarification(Input input, Specification taskCandidate, boolean requiresClarification, CallControl control) {
        return clarification(input, control);
    }
    /** Suggest owned-video ids only from the host-provided candidate list; the host re-authorizes. */
    default List<Long> matchOwnedVideos(Input input, List<VideoSearchPort.Candidate> candidates, CallControl control) {
        return List.of();
    }
    Emotion emotion(Input input, CallControl control);
}
