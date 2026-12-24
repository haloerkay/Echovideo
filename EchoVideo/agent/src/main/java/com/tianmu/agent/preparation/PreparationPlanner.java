package com.tianmu.agent.preparation;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.PreparationTypes.Strategy;
import java.util.regex.Pattern;

/** Positive, deliberately narrow grammar. Unknown, mixed or transformed requests retain recognition. */
public final class PreparationPlanner {
    public record RoutingFacts(String original,String query,String task,TurnScope scope,
                               QueryReadinessPolicy.Readiness readiness,boolean protectedContent) {}
    public record Plan(Strategy strategy,String reason) {}
    private static final String CONCEPT="(?:电影(?:中)?的)?(?:长镜头|蒙太奇|景深|构图|分镜|运镜|转场|特写|推镜头|拉镜头|跳切|对白|帧率|光圈|焦距)";
    private static final Pattern DEFINITION=Pattern.compile(
            "(?:换个话题[，,]?)?(?:请)?(?:用一句话)?(?:(?:解释(?:一下)?|什么是|介绍一下|科普一下)"+CONCEPT+
            "|"+CONCEPT+"(?:是什么|是什么意思))(?:[，,]?(?:控制在)?[1-9][0-9]{0,2}字以内)?[。？?]?");
    private static final String DATE="(?:昨天|[0-9]{4}-[0-9]{2}-[0-9]{2})";
    private static final Pattern METRIC=Pattern.compile("(?:请)?(?:查询|统计|查一下)?视频[0-9]+"+DATE+"的?弹幕(?:数|数量|有多少条)[。？?]?");
    // Only a complete, affirmative single metric followed solely by explicit exclusions.
    // Never remove a free-form negative clause or turn a prohibition into a positive goal.
    private static final String EXCLUDE="(?:不要|不用|无需|不需要|别)(?:再)?(?:生成报告|制作报告|输出报告|写报告|发送?弹幕|发布弹幕|发送?评论|发布评论)";
    private static final Pattern RESTRICTED=Pattern.compile("(.+?)[，,；;]"+EXCLUDE+"(?:[，,；;、]?(?:也|并且|并|和)?"+EXCLUDE+")?[。！？?]?");
    static String metricGoal(String text) {
        var m=RESTRICTED.matcher(text.strip());
        return m.matches() && METRIC.matcher(m.group(1)).matches()?m.group(1):text;
    }
    private static final Pattern INVALID=Pattern.compile("(?:请)?(?:查询|统计)视频[0-9]+(?:和视频[0-9]+)?"+DATE+"(?:和"+DATE+")?的?弹幕(?:数|数量)[。？?]?");
    public Plan plan(RoutingFacts facts) {
        if(facts.protectedContent() || !facts.original().equals(facts.query()) || facts.scope().explicitHistory()
                || facts.scope().resource()==TurnScope.Resource.LOOKUP || facts.scope().resource()==TurnScope.Resource.CONFLICT
                || facts.scope().topic()==TurnScope.Topic.CONTINUE || facts.scope().topic()==TurnScope.Topic.UNCERTAIN)
            return new Plan(Strategy.RECOGNIZE,"CONTEXT_REQUIRED");
        String text=metricGoal(facts.query()).strip();
        var check=facts.readiness();
        if(check.question().isPresent()) {
            if(check.state()==QueryReadinessPolicy.State.BLOCKED && INVALID.matcher(text).matches())
                return new Plan(Strategy.ASK,check.reason());
            return new Plan(Strategy.RECOGNIZE,"REVIEW_REQUIRED");
        }
        if("video.metric".equals(facts.task()) && check.state()==QueryReadinessPolicy.State.APPLIES_READY
                && METRIC.matcher(text).matches())return new Plan(Strategy.BOUND_TASK,"EXPLICIT_METRIC");
        if("unclassified".equals(facts.task()) && DEFINITION.matcher(text).matches())
            return new Plan(Strategy.KNOWLEDGE,"INDEPENDENT_DEFINITION");
        return new Plan(Strategy.RECOGNIZE,"UNRESOLVED");
    }
}
