import com.fasterxml.jackson.databind.ObjectMapper;
import com.orangecode.tianmu.agentbridge.*;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.HashMap;

/** Loopback transport only. Use the website's actual authorization and data queries. */
final class ReadHttp {
    static void serve(ObjectMapper mapper, BusinessMetrics metrics,
                      BusinessDanmakuAnalysis analysis, BusinessFeedbackSnapshot snapshots) throws IOException {
        var identity = new BusinessAuthentication(Files.readString(Path.of("owner")), Files.readString(Path.of("other")));
        var controller = new AgentBridgeController(identity, metrics, analysis);
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 8);
        server.createContext("/api/internal/agent/", exchange -> {
            try (exchange) {
                try {
                    String header = exchange.getRequestHeaders().getFirst("Authorization");
                    String route = exchange.getRequestMethod() + " " + exchange.getRequestURI().getPath();
                    switch (route) {
                        case "GET /api/internal/agent/principal" ->
                            json(exchange, mapper, 200, controller.principal(header));
                        case "POST /api/internal/agent/authorize" -> {
                            var input = mapper.readValue(exchange.getRequestBody(), AgentBridgeController.Resources.class);
                            json(exchange, mapper, 200, controller.authorize(header, input));
                        }
                        case "GET /api/internal/agent/metrics", "GET /api/internal/agent/danmaku-analysis" -> {
                            var query = new HashMap<String,String>();
                            for (var part : exchange.getRequestURI().getRawQuery().split("&")) {
                                var pair = part.split("=", 2);
                                query.put(pair[0], URLDecoder.decode(pair[1], StandardCharsets.UTF_8));
                            }
                            long videoId = Long.parseLong(query.get("videoId"));
                            if (route.endsWith("/metrics")) {
                                json(exchange, mapper, 200, controller.query(header, videoId,
                                        LocalDate.parse(query.get("date")), query.get("metric")));
                            } else {
                                json(exchange, mapper, 200, controller.analyze(header, videoId,
                                        LocalDateTime.parse(query.get("start")), LocalDateTime.parse(query.get("end"))));
                            }
                        }
                        case "POST /api/internal/agent/feedback-snapshot" -> {
                            var principal = controller.principal(header);
                            var request = mapper.readValue(exchange.getRequestBody(), BusinessFeedbackSnapshot.Request.class);
                            try (var result = snapshots.export(principal, request)) {
                                exchange.getResponseHeaders().set("Content-Type", "application/x-ndjson");
                                exchange.sendResponseHeaders(200, result.bytes());
                                Files.copy(result.file(), exchange.getResponseBody());
                            }
                        }
                        default -> exchange.sendResponseHeaders(404, -1);
                    }
                } catch (BridgeException ex) {
                    json(exchange, mapper, ex.status(), controller.failure(ex).getBody());
                } catch (Exception ex) {
                    System.err.println("Bridge request failed: " + ex.getClass().getName());
                    if (exchange.getResponseCode() < 0) exchange.sendResponseHeaders(500, -1);
                }
            }
        });
        server.start();
        try {
            Files.writeString(Path.of("ready"), Integer.toString(server.getAddress().getPort()));
            System.in.read();
        } finally {
            server.stop(0);
        }
    }

    static void json(HttpExchange exchange, ObjectMapper mapper, int status, Object value) throws IOException {
        byte[] bytes = mapper.writeValueAsBytes(value);
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
    }
}
