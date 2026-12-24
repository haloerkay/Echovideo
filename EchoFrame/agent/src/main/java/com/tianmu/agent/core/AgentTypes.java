package com.tianmu.agent.core;

import java.time.*;
import java.util.*;
import com.tianmu.agent.core.TaskTypes.PreparedTask;
import com.tianmu.agent.core.PreparationTypes.*;

/** Shared contracts. Business adapters and model adapters depend on these types. */
public final class AgentTypes {
    private AgentTypes() {}
    public enum Status { QUEUED, RUNNING, WAITING_OPERATION, SUCCEEDED, NEEDS_INPUT, FAILED, CANCELLED }
    public enum Kind { TOOL, ANSWER, CLARIFY }
    /** videoIds are creator grants; readableVideoIds also includes published content. */
    public record AccessScope(String tenantId, String userId, Set<Long> videoIds, String authorizationRef, Set<Long> readableVideoIds) {
        public AccessScope(String tenantId, String userId, Set<Long> videoIds) { this(tenantId, userId, videoIds, "", videoIds); }
        public AccessScope(String tenantId, String userId, Set<Long> videoIds, String authorizationRef) { this(tenantId, userId, videoIds, authorizationRef, videoIds); }
        public AccessScope {
            videoIds = Set.copyOf(videoIds);
            // Old persisted scopes contained only owner grants.
            readableVideoIds = readableVideoIds == null ? videoIds : Set.copyOf(readableVideoIds);
            if (!readableVideoIds.containsAll(videoIds)) throw new IllegalArgumentException("Creator grants must be readable");
            authorizationRef = authorizationRef == null ? "" : authorizationRef;
        }
        public boolean covers(AccessScope required) {
            return tenantId.equals(required.tenantId) && userId.equals(required.userId)
                    && videoIds.containsAll(required.videoIds) && readableVideoIds.containsAll(required.readableVideoIds);
        }
    }
    public record ToolCall(String name, Map<String, Object> arguments, String providerCallId,String providerGroupId,String assistantText,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) String reasoningContent) {
        public ToolCall(String name,Map<String,Object> arguments,String id,String group,String text){this(name,arguments,id,group,text,null);}
        public ToolCall(String name,Map<String,Object> arguments,String id,String group) {this(name,arguments,id,group,"");}
        public ToolCall(String name,Map<String,Object> arguments) { this(name,arguments,null,null); }
        public ToolCall(String name,Map<String,Object> arguments,String id) { this(name,arguments,id,null); }
        public ToolCall { arguments = ImmutablePayload.map(arguments);assistantText=assistantText==null?"":assistantText;if(assistantText.length()>8000 || reasoningContent!=null && reasoningContent.length()>131072)throw new IllegalArgumentException("Assistant tool text exceeds limit"); }
    }
    public record AnswerNote(String label, String text, Instant updatedAt, String timezone) {}
    public record Answer(String text, List<String> evidenceIds, List<AnswerNote> dataNotes,
                         @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_DEFAULT)
                         boolean userOnlyText) {
        public Answer(String text, List<String> evidenceIds) { this(text, evidenceIds, List.of()); }
        public Answer(String text, List<String> evidenceIds, List<AnswerNote> dataNotes) {
            this(text, evidenceIds, dataNotes, false);
        }
        public Answer {
            evidenceIds = List.copyOf(evidenceIds);
            dataNotes = dataNotes == null ? List.of() : List.copyOf(dataNotes);
        }
        public String modelText() {
            return userOnlyText ? "已向用户展示上次报告中关键词命中的原话与可核实的回复上文。" : text;
        }
    }
    public record Decision(Kind kind, ToolCall call, Answer answer, String clarification,List<ToolCall> additionalCalls) {
        public Decision(Kind kind,ToolCall call,Answer answer,String clarification) { this(kind,call,answer,clarification,List.of()); }
        public Decision { additionalCalls=List.copyOf(additionalCalls); }
        public static Decision tool(String name, Map<String, Object> arguments) {
            return new Decision(Kind.TOOL, new ToolCall(name, arguments), null, null);
        }
        public static Decision answer(String text, List<String> evidenceIds) {
            return new Decision(Kind.ANSWER, null, new Answer(text, evidenceIds), null);
        }
        public static Decision clarify(String text) {
            return new Decision(Kind.CLARIFY, null, null, text);
        }
    }
    public record CapabilitySummary(String name, String description) {}
    public record ToolOrder(List<String> publicTools, List<String> skillTools) {
        public ToolOrder {
            publicTools = List.copyOf(publicTools);
            skillTools = List.copyOf(skillTools);
        }
        public static ToolOrder empty() { return new ToolOrder(List.of(), List.of()); }
    }
    public record CapabilityDirectory(List<CapabilitySummary> publicTools, List<CapabilitySummary> skills,
                                      @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) ToolOrder toolOrder) {
        public CapabilityDirectory(List<CapabilitySummary> publicTools, List<CapabilitySummary> skills) {
            this(publicTools, skills, null);
        }
        public CapabilityDirectory {
            publicTools = List.copyOf(publicTools);
            skills = List.copyOf(skills);
        }
        public static CapabilityDirectory empty() { return new CapabilityDirectory(List.of(), List.of()); }
    }
    public record ModelContext(String message, LocalDate businessDate, AccessScope scope,
                               Set<String> activeSkills, List<ToolResult> observations,
                               List<ToolDefinition> availableTools, int remainingSteps,
                               boolean finalizing, String systemDirective, PreparedRequest preparation, PreparedTask task, MemoryTypes.View memory, List<ToolExchange> exchanges, ReportTaskState reportState,
                               CapabilityDirectory capabilities, ModelInstructions instructions) {
        public ModelContext(String message, LocalDate date, AccessScope scope, Set<String> skills, List<ToolResult> results,
                            List<ToolDefinition> tools, int remaining, boolean finalizing, String directive,
                            PreparedRequest preparation, PreparedTask task, MemoryTypes.View memory, List<ToolExchange> exchanges,
                            ReportTaskState reportState, CapabilityDirectory capabilities) {
            this(message, date, scope, skills, results, tools, remaining, finalizing, directive, preparation, task, memory,
                    exchanges, reportState, capabilities, ModelInstructions.automatic());
        }
        public ModelContext(String message, LocalDate date, AccessScope scope, Set<String> skills, List<ToolResult> results,
                            List<ToolDefinition> tools, int remaining, boolean finalizing, String directive,
                            PreparedRequest preparation, PreparedTask task, MemoryTypes.View memory, List<ToolExchange> exchanges, ReportTaskState reportState) {
            this(message,date,scope,skills,results,tools,remaining,finalizing,directive,preparation,task,memory,exchanges,reportState,CapabilityDirectory.empty());
        }
        public ModelContext(String message,LocalDate date,AccessScope scope,Set<String> skills,List<ToolResult> results,
                            List<ToolDefinition> tools,int remaining,boolean finalizing,String directive,PreparedRequest preparation,PreparedTask task,MemoryTypes.View memory,List<ToolExchange> exchanges) {
            this(message,date,scope,skills,results,tools,remaining,finalizing,directive,preparation,task,memory,exchanges,null);
        }
        public ModelContext(String message,LocalDate date,AccessScope scope,Set<String> skills,List<ToolResult> results,
                            List<ToolDefinition> tools,int remaining,boolean finalizing,String directive,PreparedRequest preparation,PreparedTask task,MemoryTypes.View memory) {
            this(message,date,scope,skills,results,tools,remaining,finalizing,directive,preparation,task,memory,List.of());
        }
        public ModelContext(String message, LocalDate date, AccessScope scope, Set<String> skills,
                            List<ToolResult> results, List<ToolDefinition> tools, int remaining, boolean finalizing, String directive, PreparedRequest preparation, PreparedTask task) {
            this(message, date, scope, skills, results, tools, remaining, finalizing, directive, preparation, task, MemoryTypes.View.empty());
        }
        public ModelContext(String message, LocalDate date, AccessScope scope, Set<String> skills,
                            List<ToolResult> results, List<ToolDefinition> tools, int remaining, boolean finalizing, String directive, PreparedRequest preparation) {
            this(message, date, scope, skills, results, tools, remaining, finalizing, directive, preparation, null);
        }
        public ModelContext(String message, LocalDate date, AccessScope scope, Set<String> skills,
                            List<ToolResult> results, List<ToolDefinition> tools, int remaining, boolean finalizing, String directive) {
            this(message, date, scope, skills, results, tools, remaining, finalizing, directive, null);
        }
        public ModelContext(String message, LocalDate date, AccessScope scope, Set<String> skills,
                            List<ToolResult> results, List<ToolDefinition> tools, int remaining) {
            this(message, date, scope, skills, results, tools, remaining, false, "");
        }
        public ModelContext {
            activeSkills = Set.copyOf(activeSkills);
            observations = List.copyOf(observations);
            availableTools = List.copyOf(availableTools);
            exchanges = List.copyOf(exchanges);
            capabilities = Objects.requireNonNull(capabilities);
            instructions = Objects.requireNonNullElse(instructions, ModelInstructions.automatic());
            if ((instructions.toolChoice() != ModelInstructions.ToolChoice.AUTO || instructions.parallelToolCalls())
                    && (finalizing || availableTools.isEmpty()))
                throw new AgentException("INVALID_DECISION", "Tool instructions need an active tool catalog");
            if (instructions.toolChoice() == ModelInstructions.ToolChoice.REQUIRE_NAMED) {
                String required = instructions.toolName();
                if (availableTools.stream().noneMatch(tool -> tool.name().equals(required)))
                    throw new AgentException("INVALID_DECISION", "Required tool is not exposed");
            }
        }
        public ModelContext restrictTo(String name,ModelInstructions options) {
            var allowed=availableTools.stream().filter(t->t.name().equals(name)).toList();
            if(allowed.size()!=1 || finalizing || instructions.toolChoice()!=ModelInstructions.ToolChoice.AUTO)
                throw new AgentException("INVALID_DECISION","Invalid tool restriction");
            var directory=new CapabilityDirectory(capabilities.publicTools().stream().filter(t->t.name().equals(name)).toList(),List.of());
            return new ModelContext(message,businessDate,scope,activeSkills,observations,allowed,remainingSteps,
                    false,systemDirective,preparation,task,memory,exchanges,reportState,directory,options);
        }
        public ModelContext withCapabilities(CapabilityDirectory directory) {
            return new ModelContext(message,businessDate,scope,activeSkills,observations,availableTools,remainingSteps,
                    finalizing,systemDirective,preparation,task,memory,exchanges,reportState,directory,instructions);
        }
        public ModelContext withInstructions(ModelInstructions value) {
            return new ModelContext(message,businessDate,scope,activeSkills,observations,availableTools,remainingSteps,
                    finalizing,systemDirective,preparation,task,memory,exchanges,reportState,capabilities,value);
        }
    }
    public record ToolExchange(ToolCall call,ToolResult result) {}
    public record ToolDefinition(String name, String description, Map<String, Object> inputSchema) {
        public ToolDefinition { inputSchema = ImmutablePayload.map(inputSchema); }
    }
    public record ToolResult(String tool, Map<String, Object> data, String evidenceId, Answer terminalAnswer, PendingOperation pending, String terminalClarification,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_EMPTY) List<String> additionalEvidenceIds) {
        public ToolResult(String tool,Map<String,Object> data,String evidenceId,Answer answer,PendingOperation pending,String clarification){this(tool,data,evidenceId,answer,pending,clarification,List.of());}
        public ToolResult(String tool,Map<String,Object> data,String evidenceId,Answer answer,PendingOperation pending){this(tool,data,evidenceId,answer,pending,null);}
        public ToolResult(String tool,Map<String,Object> data,String evidenceId,Answer answer){this(tool,data,evidenceId,answer,null);}
        public ToolResult(String tool, Map<String, Object> data, String evidenceId) { this(tool, data, evidenceId, null); }
        public ToolResult {
            data = ImmutablePayload.map(data);
            additionalEvidenceIds=additionalEvidenceIds==null?List.of():List.copyOf(additionalEvidenceIds);
            if(additionalEvidenceIds.size()>9 || additionalEvidenceIds.stream().anyMatch(id->id==null || id.isBlank())
                    || !additionalEvidenceIds.isEmpty() && (evidenceId==null || pending!=null || terminalClarification!=null))
                throw new IllegalArgumentException("Invalid additional evidence references");
            if(pending!=null && (terminalAnswer!=null || evidenceId!=null || terminalClarification!=null))throw new IllegalArgumentException("Pending operation cannot claim evidence or delivery");
            if(terminalClarification!=null && (terminalClarification.isBlank() || terminalClarification.length()>2000 || terminalAnswer!=null || evidenceId!=null))throw new IllegalArgumentException("Invalid terminal clarification");
        }
        public ToolResult withData(Map<String, Object> value) { return new ToolResult(tool, value, evidenceId, terminalAnswer, pending, terminalClarification,additionalEvidenceIds); }
        public List<String> allEvidenceIds(){var ids=new LinkedHashSet<String>();if(evidenceId!=null)ids.add(evidenceId);ids.addAll(additionalEvidenceIds);return List.copyOf(ids);}
    }
    public record Skill(String name, String version, String description,
                        String instructions, Set<String> tools) {
        public Skill { tools = Set.copyOf(tools); }
    }
    public record MetricQuery(long videoId, LocalDate date, String metric) {}
    public record MetricData(long videoId, LocalDate date, String metric, long value,
                             String metricVersion, String source, Instant dataAsOf,
                             String timezone, boolean complete, boolean demo) {}
    public record Evidence(String id, UUID runId, AccessScope owner, MetricData data, DanmakuTypes.Dataset analysis,
                           com.tianmu.agent.core.VideoContent.Facts videoContent, VideoComments.Dataset comments,ReportCheckpoint reportCheckpoint, FeedbackAnalysis.Binding feedback,LookupFacts lookup,TranscriptContent.Facts transcript) {
        public Evidence(String id,UUID runId,AccessScope owner,MetricData data,DanmakuTypes.Dataset analysis,VideoContent.Facts video,VideoComments.Dataset comments,ReportCheckpoint checkpoint,FeedbackAnalysis.Binding feedback,LookupFacts lookup){this(id,runId,owner,data,analysis,video,comments,checkpoint,feedback,lookup,null);}
        public Evidence(String id,UUID runId,AccessScope owner,MetricData data,DanmakuTypes.Dataset analysis,VideoContent.Facts video,VideoComments.Dataset comments,ReportCheckpoint checkpoint,FeedbackAnalysis.Binding feedback){this(id,runId,owner,data,analysis,video,comments,checkpoint,feedback,null);}
        public Evidence(String id,UUID runId,AccessScope owner,MetricData data,DanmakuTypes.Dataset analysis,VideoContent.Facts video,VideoComments.Dataset comments,ReportCheckpoint checkpoint){this(id,runId,owner,data,analysis,video,comments,checkpoint,null);}
        public Evidence(String id,UUID runId,AccessScope owner,MetricData data,DanmakuTypes.Dataset analysis,VideoContent.Facts video,VideoComments.Dataset comments){this(id,runId,owner,data,analysis,video,comments,null);}
        public Evidence(String id, UUID runId, AccessScope owner, MetricData data, DanmakuTypes.Dataset analysis, VideoContent.Facts video) {
            this(id, runId, owner, data, analysis, video, null);
        }
        public Evidence(String id, UUID runId, AccessScope owner, MetricData data) { this(id, runId, owner, data, null, null); }
        public Evidence(String id, UUID runId, AccessScope owner, MetricData data, DanmakuTypes.Dataset analysis) { this(id, runId, owner, data, analysis, null); }
        public Evidence {
            if ((data == null ? 0 : 1) + (analysis == null ? 0 : 1) + (videoContent == null ? 0 : 1) + (comments == null ? 0 : 1) + (reportCheckpoint==null?0:1) + (feedback==null?0:1) + (lookup==null?0:1) + (transcript==null?0:1) != 1)
                throw new IllegalArgumentException("Evidence must contain exactly one fact type");
        }
        public Object facts() { return transcript!=null?transcript:lookup!=null?lookup:feedback!=null?feedback:reportCheckpoint!=null?reportCheckpoint:comments != null ? comments : videoContent != null ? videoContent : analysis == null ? data : analysis; }
    }
    public record Event(long sequence, String type, Object data, Instant at) {}
    public record Snapshot(UUID runId, Status status, Instant createdAt, int steps,
                           Answer answer, String clarification, String errorCode, String traceId,
                           StopReason stopReason, int modelCalls, Route route, String faqId, String faqVersion, PreparedRequest preparation, PreparedTask task,
                           int preparationCalls, int totalModelCalls, UUID sessionId, long turnSeq, PendingOperation operation, int backgroundModelCalls, @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) ExecutionPolicySnapshot executionPolicy) {
    public Snapshot(UUID runId, Status status, Instant createdAt, int steps,
                           Answer answer, String clarification, String errorCode, String traceId,
                           StopReason stopReason, int modelCalls, Route route, String faqId, String faqVersion, PreparedRequest preparation, PreparedTask task,
                           int preparationCalls, int totalModelCalls, UUID sessionId, long turnSeq, PendingOperation operation, int backgroundModelCalls) { this(runId,status,createdAt,steps,answer,clarification,errorCode,traceId,stopReason,modelCalls,route,faqId,faqVersion,preparation,task,preparationCalls,totalModelCalls,sessionId,turnSeq,operation,backgroundModelCalls,null); }

        public Snapshot { if(backgroundModelCalls<0)throw new IllegalArgumentException("Invalid background call count"); }
        public Snapshot(UUID runId,Status status,Instant createdAt,int steps,Answer answer,String clarification,String errorCode,String traceId,
                        StopReason stopReason,int modelCalls,Route route,String faqId,String faqVersion,PreparedRequest preparation,PreparedTask task,
                        int preparationCalls,int totalModelCalls,UUID sessionId,long turnSeq,PendingOperation operation){this(runId,status,createdAt,steps,answer,clarification,errorCode,traceId,stopReason,modelCalls,route,faqId,faqVersion,preparation,task,preparationCalls,totalModelCalls,sessionId,turnSeq,operation,0);}
        public Snapshot(UUID runId,Status status,Instant createdAt,int steps,Answer answer,String clarification,String errorCode,String traceId,
                        StopReason stopReason,int modelCalls,Route route,String faqId,String faqVersion,PreparedRequest preparation,PreparedTask task,
                        int preparationCalls,int totalModelCalls,UUID sessionId,long turnSeq){this(runId,status,createdAt,steps,answer,clarification,errorCode,traceId,stopReason,modelCalls,route,faqId,faqVersion,preparation,task,preparationCalls,totalModelCalls,sessionId,turnSeq,null);}
    }
    public static boolean terminal(Status status) {
        return status != Status.QUEUED && status != Status.RUNNING && status != Status.WAITING_OPERATION;
    }
}
