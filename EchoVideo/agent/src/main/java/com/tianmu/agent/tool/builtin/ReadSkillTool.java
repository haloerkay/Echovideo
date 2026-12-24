package com.tianmu.agent.tool.builtin;

import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.skill.SkillCatalog;
import com.tianmu.agent.tool.*;
import org.springframework.stereotype.Component;
import java.util.*;

@Component
public class ReadSkillTool implements AgentTool {
    public String name() { return "read_skill"; }
    public int order() { return 20; }
    public Exposure exposure() { return Exposure.GENERAL; }
    public boolean canActivateSkills() { return true; }
    @SuppressWarnings("unchecked")
    public ToolDefinition describe(ToolDefinition declared, SkillCatalog skills) {
        Map<String, Object> schema = new LinkedHashMap<>(declared.inputSchema());
        Map<String, Object> properties = new LinkedHashMap<>((Map<String, Object>) schema.get("properties"));
        Map<String,Object> name = new LinkedHashMap<>((Map<String,Object>)properties.get("name"));
        name.put("enum", skills.names().stream().sorted().toList());
        properties.put("name", name);
        schema.put("properties", properties);
        return new ToolDefinition(name(), declared.description(), schema);
    }
    /** An undeclared reference is a correctable argument error, not a dead turn. */
    public ToolArguments.Validation preflight(ToolCall call, ToolContext context) {
        String skill = ToolArguments.text(call, "name");
        if (!call.arguments().containsKey("resource")) return new ToolArguments.Validation(List.of(), false);
        String resource = ToolArguments.text(call, "resource");
        boolean declared = context.skillResources(skill).stream()
                .anyMatch(item -> resource.equals(item.get("name")));
        return declared ? new ToolArguments.Validation(List.of(), false)
                : new ToolArguments.Validation(List.of(new ToolArguments.Issue("resource", ToolArguments.Problem.SKILL_RESOURCE)), false);
    }
    public ToolResult execute(ToolCall call, ToolContext context) {
        String skillName = ToolArguments.text(call, "name");
        if (call.arguments().containsKey("resource")) {
            int offset = call.arguments().containsKey("offset") ? Math.toIntExact(ToolArguments.integer(call, "offset")) : 0;
            int limit = call.arguments().containsKey("limit") ? Math.toIntExact(ToolArguments.integer(call, "limit")) : 2048;
            return new ToolResult(name(), Map.of("skill_name", skillName, "resource", ToolArguments.text(call, "resource"),
                    "page", context.skillResource(skillName, ToolArguments.text(call, "resource"), offset, limit)), null);
        }
        if (call.arguments().containsKey("offset") || call.arguments().containsKey("limit"))
            throw new com.tianmu.agent.core.AgentException("INVALID_ARGUMENTS", "Paging requires a declared skill reference");
        Skill skill = context.activateSkill(skillName);
        return new ToolResult(name(), Map.of("skill", skill, "tool_schemas", context.definitionsForSkill(skill.name()),
                "resources", context.skillResources(skillName)), null);
    }
}
