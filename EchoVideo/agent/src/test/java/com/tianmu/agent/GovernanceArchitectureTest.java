package com.tianmu.agent;

import com.tngtech.archunit.core.importer.ClassFileImporter;
import com.tngtech.archunit.core.importer.ImportOption;
import org.junit.jupiter.api.Test;

import java.nio.file.*;
import java.util.*;
import java.util.regex.Pattern;

import static org.junit.jupiter.api.Assertions.*;

/** Migration ratchet: known debt is explicit; new coupling is rejected and removed debt must leave the list. */
class GovernanceArchitectureTest {
    private static final String BASE = "com.tianmu.agent.";
    // RequestOrchestrator is the existing application coordinator, not a generic execution component.
    private static final Set<String> APPLICATION_COORDINATORS = Set.of("runtime.RequestOrchestrator");
    private static final Set<String> LOOP_TYPES = Set.of(BASE + "core.AgentException", BASE + "core.AgentTypes",
            BASE + "core.AgentTypes$Answer", BASE + "core.AgentTypes$Decision", BASE + "core.AgentTypes$Kind",
            BASE + "core.AgentTypes$ToolCall", BASE + "core.AgentTypes$ToolResult", BASE + "core.StopReason");

    @Test void frozenTaskAndPolicyHaveExplicitWriteOwners() {
        var classes=new ClassFileImporter().withImportOption(new ImportOption.DoNotIncludeTests()).importPackages(BASE);
        var protectedWrites=Set.of("prepared","task","executionWindow","bindPreparedTask","initializePolicy");
        var actual=new TreeSet<String>();
        for(var type:classes)for(var call:type.getMethodCallsFromSelf())if(call.getTargetOwner().getName().equals(BASE+"runtime.RunState")
                && protectedWrites.contains(call.getName()) && !call.getTarget().getRawParameterTypes().isEmpty())
            actual.add(type.getName().substring(BASE.length()).split("\\$")[0]+" -> "+call.getName());
        assertEquals(new TreeSet<>(Set.of("runtime.RequestOrchestrator -> prepared","runtime.RequestOrchestrator -> task",
                "application.TaskAssembler -> executionWindow","application.TaskAssembler -> bindPreparedTask",
                "adapters.storage.MemoryRunRepository -> initializePolicy","adapters.storage.MysqlRunRepository -> initializePolicy")),actual);
    }

    @Test void executionKernelCannotGrowBusinessDependencies() {
        var classes = new ClassFileImporter().withImportOption(new ImportOption.DoNotIncludeTests()).importPackages(BASE);
        var actual = new TreeSet<String>();
        var loopDependencies = new TreeSet<String>();
        var providerDependencies = new TreeSet<String>();
        for (var type : classes) {
            if (type.getName().startsWith(BASE + "model.deepseek.")) {
                for (var dependency : type.getDirectDependenciesFromSelf()) {
                    var target = dependency.getTargetClass().getBaseComponentType().getName();
                    if (target.startsWith(BASE + "application."))
                        providerDependencies.add(type.getSimpleName() + " -> " + target);
                }
            }
            if (!type.getName().startsWith(BASE + "runtime.")) continue;
            String origin = type.getName().substring(BASE.length()).split("\\$")[0];
            if (APPLICATION_COORDINATORS.contains(origin)) continue;
            for (var dependency : type.getDirectDependenciesFromSelf()) {
                if (origin.startsWith("runtime.loop.")) {
                    var component = dependency.getTargetClass().getBaseComponentType();
                    String name = component.getName();
                    if (!component.isPrimitive() && !name.startsWith("java.")
                            && !name.startsWith(BASE + "runtime.loop.") && !LOOP_TYPES.contains(name)) {
                        loopDependencies.add(origin + " -> " + name);
                    }
                }
                String target = dependency.getTargetClass().getName();
                if (target.startsWith(BASE + "application.") || target.startsWith(BASE + "feedback.")
                        || target.startsWith(BASE + "video.") || target.startsWith(BASE + "interaction.")
                        || target.startsWith(BASE + "tool.builtin.") || target.startsWith(BASE + "adapters.")) {
                    actual.add(origin + " -> " + target.substring(BASE.length()).split("\\$")[0]);
                }
            }
        }
        var allowed = Set.of("runtime.ToolBatchLedger -> adapters.storage.FileObjectStore");
        assertEquals(new TreeSet<>(allowed), actual, "Known exceptions expire in batch 4; do not add a new business dependency to the kernel");
        assertTrue(loopDependencies.isEmpty(), () -> "The turn loop only depends on its execution protocol: " + loopDependencies);
        assertTrue(providerDependencies.isEmpty(), () -> "Model adapters consume instructions from the host: " + providerDependencies);
    }

    @Test void registeredBusinessToolNamesCannotSpreadThroughTheKernel() throws Exception {
        var names = new com.tianmu.agent.tool.ToolCatalog().all().keySet();
        var actual = new TreeSet<String>();
        var literal = Pattern.compile("\"([a-z][a-z0-9_]+)\"");
        var sourceRoot = Path.of("src/main/java/com/tianmu/agent");
        try (var files = Files.walk(sourceRoot.resolve("runtime"))) {
            for (var source : files.filter(p -> p.toString().endsWith(".java")).toList()) {
                String type = sourceRoot.relativize(source).toString().replace('\\', '.').replace('/', '.').replace(".java", "");
                if (APPLICATION_COORDINATORS.contains(type)) continue;
                var matcher = literal.matcher(Files.readString(source));
                while (matcher.find()) {
                    if (names.contains(matcher.group(1))) actual.add(type + " -> " + matcher.group(1));
                }
            }
        }
        Set<String> allowed = Set.of();
        assertEquals(new TreeSet<>(allowed), actual, "Remove exceptions when batch 4 moves business completion out of the kernel");
    }
}
