package com.tianmu.agent.runtime.spi;

import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PendingOperation;
import com.tianmu.agent.core.StopReason;
import com.tianmu.agent.core.TaskTypes.PreparedTask;
import java.util.*;

/** Pure whole-ledger decision. An eligible proposal still passes the transactional delivery boundary. */
public interface CompletionEvaluator {
    record ArtifactReceipt(String artifactId, String evidenceId, String url) {}

    record Input(PreparedTask task,List<ToolExchange> exchanges,Set<ArtifactReceipt> verifiedArtifacts,
                 Answer answerProposal,String clarificationProposal,StopReason proposalReason,Map<String,Evidence> evidence,
                 com.tianmu.agent.core.CallPolicy policy) {
        public Input(PreparedTask task,List<ToolExchange> exchanges,Set<ArtifactReceipt> verifiedArtifacts,
                     Answer answer,String question,StopReason reason,Map<String,Evidence> evidence) {
            this(task,exchanges,verifiedArtifacts,answer,question,reason,evidence,null);
        }
        public Input(PreparedTask task,List<ToolExchange> exchanges,Set<ArtifactReceipt> verifiedArtifacts,Answer answerProposal,String clarificationProposal,StopReason proposalReason){this(task,exchanges,verifiedArtifacts,answerProposal,clarificationProposal,proposalReason,Map.of());}
        public Input(PreparedTask task,List<ToolExchange> exchanges,Set<ArtifactReceipt> verifiedArtifacts){this(task,exchanges,verifiedArtifacts,null,null,StopReason.ANSWER);}
        public Set<String> registeredArtifacts() {
            return verifiedArtifacts.stream().map(ArtifactReceipt::evidenceId).collect(java.util.stream.Collectors.toUnmodifiableSet());
        }
        public Input { exchanges=List.copyOf(exchanges);verifiedArtifacts=Set.copyOf(verifiedArtifacts);evidence=Map.copyOf(evidence); }
    }
    sealed interface Decision permits Continue,Await,Deliver,Clarify,Reject {}
    record Continue(String reason) implements Decision {}
    record Await(PendingOperation operation) implements Decision {}
    record Deliver(Answer draft,StopReason reason) implements Decision {}
    record Clarify(String question) implements Decision {}
    record Reject(String code) implements Decision {}
    Decision evaluate(Input input);
}
