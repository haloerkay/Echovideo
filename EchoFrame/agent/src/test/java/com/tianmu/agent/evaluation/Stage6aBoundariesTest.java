package com.tianmu.agent.evaluation;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.application.ClarificationInputs;
import com.tianmu.agent.application.PreparationContextResolver;
import com.tianmu.agent.application.ResourceSelection;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.AnalysisContract.Source;
import com.tianmu.agent.core.PreparationTypes.Input;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.query.VideoPagePort;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.query.VideoSearchPort.Candidate;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.CancellationToken;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;

import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.net.URLClassLoader;
import java.nio.file.*;
import java.time.*;
import java.util.*;
import java.util.function.Supplier;
import java.util.stream.*;

import static com.tianmu.agent.core.AnalysisContract.Source.*;
import static org.junit.jupiter.api.Assertions.*;

@EnabledIfSystemProperty(named="stage6a.output", matches=".+")
class Stage6aBoundariesTest {
    private static final LocalDate DATE = LocalDate.of(2026,11,10);
    private static final LocalDateTime END = DATE.atStartOfDay();
    private static final Instant NOW = END.atZone(DanmakuTypes.ZONE).toInstant();
    private static final TaskMeaning MEANING = TaskMeaning.defaults();
    private static final Set<Source> ALL = Set.of(COMMENT,DANMAKU,VIDEO);
    private static final ObjectMapper JSON = new ObjectMapper().findAndRegisterModules();
    private static final Map<String,Candidate> CATALOG = new LinkedHashMap<>();
    private static final Map<String,List<Map<String,String>>> SOURCE_ROWS = new HashMap<>();
    private static Path output;
    private static AccessScope owner;
    private static URLClassLoader loader;
    private static Constructor<?> matcher;
    private static Method rank;
    private final List<String> searches = new ArrayList<>();

    @BeforeAll static void load() throws Exception {
        output = Path.of(System.getProperty("stage6a.output"));
        var source = Path.of(System.getProperty("stage6a.dataset"));
        for (var entry : FormalCsvReader.read(source.resolve("视频清单.csv"))) {
            var key = entry.get("key");
            CATALOG.put(key,new Candidate(Long.toString(732001+CATALOG.size()),entry.get("标题"),
                    Long.parseLong(entry.get("视频时长秒"))*1000,
                    LocalDate.parse(entry.get("仿真发布日")).atStartOfDay(DanmakuTypes.ZONE).toInstant()));
            for (var type : List.of("评论","弹幕")) {
                SOURCE_ROWS.put(key+type,FormalCsvReader.read(source.resolve(type).resolve(key+"_"+type+".csv")));
            }
        }
        assertEquals(15,CATALOG.size());
        owner = new AccessScope("offline","fixture-creator",CATALOG.values().stream()
                .map(candidate -> Long.parseLong(candidate.videoId())).collect(Collectors.toSet()));
        Path classes = Path.of(System.getProperty("stage2a.businessClasses","../target/classes")).toRealPath();
        loader = new URLClassLoader(new java.net.URL[]{classes.toUri().toURL()},ClassLoader.getPlatformClassLoader());
        Class<?> type = loader.loadClass("com.orangecode.tianmu.agentbridge.VideoTitleSearch");
        matcher = type.getConstructor(String.class);
        rank = type.getMethod("rank",String.class);
    }
    @AfterAll static void close() throws Exception { if (loader != null) loader.close(); }

    @TestFactory Stream<DynamicTest> exactWindows() throws Exception {
        var cases = FormalCsvReader.read(Path.of(System.getProperty("stage6a.questions"))).subList(0,15);
        var truth = JSON.readTree(output.resolve("window-truth-audit.json").toFile());
        return IntStream.range(0,15).mapToObj(i -> {
            var row = cases.get(i);
            var expected = truth.get(i);
            var key = row.get("视频编号");
            return check(i+1,key,() -> {
                var spec = ready(row.get("用户提问"));
                var window = query(spec);
                assertEquals(Long.parseLong(CATALOG.get(key).videoId()),window.videoId());
                assertEquals(END,window.end());
                var range = row.get("日期窗口").split("~");
                assertEquals(range.length==1 ? DanmakuTypes.ALL_TIME_START : LocalDate.parse(range[0]).atStartOfDay(),window.start());
                if (range.length==2) assertEquals(LocalDate.parse(range[1]).plusDays(1).atStartOfDay(),window.end());
                assertEquals(i==14 ? Set.of(COMMENT,DANMAKU) : ALL,spec.reading().sources());
                window.checkTime(NOW);

                var comments = inWindow(key,"评论","评论时间",window);
                var danmaku = inWindow(key,"弹幕","仿真发送时间",window);
                long replies = comments.stream().filter(c -> !Set.of("","0").contains(c.get("上级评论ID").strip())).count();
                assertEquals(Integer.parseInt(row.get("精确评论数")),comments.size());
                assertEquals(Integer.parseInt(row.get("精确弹幕数")),danmaku.size());
                assertEquals(expected.path("replies").longValue(),replies);
                assertBounds(comments,"评论时间",expected.path("comment_range"));
                assertBounds(danmaku,"仿真发送时间",expected.path("danmaku_range"));
                assertTrue(inWindow(window.start(),window));
                assertFalse(inWindow(window.start().minusSeconds(1),window));
                assertTrue(inWindow(window.end().minusSeconds(1),window));
                assertFalse(inWindow(window.end(),window));
                return "北京时间 ["+window.start()+", "+window.end()+")，评论 "+comments.size()+"，弹幕 "+danmaku.size()+"，回复 "+replies;
            });
        });
    }

    @TestFactory List<DynamicTest> spokenRequests() {
        return List.of(
                readyCase(16,"MacBook 触摸屏 11-07 到 11-09 评论和弹幕都在聊啥，给我总结个报告","ysjf-mbp",3),
                readyCase(17,"R52 过去七天的评论和弹幕反馈，给我整理个报告","ysjf-canon",7),
                readyCase(18,"OPPO 最近半个月观众评论、弹幕聊了啥，做个反馈报告","ysjf-oppo",15),
                readyCase(19,"OPPO 最近一个月的评论和弹幕，给我做份反馈报告","ysjf-oppo",30),
                readyCase(20,"红警第一集最近30天观众评论和弹幕反响咋样，梳理成报告","my-boris1",30),
                readyCase(21,"花椒小煎鸡过去七天评论和弹幕都在聊啥，给我做个反馈报告","hxc-huajiao",7),
                readyCase(22,"鸡翅最近3天的评论和弹幕，做份反馈报告","hxc-jichi",3),
                readyCase(23,"肥牛最近一周评论和弹幕都咋说，做一份反馈报告","hxc-feiniu",7),
                readyCase(24,"R52过去七天评论和弹幕都在吐槽什么，给我总结一下","ysjf-canon",7),
                readyCase(25,"OPPO近一周评论和弹幕反响啥样，帮我捋明白","ysjf-oppo",7),
                readyCase(26,"红警第一集近一周评论和弹幕啥反响，帮我复盘下","my-boris1",7),
                check(27,"当前页鸡腿与复盘",() -> {
                    var spec=ready("这条视频最近七天的评论和弹幕都在聊啥，帮我复盘下",
                            new RequestContext(CATALOG.get("hxc-jitui").videoId()));
                    assertEquals(Long.parseLong(CATALOG.get("hxc-jitui").videoId()),query(spec).videoId());
                    assertEquals(END.minusDays(7),query(spec).start());
                    assertTrue(searches.isEmpty());
                    return "当前页命中葱烧鸡腿肉，日期为过去七天";
                }));
    }

    @TestFactory List<DynamicTest> timeEdges() {
        return List.of(
                clarificationCase(28,"OPPO 10-10 到 11-09 的观众评论和弹幕反馈报告",TaskTimeText.REPORT_TIME_GUIDANCE),
                readyCase(29,"OPPO 10-11 到 11-09 的观众评论和弹幕反馈报告","ysjf-oppo",30),
                clarificationCase(30,"R52 前阵子评论和弹幕的反馈报告",TaskTimeText.VAGUE_REPORT_TIME_GUIDANCE),
                clarificationCase(31,"R52 最近评论和弹幕的反馈报告",TaskTimeText.VAGUE_REPORT_TIME_GUIDANCE),
                clarificationCase(32,"诶大狗 08-06 到 08-12 的观众评论和弹幕反馈报告",TaskTimeText.REPORT_TIME_GUIDANCE),
                check(33,"诶大狗不限时间",() -> {
                    var window = query(ready("《“诶大狗”合乎周礼也》不限时间看全部保留的评论和弹幕，结合视频画面帮我梳理一份观众反馈报告。"));
                    assertTrue(window.allTime());
                    assertEquals(END,window.end());
                    assertEquals(712,inWindow("my-aigou","评论","评论时间",window).size());
                    assertEquals(58,inWindow("my-aigou","弹幕","仿真发送时间",window).size());
                    return "不截断历史，评论 712，弹幕 58";
                }),
                emptyCase(34,"如果龙真实存在 11-06 这天的评论和弹幕，帮我整理份反馈报告","my-dragon","2026-11-06","2026-11-07"),
                emptyCase(35,"鸡翅 11-03 到 11-06 的评论和弹幕，做份反馈报告","hxc-jichi","2026-11-03","2026-11-07"));
    }

    @TestFactory List<DynamicTest> sourceEdges() {
        return List.of(
                sourceCase(36,"最近七天只看评论，给我反馈报告",Set.of(COMMENT)),
                sourceCase(37,"最近七天只看弹幕，给我反馈报告",Set.of(DANMAKU)),
                sourceCase(38,"最近七天评论弹幕都看，先别看画面了，给我反馈报告",Set.of(COMMENT,DANMAKU)),
                sourceCase(39,"最近七天评论弹幕都看，别漏了画面，给我反馈报告",ALL),
                sourceCase(40,"最近七天只看评论，弹幕和画面都别管，给我反馈报告",Set.of(COMMENT)),
                contradiction(41,"绝对不要看视频画面，顺便说说片尾那个橙色形象长啥样"),
                contradiction(42,"请描述片尾的画面，但是不要看原片"),
                check(43,"第二轮改口",() -> {
                    var initial="我那期测苹果折叠屏的视频，最近一周评论区都在吐槽啥呀？不要看画面，帮我出个复盘看看。";
                    var reply="就折1万次那个，时间改成从发视频那天到 11 月 9 号，算了画面和弹幕也都一起看吧。";
                    var first=appleQuestion(initial);
                    var candidate=ResourceSelection.chosenCandidate(first,reply).orElseThrow();
                    var revised=ClarificationInputs.combineSelection(initial,reply,DATE,NOW,candidate);
                    var spec=ready(revised);
                    assertEquals(ALL,spec.reading().sources());
                    assertEquals(Long.parseLong(CATALOG.get("ysjf-fold").videoId()),query(spec).videoId());
                    return "选定折叠测试视频后启用评论、弹幕、画面";
                }));
    }

    @TestFactory List<DynamicTest> disambiguation() {
        return List.of(
                check(44,"豆腐两个候选",() -> candidateList("豆腐视频最近七天观众评论和弹幕做份反馈报告","葱烧豆腐","咸蛋黄鲜虾豆腐")),
                check(45,"苹果折叠屏两个候选",() -> appleQuestion("我那期测苹果折叠屏的视频，最近一周评论区都在吐槽啥呀？不要看画面，帮我出个复盘看看。")),
                check(46,"按序数选择第二个",() -> pickTofu("第二个",null)),
                check(47,"按别名选择咸蛋黄",() -> pickTofu("咸蛋黄那个","hxc-xianyadan")),
                check(48,"错字不猜视频",() -> {
                    var result=prepare("葱烧豆付最近一周的评论和弹幕整理一份反馈报告",null);
                    assertNull(result.memory().environment());
                    assertNotNull(result.clarification());
                    assertEquals("葱烧豆付",searches.get(0));
                    return result.clarification();
                }),
                check(49,"纯内容描述不猜标题",() -> {
                    var result=prepare("相机过热关机那期视频最近一周评论和弹幕帮我整理反馈报告",null);
                    assertNull(result.memory().environment());
                    assertNotNull(result.clarification());
                    assertTrue(result.clarification().contains("尚未找到"));
                    assertEquals("相机过热关机",searches.get(0));
                    return result.clarification();
                }));
    }

    @Test void stage6aB52FrozenReportRejectsAnotherAuthorizedVideoBeforeReading() {
        var report=ready("佳能R52 过去七天的评论和弹幕，帮我生成反馈报告");
        long other=Long.parseLong(CATALOG.get("ysjf-oppo").videoId());
        var context=org.mockito.Mockito.mock(com.tianmu.agent.runtime.EvidenceContext.class);
        var prepared=org.mockito.Mockito.mock(com.tianmu.agent.core.TaskTypes.PreparedTask.class);
        org.mockito.Mockito.when(context.task()).thenReturn(prepared);
        org.mockito.Mockito.when(prepared.specification()).thenReturn(report);
        org.mockito.Mockito.when(context.scope()).thenReturn(owner);
        assertTrue(owner.videoIds().contains(other));
        var video=org.mockito.Mockito.mock(com.tianmu.agent.video.VideoAnalysisService.class);
        var tool=new com.tianmu.agent.tool.builtin.AnalyzeVideoContentTool(video,JSON);
        var toolContext=org.mockito.Mockito.mock(com.tianmu.agent.tool.ToolContext.class);
        org.mockito.Mockito.when(toolContext.currentVideoWindow()).thenReturn(Optional.empty());
        var policy=new com.tianmu.agent.application.BusinessEvidencePolicy();
        org.mockito.Mockito.doAnswer(invocation -> {
            policy.checkVideoQuery(context,other,null,null);
            return null;
        }).when(toolContext).checkVideoQuery(other,null,null);
        var failure=assertThrows(AgentException.class,() -> tool.execute(
                new com.tianmu.agent.core.AgentTypes.ToolCall("analyze_video_content",Map.of("video_id",other)),toolContext));
        assertEquals("TASK_CONSTRAINT_VIOLATION",failure.code());
        org.mockito.Mockito.verifyNoInteractions(video);
        var frozen=com.tianmu.agent.application.FeedbackTaskPolicy.request(report);
        var wrong=new FeedbackAnalysis.Request(new DanmakuTypes.Query(other,frozen.query().start(),frozen.query().end()),
                frozen.sources(),frozen.grounding(),frozen.videoStartMs(),frozen.videoEndMs(),frozen.rulesVersion());
        assertEquals("TASK_CONSTRAINT_VIOLATION",assertThrows(AgentException.class,() ->
                com.tianmu.agent.application.FeedbackTaskPolicy.require(report,wrong)).code());
        System.out.println("STAGE6A B52 已冻结佳能视频后，拒绝读取另一条同账号视频的原片、评论或弹幕");
    }

    private DynamicTest readyCase(int n,String text,String key,int lookback) {
        return check(n,text,() -> {
            var range=query(ready(text));
            assertEquals(Long.parseLong(CATALOG.get(key).videoId()),range.videoId());
            assertEquals(END.minusDays(lookback),range.start());
            assertEquals(END,range.end());
            return key+"，["+range.start()+", "+range.end()+")";
        });
    }
    private DynamicTest clarificationCase(int n,String text,String expected) {
        return check(n,text,() -> {
            var found=prepare(text,null);
            var clarification=found.clarification()==null?readiness(text,found):found.clarification();
            assertEquals(expected,clarification);
            if (expected.equals(TaskTimeText.VAGUE_REPORT_TIME_GUIDANCE)) assertTrue(searches.isEmpty());
            return clarification;
        });
    }
    private DynamicTest emptyCase(int n,String text,String key,String start,String end) {
        return check(n,text,() -> {
            var window=query(ready(text));
            assertEquals(Long.parseLong(CATALOG.get(key).videoId()),window.videoId());
            assertEquals(LocalDate.parse(start).atStartOfDay(),window.start());
            assertEquals(LocalDate.parse(end).atStartOfDay(),window.end());
            assertTrue(inWindow(key,"评论","评论时间",window).isEmpty());
            assertTrue(inWindow(key,"弹幕","仿真发送时间",window).isEmpty());
            return key+"，合法时间窗，评论、弹幕各 0 条";
        });
    }
    private DynamicTest sourceCase(int n,String text,Set<Source> expected) {
        return check(n,text,() -> {
            var spec=ready("佳能R52 "+text);
            assertEquals(expected,spec.reading().sources());
            return "来源 "+expected;
        });
    }
    private DynamicTest contradiction(int n,String text) {
        return check(n,text,() -> {
            var failure=assertThrows(AgentException.class,() -> AnalysisSourceSelection.select(
                    text,new AnalysisContract(ALL,true)));
            assertEquals("AMBIGUOUS_ANALYSIS_SOURCES",failure.code());
            assertTrue(failure.getMessage().contains("片尾") && failure.getMessage().contains("画面"));
            return failure.getMessage();
        });
    }
    private String appleQuestion(String text) {
        var found=prepare(text,null,true);
        assertNull(found.memory().environment());
        assertTrue(ResourceSelection.semanticLookup(found.lookup()));
        assertEquals(List.of("苹果折叠屏"),searches);
        // Replay a semantic choice from owned metadata. The host, not the model prose,
        // formats the choices and resolves the user's selection against those IDs.
        var items=CATALOG.entrySet().stream().filter(entry -> entry.getKey().startsWith("ysjf-"))
                .map(Map.Entry::getValue).map(candidate -> Map.of("videoId",candidate.videoId(),
                        "title",candidate.title(),"durationMs",candidate.durationMs(),
                        "publishedAt",candidate.publishedAt().toString())).toList();
        var result=new com.tianmu.agent.core.AgentTypes.ToolResult("search_my_videos",Map.of("items",items,"complete",true),"ev_fixture");
        String proposal="视频"+CATALOG.get("ysjf-fold").videoId()+" 和视频"+CATALOG.get("ysjf-iphone").videoId();
        var question=ResourceSelection.semanticQuestion(found.lookup(),List.of(result),proposal).orElseThrow();
        assertTrue(question.contains("折1万次") && question.contains("选哪个"),question);
        assertTrue(ResourceSelection.chosenCandidate(question,"第三个").isEmpty());
        return question;
    }
    private String candidateList(String text,String first,String second) {
        var found=prepare(text,null);
        assertNull(found.memory().environment());
        String clarification=found.clarification();
        assertNotNull(clarification);
        assertTrue(clarification.contains(first) && clarification.contains(second),clarification);
        assertTrue(ResourceSelection.chosenCandidate(clarification,"第三个").isEmpty());
        return clarification;
    }
    private String pickTofu(String reply,String expected) {
        String text="豆腐视频最近七天观众评论和弹幕做份反馈报告";
        String question=candidateList(text,"葱烧豆腐","咸蛋黄鲜虾豆腐");
        var selected=ResourceSelection.chosenCandidate(question,reply).orElseThrow();
        assertNotEquals(ResourceSelection.chosenCandidate(question,"第一个").orElseThrow().videoId(),
                ResourceSelection.chosenCandidate(question,"第二个").orElseThrow().videoId());
        if (expected!=null) assertEquals(Long.parseLong(CATALOG.get(expected).videoId()),selected.videoId());
        var revised=ClarificationInputs.combineSelection(text,reply,DATE,NOW,selected);
        assertEquals(selected.videoId(),query(ready(revised)).videoId());
        return "选定视频 "+selected.videoId()+" 后恢复报告请求";
    }

    private Specification ready(String text) { return ready(text,null); }
    private Specification ready(String text,RequestContext page) {
        var context=prepare(text,page);
        assertNull(context.clarification(),text);
        assertNull(readiness(text,context),text);
        var spec=MEANING.resolve(context.analysisQuery(),DATE,NOW,context.memory(),context.videoDurationMs());
        assertTrue(Set.of("audience.report","danmaku.report").contains(spec.type()),text);
        assertTrue(spec.reading().reportRequired(),text);
        return spec;
    }
    private PreparationContextResolver.Resolved prepare(String text,RequestContext page) {
        return prepare(text,page,false);
    }
    private PreparationContextResolver.Resolved prepare(String text,RequestContext page,boolean semantic) {
        VideoSearchPort search = (query,caller,control) -> {
            searches.add(query.query());
            return matchedTitles(query,caller);
        };
        VideoPagePort pages = (id,scope) -> {
            var candidate=CATALOG.values().stream().filter(c -> c.videoId().equals(Long.toString(id))).findFirst().orElseThrow();
            return new VideoPagePort.Page(candidate.videoId(),candidate.title(),candidate.durationMs());
        };
        var resolver=new PreparationContextResolver(pages,search);
        var control=new CallControl(Instant.now().plusSeconds(30),new CancellationToken());
        return resolver.resolve(new PreparationContextResolver.Request(UUID.randomUUID(),text,text,DATE,owner,MemoryTypes.View.empty(),page,semantic),
                () -> control,new PreparationContextResolver.Stages() {
                    public <T>T call(String name,Supplier<T> action) { return action.get(); }
                });
    }
    private static VideoSearchPort.Page matchedTitles(VideoSearchPort.Search query,AccessScope scope) {
        var levels=new TreeMap<Integer,List<Candidate>>();
        try {
            var selection=matcher.newInstance(query.query());
            for (var video : CATALOG.values()) {
                if (!scope.videoIds().contains(Long.parseLong(video.videoId()))) continue;
                var published=video.publishedAt().atZone(DanmakuTypes.ZONE).toLocalDate();
                if (query.startDate()!=null && (published.isBefore(query.startDate()) || !published.isBefore(query.endDate()))) continue;
                int level=(int)rank.invoke(selection,video.title());
                if (level>0) levels.computeIfAbsent(level,key -> new ArrayList<>()).add(video);
            }
        } catch (ReflectiveOperationException failure) { throw new AssertionError(failure); }
        if (levels.isEmpty()) return new VideoSearchPort.Page(List.of(),query.offset(),false);
        var best=levels.lastEntry().getValue();
        var page=best.stream().sorted(Comparator.comparing(Candidate::publishedAt).reversed())
                .skip(query.offset()).limit(query.limit()).toList();
        return new VideoSearchPort.Page(page,query.offset()+page.size(),query.offset()+page.size()<best.size());
    }
    private static String readiness(String text,PreparationContextResolver.Resolved context) {
        return new AudienceReportSpecificationResolver().validate(new Input(text,DATE,owner,context.memory(),NOW))
                .map(result -> result.question()).orElse(null);
    }
    private static DanmakuTypes.Query query(Specification spec) { return ((TaskConditions.Report)spec.typed()).query(); }
    private static List<Map<String,String>> inWindow(String key,String source,String time,DanmakuTypes.Query window) {
        return SOURCE_ROWS.get(key+source).stream().filter(row -> inWindow(LocalDateTime.parse(row.get(time).replace(' ','T')),window)).toList();
    }
    private static boolean inWindow(LocalDateTime at,DanmakuTypes.Query window) {
        return !at.isBefore(window.start()) && at.isBefore(window.end());
    }
    private static void assertBounds(List<Map<String,String>> rows,String column,com.fasterxml.jackson.databind.JsonNode expected) {
        var dates=rows.stream().map(row -> row.get(column)).sorted().toList();
        assertEquals(expected.get(0).asText(),dates.get(0));
        assertEquals(expected.get(1).asText(),dates.get(dates.size()-1));
    }
    private interface Observation { String verify() throws Throwable; }
    private DynamicTest check(int number,String description,Observation observation) {
        String id="B%02d".formatted(number);
        return DynamicTest.dynamicTest(id+" "+description,() -> {
            searches.clear();
            String result=observation.verify();
            System.out.println("STAGE6A "+id+" "+result.replace('\n',' '));
        });
    }
}

