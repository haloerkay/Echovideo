package com.tianmu.agent.application;

import com.tianmu.agent.core.ReportTaskState;
import com.tianmu.agent.core.AgentTypes.ToolCall;
import com.tianmu.agent.preparation.PreparationPolicy;
import com.tianmu.agent.preparation.VideoDiscovery;
import com.tianmu.agent.core.CallIntent;
import com.tianmu.agent.core.ResponsePlan;
import com.tianmu.agent.core.TurnScope;
import com.tianmu.agent.preparation.AnswerDemand;
import com.tianmu.agent.core.ModelInstructions;
import com.tianmu.agent.core.AgentTypes.ModelContext;
import com.tianmu.agent.runtime.spi.TaskExecutionPolicy;
import org.springframework.stereotype.Component;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

@Component
public final class BusinessTaskExecutionPolicy implements TaskExecutionPolicy {
    private static final String REPORT_SKILL = "audience-report";
    private static final Set<String> REPORT_TOOLS = Set.of("read_skill", "ask_clarification", "read_result",
            "prepare_feedback_materials", "analyze_video_content", "generate_feedback_report");
    private final boolean reportRouting;

    public BusinessTaskExecutionPolicy() { this.reportRouting = false; }
    @org.springframework.beans.factory.annotation.Autowired
    public BusinessTaskExecutionPolicy(PreparationPolicy preparation) {
        this.reportRouting = preparation.reportExecutionAcceleration();
    }

    @Override
    public java.util.Optional<String> repeatedReadQuestion(ModelContext context, com.tianmu.agent.core.AgentTypes.ToolCall call) {
        if(context.task()==null || !"resource.lookup".equals(context.task().specification().type())
                || !java.util.Set.of("read_history","read_result","search_my_videos","read_report").contains(call.name()))
            return java.util.Optional.empty();
        return java.util.Optional.of("没有找到新的可用信息。请补充视频编号、准确标题或报告链接。");
    }
    @Override
    public java.util.Optional<com.tianmu.agent.core.AgentTypes.ToolCall> initialSkill(
            ModelContext c, java.util.Map<String,String> resources) {
        if (c.task()==null || c.finalizing() || !c.exchanges().isEmpty() || !c.observations().isEmpty()
                || !c.activeSkills().isEmpty() || c.capabilities()==null || c.preparation()==null
                || c.preparation().decision()==null
                || c.preparation().decision().scope().resource()==TurnScope.Resource.CONFLICT
                || c.preparation().decision().scope().explicitHistory()
                || c.instructions().toolChoice()!=ModelInstructions.ToolChoice.AUTO
                || !c.instructions().requiredAction().isBlank() || c.remainingSteps()<3) return java.util.Optional.empty();
        var task=c.task().specification();
        var data=task.conditions();
        if (!"video.metric".equals(task.type()) || task.analysis()==null || task.analysis().reportRequired()
                || !data.keySet().equals(java.util.Set.of("video_id","date","metric"))
                || !"bullet_count".equals(data.get("metric"))
                || !String.valueOf(data.get("video_id")).matches("[1-9][0-9]*")
                || !String.valueOf(data.get("date")).matches("[0-9]{4}-[0-9]{2}-[0-9]{2}")
                || !resources.keySet().containsAll(java.util.Set.of("skill:video-metrics","tool:read_skill","tool:query_video_metrics"))
                || c.capabilities().skills().stream().filter(s->"video-metrics".equals(s.name())).count()!=1
                || c.availableTools().stream().noneMatch(t->"read_skill".equals(t.name()))) return java.util.Optional.empty();
        try { java.time.LocalDate.parse(data.get("date").toString()); }
        catch (java.time.DateTimeException invalid) { return java.util.Optional.empty(); }
        return java.util.Optional.of(new com.tianmu.agent.core.AgentTypes.ToolCall(
                "read_skill",java.util.Map.of("name","video-metrics")));
    }

    @Override
    public CallIntent callIntent(ModelContext c) {
        var req = c.preparation();
        var plan = ResponsePlan.of(req);
        if (plan == null || c.task() == null || !"conversation".equals(c.task().specification().type())
                || c.finalizing() || c.reportState() != null || !c.activeSkills().isEmpty()
                || !c.exchanges().isEmpty() || !c.observations().isEmpty()
                || c.instructions().toolChoice() != ModelInstructions.ToolChoice.AUTO
                || !c.instructions().requiredAction().isEmpty()) return CallIntent.PROTECTED;
        var scope = req.decision().scope();
        if (scope.explicitHistory() || scope.resource() == TurnScope.Resource.CONFLICT
                || scope.topic() == TurnScope.Topic.UNCERTAIN) return CallIntent.PROTECTED;
        boolean limited = c.availableTools().stream().allMatch(t -> "ask_clarification".equals(t.name()));
        if (limited && req.light() && plan.simpleDefinition()) return CallIntent.DEFINITION;
        // Only the coverage gate sets a follow-up override. The projection rechecks source preservation.
        if (limited && !c.availableTools().isEmpty() && c.instructions().reasoning() != null
                && (plan.need() == ResponsePlan.Need.TOPIC || plan.need() == ResponsePlan.Need.PRIOR_ANSWER)
                && plan.mode() == ResponsePlan.Mode.BRIEF && plan.items() == 0)
            return CallIntent.REWRITE;
        if (scope.resource() == TurnScope.Resource.NONE && (scope.topic() == TurnScope.Topic.NEW
                || scope.topic() == TurnScope.Topic.RESET) && (plan.need() == ResponsePlan.Need.UNCERTAIN
                || plan.need() == ResponsePlan.Need.NONE) && (plan.mode() == ResponsePlan.Mode.STRUCTURED
                || plan.mode() == ResponsePlan.Mode.EXTENDED)
                && c.availableTools().stream().allMatch(t -> java.util.Set.of("read_skill","ask_clarification").contains(t.name()))
                && AnswerDemand.from(req.originalQuery(), plan).needsSpace()) return CallIntent.LONG_ANSWER;
        return CallIntent.PROTECTED;
    }

    @Override
    public boolean clarificationOnly(ModelContext context,com.tianmu.agent.core.AdaptivePolicy.Performance policy){
        var assessment=com.tianmu.agent.model.ContextAssessment.evaluate(context);
        boolean ready=assessment.action()==com.tianmu.agent.model.ContextAssessment.Action.ANSWER_READY
                && context.availableTools().stream().anyMatch(t->"ask_clarification".equals(t.name()));
        boolean narrow=ready && policy.sufficiency()==com.tianmu.agent.core.AdaptivePolicy.Dynamic.ENFORCE;
        com.tianmu.agent.harness.trace.TraceAttributes.apply(io.opentelemetry.api.trace.Span.current(),java.util.Map.of(
                "context.coverage",assessment.coverage().name(),"context.coverage_reason",assessment.reason(),
                "context.coverage_action",assessment.action().name(),"context.older_available",assessment.older().name(),
                "context.sufficiency_mode",policy.sufficiency().name(),"context.tools_restricted",narrow));
        return narrow;
    }

    @Override
    public boolean coveredRead(ModelContext context, com.tianmu.agent.core.AgentTypes.ToolCall call) {
        if(context.task()==null || !"resource.lookup".equals(context.task().specification().type())
                || !"read_history".equals(call.name()) || context.exchanges().isEmpty())return false;
        var args=call.arguments();
        if(!java.util.Set.of("before","limit","query").containsAll(args.keySet())
                || !(args.getOrDefault("query","") instanceof String query)
                || query.length()>80 || !query.isEmpty() && query.isBlank())return false;
        long cursor=positive(args.getOrDefault("before",Long.MAX_VALUE));
        long limit=positive(args.getOrDefault("limit",4));
        if(cursor<1 || limit<1 || limit>10)return false;
        // Only an actual, complete, exhausted page covers every older cursor for the same filter.
        // Never use an incomplete result, a compressed view or another run as evidence.
        for(var x:context.exchanges()) {
            if(!call.name().equals(x.call().name()) || !call.name().equals(x.result().tool()))continue;
            var page=x.result().data();
            if(page.containsKey("error_code") || !Boolean.FALSE.equals(page.get("more_available"))
                    || !(page.get("messages") instanceof java.util.List<?> messages)
                    || !messages.stream().allMatch(m->m instanceof java.util.Map<?,?> row
                        && Boolean.FALSE.equals(row.get("truncated"))))continue;
            var prior=x.call().arguments();
            if(query.equals(prior.getOrDefault("query",""))
                    && cursor<=positive(prior.getOrDefault("before",Long.MAX_VALUE)))return true;
        }
        return false;
    }
    private static long positive(Object value) {
        if(value instanceof Integer || value instanceof Long)return ((Number)value).longValue();
        return -1;
    }

    public int maxTurns(Input input,int configured) {
        return AnalysisExecutionPolicy.maxTurns(input.task()==null?null:input.task().specification(),configured,input.modelCallLimit());
    }
    public ReportTaskState project(Input input) { return new ReportTaskStateView(input).build(); }

    @Override public Optional<ToolCall> initialTool(Input input) {
        if (scopedReport(input)) return Optional.of(new ToolCall("read_skill", Map.of("name", REPORT_SKILL)));
        var task = input.task();
        if (ruleRoutingEnabled(input) && task != null && "resource.lookup".equals(task.specification().type())
                && Boolean.TRUE.equals(task.specification().conditions().get("report_reference_required"))) {
            return Optional.of(new ToolCall("read_skill", Map.of("name", "resource-discovery")));
        }
        return Optional.empty();
    }

    @Override public boolean presentTool(Input input, Set<String> activeSkills, String name) {
        return !activeSkills.contains(REPORT_SKILL) || !scopedReport(input) || REPORT_TOOLS.contains(name);
    }

    @Override public boolean presentSkill(Input input, Set<String> activeSkills, String name) {
        return !activeSkills.contains(REPORT_SKILL) || !scopedReport(input) || REPORT_SKILL.equals(name);
    }

    private boolean ruleRoutingEnabled(Input input) {
        return input.acceptedPolicy() == null ? reportRouting : input.acceptedPolicy().timeouts().reportAccelerationEnabled();
    }

    private boolean scopedReport(Input input) {
        var task = input.task();
        return ruleRoutingEnabled(input) && task != null && "audience.report".equals(task.specification().type())
                && task.specification().reading() != null && task.specification().reading().reportRequired()
                && !task.specification().reading().textSources().isEmpty()
                && !VideoDiscovery.historicalReport(task.originalQuery())
                && task.resourceVersions().containsKey(TaskAssembler.COMPRESSION_RESOURCE);
    }

    @Override
    public ModelInstructions modelInstructions(ModelContext context) {
        if (context.finalizing() || context.availableTools().isEmpty()) return ModelInstructions.automatic();
        if (context.task() != null && "creator.draft".equals(context.task().specification().type()))
            return ModelInstructions.requireAny();
        return ResourceSelection.modelInstructions(context);
    }
}
