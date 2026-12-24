import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.extension.spring.MybatisSqlSessionFactoryBean;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.orangecode.tianmu.agentbridge.*;
import com.orangecode.tianmu.application.*;
import com.orangecode.tianmu.mapper.*;
import com.orangecode.tianmu.service.*;
import com.orangecode.tianmu.service.impl.*;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import com.zaxxer.hikari.HikariDataSource;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.mybatis.spring.SqlSessionTemplate;
import org.springframework.aop.support.AopUtils;
import org.springframework.context.annotation.*;
import org.springframework.core.env.MapPropertySource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.annotation.EnableTransactionManagement;

/** JDK HTTP fixture, actual proxied publication bridge and transactional website write services. */
public final class WriteProbe {
    @Configuration
    @EnableTransactionManagement(proxyTargetClass = true)
    public static class Transactions {}

    private static final AtomicInteger requests = new AtomicInteger();
    private static final ObjectMapper json = new ObjectMapper();
    private static final String prefix = "/internal/agent/";

    private static void reply(HttpExchange http, int status, Object obj) throws IOException {
        byte[] bytes = json.writeValueAsBytes(obj);
        http.getResponseHeaders().set("Content-Type", "application/json");
        http.sendResponseHeaders(status, bytes.length);
        http.getResponseBody().write(bytes);
    }

    private static void handle(HttpExchange http, BusinessAuthentication auth,
                               CreatorPublicationController controller) throws IOException {
        try (http) {
            String header = http.getRequestHeaders().getFirst("Authorization");
            try {
                var viewer = auth.authenticate(header);
                String path = http.getRequestURI().getPath().substring(prefix.length());
                switch (path) {
                    case "principal" -> reply(http, 200, viewer);
                    case "authorize", "authorize-readable" -> {
                        // Deliberately permit the fixture's precheck even for the other user.
                        // CreatorPublication.publish must enforce the database lock and actual owner.
                        reply(http, 200, Map.of("videoIds", List.of("1001")));
                    }
                    case "video-source" -> reply(http, 200, Map.of(
                        "videoId", "1001", "durationMs", "30000", "sourceVersion", "b".repeat(64)));
                    case "proof" -> reply(http, 200, Map.of("calls", requests.get()));
                    case "creator-publications" -> {
                        if (!http.getRequestMethod().equals("POST")) {
                            reply(http, 405, Map.of()); return;
                        }
                        var batch = json.readValue(http.getRequestBody().readNBytes(65536),
                                                     CreatorPublication.Batch.class);
                        requests.incrementAndGet();
                        var result = controller.publish(header, batch);
                        // The proxy already committed. Delay only this response, never the transaction.
                        if (Files.deleteIfExists(Path.of("delay"))) {
                            try { Thread.sleep(4500); }
                            catch (InterruptedException stop) { Thread.currentThread().interrupt(); return; }
                        }
                        reply(http, 200, result);
                    }
                    default -> reply(http, 404, Map.of());
                }
            } catch (BridgeException rejection) {
                var response = controller.failure(rejection);
                reply(http, response.getStatusCode().value(), response.getBody());
            } catch (IllegalArgumentException conflict) {
                // The original controller has no BridgeException mapping for this bullet conflict.
                if (!"Bullet event ID conflicts with existing payload".equals(conflict.getMessage())) throw conflict;
                reply(http, 500, Map.of("fixtureException", "IllegalArgumentException"));
            } catch (RuntimeException failure) {
                failure.printStackTrace();
                reply(http, 500, Map.of("fixtureException", failure.getClass().getName()));
            }
        }
    }

    private static <T> void mapper(AnnotationConfigApplicationContext context, SqlSessionTemplate session,
                                   Class<T> type) {
        session.getConfiguration().addMapper(type);
        context.registerBean(type, () -> session.getMapper(type));
    }

    public static void main(String[] args) throws Exception {
        try (var data = new HikariDataSource(); var context = new AnnotationConfigApplicationContext()) {
            int port = Integer.parseInt(Files.readString(Path.of("port")));
            data.setJdbcUrl("jdbc:mysql://127.0.0.1:" + port + "/bridgecheck?sslMode=REQUIRED");
            data.setUsername("writer");
            data.setPassword(Files.readString(Path.of("writerpw")));
            data.setMaximumPoolSize(6);
            var jdbc = new JdbcTemplate(data);
            var factory = new MybatisSqlSessionFactoryBean();
            factory.setDataSource(data);
            factory.setConfiguration(new MybatisConfiguration());
            var session = new SqlSessionTemplate(Objects.requireNonNull(factory.getObject()));
            context.getEnvironment().getPropertySources().addFirst(new MapPropertySource("test",
                Map.of("agent.bridge.enabled", "true")));
            mapper(context, session, CommentMapper.class);
            mapper(context, session, UserMapper.class);
            mapper(context, session, VideoMapper.class);
            mapper(context, session, VideoStatsMapper.class);
            context.registerBean(JdbcTemplate.class, () -> jdbc);
            context.registerBean(DataSourceTransactionManager.class, () -> new DataSourceTransactionManager(data));
            var auth = new BusinessAuthentication(Files.readString(Path.of("owner")), Files.readString(Path.of("other")));
            context.registerBean(BusinessAuthentication.class, () -> auth);
            context.register(Transactions.class, CreatorWorkspace.class, CurrentUser.class, CommentWatchInbox.class,
                UserService.class, VideoLookup.class, VideoStatsServiceImpl.class, CommentServiceImpl.class,
                BulletIngestionService.class, CreatorPublication.class, CreatorPublicationController.class);
            context.refresh();
            for (var type : List.of(CreatorPublication.class, CommentServiceImpl.class, BulletIngestionService.class)) {
                if (!AopUtils.isAopProxy(context.getBean(type))) throw new AssertionError("Missing proxy " + type);
            }
            var controller = context.getBean(CreatorPublicationController.class);
            var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 16);
            var workers = Executors.newFixedThreadPool(6);
            server.setExecutor(workers);
            server.createContext(prefix, exchange -> handle(exchange, auth, controller));
            server.start();
            try {
                Files.writeString(Path.of("http"), Integer.toString(server.getAddress().getPort()));
                System.in.read();
            } finally {
                server.stop(0);
                workers.shutdownNow();
            }
        }
    }
}
