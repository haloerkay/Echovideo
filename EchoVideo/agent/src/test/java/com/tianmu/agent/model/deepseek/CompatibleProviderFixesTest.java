package com.tianmu.agent.model.deepseek;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import com.tianmu.agent.adapters.storage.FileObjectStore;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.ToolDefinition;
import com.tianmu.agent.harness.trace.TraceDetails;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.CancellationToken;
import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.api.trace.Span;
import io.opentelemetry.context.Context;
import io.opentelemetry.sdk.common.CompletableResultCode;
import io.opentelemetry.sdk.trace.SdkTracerProvider;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.export.SimpleSpanProcessor;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.junit.jupiter.api.Assertions.*;

class CompatibleProviderFixesTest {
    final ObjectMapper mapper = new ObjectMapper().findAndRegisterModules();
    HttpServer server;
    DeepSeekProperties properties;
    final List<JsonNode> requests = new CopyOnWriteArrayList<>();
    volatile int responseStatus = 200;
    volatile String responseBody = "{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"role\":\"assistant\",\"content\":\"done\"}}]}";
    @TempDir Path detailDirectory;

    @BeforeEach
    void start() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/chat/completions", exchange -> {
            requests.add(mapper.readTree(exchange.getRequestBody().readAllBytes()));
            byte[] bytes = responseBody.getBytes(StandardCharsets.UTF_8);
            try {
                exchange.getResponseHeaders().set("Content-Type", "application/json");
                exchange.sendResponseHeaders(responseStatus, bytes.length);
                exchange.getResponseBody().write(bytes);
            } finally {
                exchange.close();
            }
        });
        server.start();
        properties = new DeepSeekProperties(URI.create("http://127.0.0.1:" + server.getAddress().getPort()),
                "secret-provider-key", "Qwen/Qwen3.8-27B", "Qwen/Qwen3.8-27B", Duration.ofSeconds(2), 384, 1536);
    }

    @AfterEach
    void stop() {
        server.stop(0);
    }

    CallControl control() {
        return new CallControl(Instant.now().plusSeconds(3), new CancellationToken());
    }

    List<ToolDefinition> nativeTools() {
        return List.of(new ToolDefinition("analyze_comments", "comments", Map.of("type", "object")));
    }

    List<Map<String, Object>> trailingSystemConversation() {
        return List.of(
                Map.of("role", "system", "content", "primary rules"),
                Map.of("role", "user", "content", "question"),
                Map.of("role", "assistant", "content", "working"),
                Map.of("role", "system", "content", "<runtime_state>turn=2</runtime_state>"),
                Map.of("role", "system", "content", "<disclosed_tools>tool-a</disclosed_tools>"));
    }

    @Test
    void compatibleNativeRequestsFoldTrailingSystemMessagesToPrefixWhileDeepSeekPreservesTail() {
        var client = new DeepSeekClient(properties, mapper);
        client.completeHarness("Qwen/Qwen3.8-27B", trailingSystemConversation(), nativeTools(), 256, control());
        var compatMessages = requests.get(0).path("messages");
        assertEquals(3, compatMessages.size());
        assertEquals("system", compatMessages.get(0).path("role").asText());
        assertEquals("primary rules\n\n<runtime_state>turn=2</runtime_state>\n\n<disclosed_tools>tool-a</disclosed_tools>",
                compatMessages.get(0).path("content").asText());
        assertEquals("user", compatMessages.get(1).path("role").asText());
        assertEquals("assistant", compatMessages.get(2).path("role").asText());

        var deepSeekProperties = new DeepSeekProperties(properties.baseUrl(), properties.apiKey(),
                "deepseek-v4-pro", "deepseek-v4-pro", properties.connectTimeout(), 384, 1536,
                "deepseek-v4-pro", true, "high", "low", 16384, "deepseek");
        var deepSeekClient = new DeepSeekClient(deepSeekProperties, mapper);
        deepSeekClient.completeHarness("deepseek-v4-pro", trailingSystemConversation(), nativeTools(), 256, control());
        var deepSeekMessages = requests.get(1).path("messages");
        assertEquals(5, deepSeekMessages.size());
        assertEquals(List.of("system", "user", "assistant", "system", "system"),
                List.of(deepSeekMessages.get(0).path("role").asText(),
                        deepSeekMessages.get(1).path("role").asText(),
                        deepSeekMessages.get(2).path("role").asText(),
                        deepSeekMessages.get(3).path("role").asText(),
                        deepSeekMessages.get(4).path("role").asText()));
    }

    @Test
    void http400RejectionCapturesSanitizedTraceDetailForSyncAndStreamCalls() throws Exception {
        List<SpanData> exported = new ArrayList<>();
        SpanExporter exporter = new SpanExporter() {
            public CompletableResultCode export(Collection<SpanData> spans) { exported.addAll(spans); return flush(); }
            public CompletableResultCode flush() { return CompletableResultCode.ofSuccess(); }
            public CompletableResultCode shutdown() { return flush(); }
        };
        var details = new TraceDetails(new FileObjectStore(detailDirectory), mapper, 131072, true);
        UUID run = UUID.randomUUID();
        responseStatus = 400;
        responseBody = "{\"error\":{\"code\":20015,\"type\":\"invalid_request_error\",\"param\":\"messages\",\"message\":\"System message must be at the beginning with secret-provider-key\"}}";

        try (var provider = SdkTracerProvider.builder().addSpanProcessor(SimpleSpanProcessor.create(exporter)).build()) {
            var tracer = provider.get("test");
            var client = new DeepSeekClient(properties, mapper, com.tianmu.agent.model.ContextPolicy.defaults(), tracer);
            Span span = tracer.spanBuilder("test.run").startSpan();
            try (var scope = details.bind(Context.root().with(span), run).makeCurrent()) {
                var syncError = assertThrows(AgentException.class, () ->
                        client.completeHarness("Qwen/Qwen3.8-27B", trailingSystemConversation(), nativeTools(), 256, control()));
                assertEquals("MODEL_REQUEST_REJECTED", syncError.code());
                assertFalse(syncError.getMessage().contains("secret-provider-key"));

                var streamError = assertThrows(AgentException.class, () ->
                        client.completeHarness("Qwen/Qwen3.8-27B", trailingSystemConversation(), nativeTools(), 256,
                                control().withTextOutput(ignored -> {})));
                assertEquals("MODEL_UNAVAILABLE", streamError.code());
                assertFalse(streamError.getMessage().contains("secret-provider-key"));
            } finally {
                span.end();
            }
        }

        List<SpanData> modelSpans = exported.stream().filter(s -> s.getName().equals("model.request")).toList();
        assertEquals(2, modelSpans.size());
        for (SpanData modelSpan : modelSpans) {
            String refAttr = modelSpan.getAttributes().get(AttributeKey.stringKey("detail.provider_output_ref"));
            assertNotNull(refAttr);
            String[] ref = refAttr.split("/");
            JsonNode captured = mapper.readTree(details.read(run, ref[0], ref[1], Long.parseLong(ref[2]), ref[3]));
            assertEquals("MODEL_PROVIDER_REJECTION", captured.path("kind").asText());
            assertFalse(captured.toString().contains("secret-provider-key"));
            JsonNode value = captured.path("value");
            assertEquals("20015", value.path("code").asText());
            assertEquals("invalid_request_error", value.path("type").asText());
            assertEquals("messages", value.path("param").asText());
            assertFalse(value.path("message").asText().contains("secret-provider-key"));
            assertTrue(value.path("message").asText().contains("[REDACTED]"));
        }
    }

    @Test
    void oversizedOrMalformed400BodyDoesNotAlterOriginalFailure() {
        var client = new DeepSeekClient(properties, mapper);
        responseStatus = 400;
        responseBody = "not-json-body";
        var malformed = assertThrows(AgentException.class, () ->
                client.completeHarness("Qwen/Qwen3.8-27B", trailingSystemConversation(), nativeTools(), 256, control()));
        assertEquals("MODEL_REQUEST_REJECTED", malformed.code());

        responseBody = "{\"error\":{\"message\":\"" + "x".repeat(5000) + "\"}}";
        var oversized = assertThrows(AgentException.class, () ->
                client.completeHarness("Qwen/Qwen3.8-27B", trailingSystemConversation(), nativeTools(), 256,
                        control().withTextOutput(ignored -> {})));
        assertEquals("MODEL_UNAVAILABLE", oversized.code());
    }
}
