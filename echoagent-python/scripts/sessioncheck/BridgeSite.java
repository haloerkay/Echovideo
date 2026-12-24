import com.baomidou.mybatisplus.extension.spring.MybatisSqlSessionFactoryBean;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.orangecode.tianmu.agentbridge.*;
import com.orangecode.tianmu.application.PasswordHashes;
import com.orangecode.tianmu.application.SessionAuthentication;
import com.orangecode.tianmu.config.JsonConfig;
import com.orangecode.tianmu.controller.UserController;
import com.orangecode.tianmu.interceptor.JWTInterceptor;
import com.orangecode.tianmu.mapper.UserMapper;
import com.orangecode.tianmu.mapper.UserStatsMapper;
import com.orangecode.tianmu.service.FollowService;
import com.orangecode.tianmu.service.impl.UserServiceImpl;
import com.orangecode.tianmu.service.impl.UserStatsServiceImpl;
import com.zaxxer.hikari.HikariDataSource;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.net.InetAddress;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import org.mybatis.spring.SqlSessionTemplate;
import org.springframework.boot.web.embedded.tomcat.TomcatServletWebServerFactory;
import org.springframework.context.annotation.*;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.converter.json.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.context.support.AnnotationConfigWebApplicationContext;
import org.springframework.web.servlet.DispatcherServlet;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.*;
import static org.mockito.Mockito.*;

/** Only the login and read-side Spring MVC endpoints are served on loopback. */
@Configuration
@EnableWebMvc
public class BridgeSite implements WebMvcConfigurer {
    @Bean(destroyMethod = "close")
    BusinessReadDatabase reader() throws Exception {
        var config = new HikariDataSource();
        config.setJdbcUrl("jdbc:mysql://127.0.0.1:" + System.getenv("SITE_PORT")
                + "/bridgecheck?sslMode=REQUIRED&characterEncoding=UTF-8");
        config.setUsername("reader");
        config.setPassword(System.getenv("SITE_READER_PASSWORD"));
        // BusinessReadDatabase copies the configuration to a private UTC, read-only pool.
        try (config) {
            return new BusinessReadDatabase(config, null, null, null);
        }
    }

    @Bean JdbcTemplate queries(BusinessReadDatabase reader) { return new JdbcTemplate(reader.source()); }

    @Bean SqlSessionTemplate sessions(BusinessReadDatabase reader) throws Exception {
        var factory = new MybatisSqlSessionFactoryBean();
        factory.setDataSource(reader.source());
        var session = factory.getObject();
        session.getConfiguration().addMapper(UserMapper.class);
        session.getConfiguration().addMapper(UserStatsMapper.class);
        return new SqlSessionTemplate(session);
    }
    @Bean UserMapper users(SqlSessionTemplate sql) { return sql.getMapper(UserMapper.class); }
    @Bean UserStatsMapper stats(SqlSessionTemplate sql) { return sql.getMapper(UserStatsMapper.class); }
    @Bean UserServiceImpl userService() { return new UserServiceImpl(); }
    @Bean UserStatsServiceImpl userStatsService() { return new UserStatsServiceImpl(); }
    @Bean FollowService followService() { return mock(FollowService.class); } // Unused by login/logout.
    @Bean UserController userController() { return new UserController(); }

    // Only the online session key/value store is simulated. Real login and both
    // authentication paths share it. No token value is supplied by the fixture.
    @Bean @SuppressWarnings("unchecked")
    StringRedisTemplate online() {
        var redis = mock(StringRedisTemplate.class);
        ValueOperations<String, String> operations = mock(ValueOperations.class);
        var active = new ConcurrentHashMap<String, String>();
        when(redis.opsForValue()).thenReturn(operations);
        doAnswer(call -> active.put(call.getArgument(0), call.getArgument(1)))
                .when(operations).set(anyString(), anyString(), anyLong(), any());
        when(operations.get(anyString())).thenAnswer(call -> active.get(call.getArgument(0)));
        when(redis.delete(anyString())).thenAnswer(call -> active.remove(call.getArgument(0)) != null);
        return redis;
    }

    @Bean SessionAuthentication sessionAuthentication() { return new SessionAuthentication(online()); }
    @Bean JWTInterceptor jwt() { return new JWTInterceptor(); }

    @Override public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(new HandlerInterceptor() {
            public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) {
                String path = req.getRequestURI();
                if (path.startsWith("/api/internal/agent/") ||
                        path.equals("/api/user/loginPassword") || path.equals("/api/user/logout")) return true;
                res.setStatus(404);
                return false;
            }
        });
        registry.addInterceptor(jwt());
    }

    @Bean BridgeProperties policy() {
        return new BridgeProperties("tianmu", Set.of("normal"), "Asia/Shanghai", 10);
    }
    @Bean BusinessAuthentication auth(JdbcTemplate db) {
        return new BusinessAuthentication(db, online(), policy());
    }
    @Bean AgentBridgeController bridge(BusinessAuthentication auth, JdbcTemplate db) {
        return new AgentBridgeController(auth, new BusinessMetrics(db, policy()),
                new BusinessDanmakuAnalysis(db, policy()));
    }
    @Bean FeedbackSnapshotController feedback(BusinessAuthentication auth, JdbcTemplate db) {
        return new FeedbackSnapshotController(auth, new BusinessFeedbackSnapshot(db, policy(), mapper()));
    }
    @Bean ObjectMapper mapper() {
        return new JsonConfig().jacksonObjectMapper(new Jackson2ObjectMapperBuilder())
                .disable(SerializationFeature.WRITE_DATES_AS_TIMESTAMPS);
    }
    @Override public void extendMessageConverters(List<HttpMessageConverter<?>> converters) {
        for (var converter : converters)
            if (converter instanceof MappingJackson2HttpMessageConverter jackson)
                jackson.setObjectMapper(mapper());
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 1 && args[0].equals("seed")) {
            Files.writeString(Path.of("hash"), PasswordHashes.encode(System.getenv("SITE_TEST_PASSWORD")));
            return;
        }
        var factory = new TomcatServletWebServerFactory(0);
        factory.setAddress(InetAddress.getByName("127.0.0.1"));
        factory.setContextPath("/api");
        var context = new AnnotationConfigWebApplicationContext();
        context.register(BridgeSite.class);
        var server = factory.getWebServer(sc -> {
            var servlet = sc.addServlet("site", new DispatcherServlet(context));
            servlet.setAsyncSupported(true);
            servlet.addMapping("/");
            servlet.setLoadOnStartup(1);
        });
        try {
            server.start();
            if (!context.isActive()) throw new IllegalStateException("Spring MVC failed to start");
            Files.writeString(Path.of("ready"), Integer.toString(server.getPort()));
            System.in.read();
        } finally {
            server.stop();
            context.close();
        }
    }
}
