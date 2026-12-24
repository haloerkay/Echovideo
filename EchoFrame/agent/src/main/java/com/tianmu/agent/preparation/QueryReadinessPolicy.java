package com.tianmu.agent.preparation;

import com.tianmu.agent.core.PreparationTypes.*;
import java.util.Optional;

/** Deterministic business prerequisites supplement probabilistic model classification. Never grants access. */
public interface QueryReadinessPolicy {
    enum State { NOT_APPLICABLE, APPLIES_READY, BLOCKED, REVIEW, UNKNOWN }
    record Readiness(State state,String reason,Optional<Clarification> question) {}
    Optional<Clarification> validate(Input input);
    default Readiness assess(Input input) {
        var question=validate(input).filter(Clarification::required);
        return new Readiness(question.isPresent()?State.REVIEW:State.UNKNOWN,"UNCLASSIFIED_VALIDATOR",question);
    }
}
