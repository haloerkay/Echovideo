package com.tianmu.agent.runtime;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.CapabilityDirectory;
import com.tianmu.agent.core.AgentTypes.CapabilitySummary;
import com.tianmu.agent.core.AgentTypes.ToolCall;
import com.tianmu.agent.core.AgentTypes.ToolDefinition;
import com.tianmu.agent.core.AgentTypes.ToolExchange;
import com.tianmu.agent.core.AgentTypes.ToolOrder;
import com.tianmu.agent.core.AgentTypes.ToolResult;
import com.tianmu.agent.core.PendingOperation;
import com.tianmu.agent.runtime.store.*;
import java.util.*;

/** Host-owned mutable execution data. Tools receive a restricted facade instead. */
public final class ExecutionState {
    record Snapshot(Set<String> skills, List<ToolExchange> exchanges, ToolOrder toolOrder) {
        Snapshot {
            skills = Set.copyOf(skills);
            exchanges = List.copyOf(exchanges);
        }

        List<ToolResult> observations() { return exchanges.stream().map(ToolExchange::result).toList(); }
    }

    private final Set<String> activeSkills = new HashSet<>();
    private ToolOrder toolOrder;
    private final List<ToolExchange> exchanges = new ArrayList<>();
    private final EvidenceStore evidence;
    private final Set<String> readyReports = new HashSet<>();
    public synchronized boolean reportReady(String evidenceId) { return readyReports.add(evidenceId); }
    public synchronized boolean hasReport(String evidenceId) { return readyReports.contains(evidenceId); }
    public synchronized Set<String> artifactEvidence(){return Set.copyOf(readyReports);}
    public ExecutionState() { this(new InMemoryEvidenceStore()); }
    public ExecutionState(EvidenceStore evidence) { this.evidence = evidence; }
    public synchronized Set<String> activeSkills() { return Set.copyOf(activeSkills); }
    public synchronized void activateSkill(String name) { activeSkills.add(name); }
    public synchronized ToolOrder toolOrder() { return toolOrder; }
    public synchronized CapabilityDirectory orderTools(List<ToolDefinition> available, CapabilityDirectory directory) {
        Set<String> publicNames = new HashSet<>();
        directory.publicTools().forEach(tool -> publicNames.add(tool.name()));
        var publicTools = new TreeSet<String>();
        var skillTools = new TreeSet<String>();
        for (var tool : available)
            (publicNames.contains(tool.name()) ? publicTools : skillTools).add(tool.name());
        ToolOrder previous = toolOrder == null ? ToolOrder.empty() : toolOrder;
        toolOrder = new ToolOrder(retainAndAppend(previous.publicTools(), publicTools),
                retainAndAppend(previous.skillTools(), skillTools));
        return new CapabilityDirectory(directory.publicTools(), directory.skills(), toolOrder);
    }
    private static List<String> retainAndAppend(List<String> previous, Set<String> available) {
        var ordered = new LinkedHashSet<>(previous);
        ordered.retainAll(available);
        ordered.addAll(available);
        return List.copyOf(ordered);
    }
    public synchronized List<ToolResult> observations() { return exchanges.stream().map(ToolExchange::result).toList(); }
    public synchronized void observe(ToolCall call, ToolResult result) {
        requirePair(call, result);
        exchanges.add(new ToolExchange(call, result));
    }
    public synchronized List<ToolExchange> exchanges() { return List.copyOf(exchanges); }
    synchronized Snapshot snapshot() { return new Snapshot(activeSkills, exchanges, toolOrder); }

    private static void requirePair(ToolCall call, ToolResult result) {
        if (call == null || call.name() == null || call.name().isBlank() || result == null || !call.name().equals(result.tool()))
            throw new AgentException("INVALID_TOOL_RESULT", "Tool result must match its recorded call");
    }

    public synchronized void restore(PendingOperation.Continuation continuation){
        if(!exchanges.isEmpty())throw new IllegalStateException("Execution was already restored");
        continuation.exchanges().forEach(exchange -> requirePair(exchange.call(), exchange.result()));
        toolOrder = continuation.toolOrder();
        activeSkills.addAll(continuation.skills());
        exchanges.addAll(continuation.exchanges());
    }

    synchronized void rollbackOperation(Snapshot saved) {
        exchanges.clear();
        exchanges.addAll(saved.exchanges());
    }

    synchronized void completeOperations(PendingOperation pending, List<ToolResult> results) {
        var completed = List.copyOf(results);
        var matching=new LinkedHashMap<String,Integer>();
        for(int i=0;i<exchanges.size();i++)if(pending.equals(exchanges.get(i).result().pending())){
            if(matching.put(exchanges.get(i).call().name(),i)!=null)throw new IllegalStateException("Repeated pending tool name");
        }
        if(matching.isEmpty() || completed.size()!=matching.size() || completed.stream().map(ToolResult::tool).distinct().count()!=completed.size())throw new IllegalArgumentException("Incomplete operation group");
        for(var result:completed)if(!matching.containsKey(result.tool()) || result.pending()!=null || result.terminalAnswer()!=null || result.terminalClarification()!=null)throw new IllegalArgumentException("Invalid operation group result");
        for (var result : completed) {
            int index = matching.get(result.tool());
            exchanges.set(index, new ToolExchange(exchanges.get(index).call(), result));
        }
    }
    public EvidenceStore evidence() { return evidence; }
}
