import com.baomidou.mybatisplus.extension.spring.MybatisSqlSessionFactoryBean;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.orangecode.tianmu.agentbridge.*;
import com.orangecode.tianmu.application.PasswordHashes;
import com.orangecode.tianmu.application.SessionAuthentication;
import com.orangecode.tianmu.application.CurrentUser;
import com.orangecode.tianmu.application.DailyOnlineReward;
import com.orangecode.tianmu.config.JsonConfig;
import com.orangecode.tianmu.controller.CategoryController;
import com.orangecode.tianmu.controller.OnlineRewardController;
import com.orangecode.tianmu.controller.UserController;
import com.orangecode.tianmu.controller.VideoController;
import com.orangecode.tianmu.interceptor.JWTInterceptor;
import com.orangecode.tianmu.mapper.CategoryMapper;
import com.orangecode.tianmu.mapper.UserMapper;
import com.orangecode.tianmu.mapper.UserStatsMapper;
import com.orangecode.tianmu.mapper.VideoMapper;
import com.orangecode.tianmu.service.FollowService;
import com.orangecode.tianmu.service.impl.CategoryServiceImpl;
import com.orangecode.tianmu.service.impl.UserServiceImpl;
import com.orangecode.tianmu.service.impl.UserStatsServiceImpl;
import com.orangecode.tianmu.service.impl.VideoServiceImpl;
import com.zaxxer.hikari.HikariDataSource;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.net.InetAddress;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Duration;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import org.mybatis.spring.SqlSessionTemplate;
import org.springframework.boot.web.embedded.tomcat.TomcatServletWebServerFactory;
import org.springframework.context.annotation.*;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.connection.RedisStandaloneConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceClientConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.converter.json.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.annotation.EnableTransactionManagement;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.context.support.AnnotationConfigWebApplicationContext;
import org.springframework.web.servlet.DispatcherServlet;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.*;
import static org.mockito.Mockito.*;

/** Login and read-side endpoints, with optional homepage and online reward, only on loopback. */
@Configuration
@EnableWebMvc
public class BridgeSite implements WebMvcConfigurer {
    static final boolean BROWSER = "1".equals(System.getenv("SITE_BROWSER"));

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
        if (BROWSER) factory.setMapperLocations(new ClassPathResource("mapper/VideoMapper.xml"));
        var session = factory.getObject();
        if (BROWSER) session.getConfiguration().addMapper(CategoryMapper.class);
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

    @Bean SessionAuthentication sessionAuthentication(StringRedisTemplate online) {
        return new SessionAuthentication(online);
    }
    @Bean JWTInterceptor jwt() { return new JWTInterceptor(); }

    @Override public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(new HandlerInterceptor() {
            public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) {
                String path = req.getRequestURI();
                if (BROWSER && Set.of("/api/video/list", "/api/category", "/api/user/online").contains(path)) return true;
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
    @Bean BusinessAuthentication auth(JdbcTemplate db, StringRedisTemplate online) {
        return new BusinessAuthentication(db, online, policy());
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
        context.register(BridgeSite.class, System.getenv("SITE_REDIS_PORT") == null
                ? MemorySessions.class : RedisSessions.class);
        if (System.getenv("SITE_MEDIA_PORT") != null) context.register(MediaBridge.class);
        if (BROWSER) context.register(Homepage.class, OnlineRewardController.class, CurrentUser.class,
                BrowserTransactions.class);
        var server = factory.getWebServer(sc -> {
            var servlet = sc.addServlet("site", new DispatcherServlet(context));
            servlet.setAsyncSupported(true);
            servlet.addMapping("/");
            servlet.setLoadOnStartup(1);
        });
        try {
            server.start();
            if (!context.isActive()) throw new IllegalStateException("Spring MVC failed to start");
            // The parent must not observe an empty file while the port is still being written.
            Path marker = Files.writeString(Path.of("ready.tmp"), Integer.toString(server.getPort()));
            Files.move(marker, Path.of("ready"), StandardCopyOption.ATOMIC_MOVE);
            System.in.read();
        } finally {
            server.stop();
            context.close();
        }
    }
}

/** Load just the production list methods, without registering upload or mutation endpoints. */
@RestController
class Homepage {
    private final VideoController videos = new VideoController();
    private final CategoryController categories = new CategoryController();

    Homepage(SqlSessionTemplate sql) {
        var service = new VideoServiceImpl();
        ReflectionTestUtils.setField(service, "videoMapper", sql.getMapper(VideoMapper.class));
        ReflectionTestUtils.setField(videos, "videoService", service);
        var category = new CategoryServiceImpl();
        ReflectionTestUtils.setField(category, "baseMapper", sql.getMapper(CategoryMapper.class));
        ReflectionTestUtils.setField(categories, "categoryService", category);
    }

    @GetMapping("/category")
    public Object category() { return categories.category(); }

    @GetMapping("/video/list")
    public Object list(@RequestParam Integer current, @RequestParam Integer pageSize) {
        return videos.videoList(current, pageSize);
    }
}

/** The Vue heartbeat grants one coin to each synthetic user in the private database. */
@Configuration(proxyBeanMethods = false)
@EnableTransactionManagement
class BrowserTransactions {
    @Bean DataSourceTransactionManager transactionManager(HikariDataSource primary) {
        return new DataSourceTransactionManager(primary);
    }
    @Bean DailyOnlineReward rewards(HikariDataSource primary) {
        return new DailyOnlineReward(new JdbcTemplate(primary));
    }
}

/** Only the media probe needs its own loopback object store and processing grants. */
@Configuration
class MediaBridge {
    @Bean BusinessVideoContent media(JdbcTemplate db) {
        int port = Integer.parseInt(System.getenv("SITE_MEDIA_PORT"));
        var storage = io.minio.MinioClient.builder().endpoint("http://127.0.0.1:" + port)
                .credentials(System.getenv("SITE_MEDIA_USER"), System.getenv("SITE_MEDIA_PASSWORD")).build();
        return new BusinessVideoContent(db, storage, System.getenv("SITE_MEDIA_BUCKET"));
    }
    @Bean VideoContentBridgeController video(BusinessAuthentication auth, BusinessVideoContent media) {
        return new VideoContentBridgeController(auth, media);
    }
    @Bean(destroyMethod = "close")
    HikariDataSource primary() {
        var source = new HikariDataSource();
        source.setJdbcUrl("jdbc:mysql://127.0.0.1:" + System.getenv("SITE_PORT")
                + "/bridgecheck?sslMode=REQUIRED&characterEncoding=UTF-8&connectionTimeZone=UTC");
        source.setUsername("processor");
        source.setPassword(System.getenv("SITE_PROCESSOR_PASSWORD"));
        return source;
    }
    @Bean ContentReadBridgeController identity(BusinessAuthentication auth, BusinessVideoContent media) {
        return new ContentReadBridgeController(auth, new BusinessContentIdentityReader(primary(), media, "tianmu", 10));
    }
    @Bean ContentProcessingController processing(BusinessVideoContent media) {
        return new ContentProcessingController(
                new BusinessContentAuthority(primary(), media, "tianmu", 300, 10),
                System.getenv("SITE_PROCESSING_TOKEN").getBytes(java.nio.charset.StandardCharsets.US_ASCII));
    }
}

/** The production login, JWT interceptor and business authentication all share this template. */
@Configuration(proxyBeanMethods = false)
class RedisSessions {
    @Bean LettuceConnectionFactory redisConnectionFactory() {
        int port = Integer.parseInt(System.getenv("SITE_REDIS_PORT"));
        var config = new RedisStandaloneConfiguration("127.0.0.1", port);
        config.setPassword(System.getenv("SITE_REDIS_PASSWORD"));
        var client = LettuceClientConfiguration.builder()
                .commandTimeout(Duration.ofSeconds(2))
                .shutdownTimeout(Duration.ofMillis(200)).build();
        return new LettuceConnectionFactory(config, client);
    }

    @Bean StringRedisTemplate online(LettuceConnectionFactory connections) {
        return new StringRedisTemplate(connections);
    }
}

/** Offline fallback for the original smoke test, explicitly separate from real-session checks. */
@Configuration(proxyBeanMethods = false)
class MemorySessions {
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
}
