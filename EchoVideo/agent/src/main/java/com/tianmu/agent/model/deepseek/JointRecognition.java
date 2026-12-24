package com.tianmu.agent.model.deepseek;

import com.fasterxml.jackson.databind.JsonNode;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.preparation.IntentCandidateCatalog;
import com.tianmu.agent.preparation.PreparationModelPort.*;
import java.util.*;

/** Strict wire format. Invalid selections or fields never become executable defaults. */
final class JointRecognition {
    private static final Set<String> FIELDS=Set.of("primary","related","issue","missingFields","question","rewrite","emotion");
    private JointRecognition() {}
    static Joint parse(Input input,JsonNode value,boolean enabled) {
        var keys=new HashSet<String>();
        value.fieldNames().forEachRemaining(keys::add);
        if(!FIELDS.containsAll(keys))throw new IllegalArgumentException("Unknown joint field");
        keys.add("emotion");
        if(!value.isObject() || !keys.equals(FIELDS) || !value.path("primary").isTextual()
                || !value.path("issue").isTextual())throw new MalformedJoint();
        var goal=IntentCandidateCatalog.validate(input,new IntentRecognition(Intent.UNKNOWN,
                value.get("primary").textValue(),list(value.get("related")),input.intentCandidates()));
        var issue=ClarificationIssue.valueOf(value.get("issue").textValue());
        var missing=list(value.get("missingFields"));
        var question=value.get("question");
        boolean clarify=issue!=ClarificationIssue.NONE;
        if(missing.size()>4 || !value.get("rewrite").isNull() || issue==ClarificationIssue.UNSPECIFIED
                || (issue==ClarificationIssue.MISSING_FIELDS)!=!missing.isEmpty()
                || (clarify ? !question.isTextual() || question.asText().isBlank()
                    || question.asText().codePointCount(0,question.asText().length())>160 : !question.isNull()))
            throw new IllegalArgumentException("Inconsistent clarification");
        var understanding=new Understanding(clarify,question.textValue(),Map.of(),null,issue,missing);
        Emotion emotion=Emotion.UNKNOWN;
        boolean invalid=false;
        if(enabled) {
            try { emotion=Emotion.valueOf(value.path("emotion").asText("")); }
            catch(IllegalArgumentException ignored) { invalid=true; }
        }
        return new Joint(goal,understanding,emotion,invalid);
    }
    private static List<String> list(JsonNode values) {
        if(!values.isArray())throw new MalformedJoint();
        if(values.size()>4)throw new IllegalArgumentException("Too many selections");
        var result=new ArrayList<String>();
        for(var item:values) {
            if(!item.isTextual() || item.textValue().isBlank())throw new MalformedJoint();
            result.add(item.textValue());
        }
        return List.copyOf(result);
    }
}
