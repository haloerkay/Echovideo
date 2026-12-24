package com.tianmu.agent.preparation;

import com.tianmu.agent.core.ResponsePlan;
import java.util.regex.Pattern;

/** Orthogonal to format. A detailed table can also have a strict length constraint. */
public record AnswerDemand(boolean detailed, boolean table, int groups, int minimum, int maximum, boolean brief) {
    private static final Pattern LOWER = Pattern.compile("(?:至少|不少于)\\s*([1-9][0-9]{0,5})\\s*个?字");

    public static AnswerDemand from(String text, ResponsePlan plan) {
        String q = ResponsePlanner.instructions(text);
        var lower = LOWER.matcher(q);
        return new AnswerDemand(q.matches("(?s).*(?:详细|深入|完整分析|系统讲解|展开讲|长文).*"),
                q.contains("表格") || q.contains("对比表"), plan.items(), lower.find() ? Integer.parseInt(lower.group(1)) : 0,
                plan.characters(), plan.sentences() > 0 || q.matches("(?s).*(?:简短|简洁|简要|精简|一句话|字以内|不超过|最多|至多).*"));
    }

    public boolean needsSpace() {
        return !brief && maximum == 0 && (minimum >= 800 || detailed && (table || groups >= 2 || minimum > 0));
    }
}
