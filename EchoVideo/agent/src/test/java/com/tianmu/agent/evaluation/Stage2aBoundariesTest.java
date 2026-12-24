package com.tianmu.agent.evaluation;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.application.ClarificationInputs;
import com.tianmu.agent.application.PreparationContextResolver;
import com.tianmu.agent.application.ResourceSelection;
import com.tianmu.agent.core.*;
import com.tianmu.agent.core.AgentTypes.AccessScope;
import com.tianmu.agent.core.PreparationTypes.Input;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.preparation.*;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.query.VideoSearchPort.Candidate;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.CancellationToken;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;

import java.nio.file.Path;
import java.net.URLClassLoader;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.time.*;
import java.util.*;
import java.util.function.Supplier;
import java.util.stream.Collectors;

import static com.tianmu.agent.core.AnalysisContract.Source.*;
import static org.junit.jupiter.api.Assertions.*;

@EnabledIfSystemProperty(named="stage2a.output",matches=".+")
class Stage2aBoundariesTest {
    private static final LocalDate DATE=LocalDate.of(2026,11,10);
    private static final Instant AT=DATE.atStartOfDay(DanmakuTypes.ZONE).toInstant();
    private static Map<String,Map<String,String>> questions;
    private static Map<String,Candidate> catalog;
    private static AccessScope owner;
    private static Path dataset;
    private static URLClassLoader businessLoader;
    private static Constructor<?> titleMatcher;
    private static Method rank;
    private static final TaskMeaning MEANING=TaskMeaning.defaults();
    private final List<String> searches=new ArrayList<>();

    @BeforeAll static void load() throws Exception {
        var output=Path.of(System.getProperty("stage2a.output"));
        questions=FormalCsvReader.read(Path.of(System.getProperty("stage2a.questions"))).stream()
                .collect(Collectors.toMap(row->row.get("题号"),row->row));
        var entries=new ObjectMapper().readTree(output.resolve("b01-b16-catalog.json").toFile());
        catalog=new HashMap<>();
        for(var iterator=entries.fields();iterator.hasNext();){
            var entry=iterator.next();
            JsonNode row=entry.getValue();
            catalog.put(entry.getKey(),new Candidate(row.path("id").asText(),row.path("title").asText(),
                    row.path("duration_ms").asLong(),LocalDate.parse(row.path("published").asText())
                    .atStartOfDay(DanmakuTypes.ZONE).toInstant()));
        }
        owner=new AccessScope("offline","creator",catalog.values().stream().map(c->Long.parseLong(c.videoId())).collect(Collectors.toSet()));
        dataset=Path.of(System.getProperty("stage2a.dataset"));
        var compiled=Path.of(System.getProperty("stage2a.businessClasses","../target/classes")).toRealPath();
        businessLoader=new URLClassLoader(new java.net.URL[]{compiled.toUri().toURL()},ClassLoader.getPlatformClassLoader());
        var matcher=businessLoader.loadClass("com.orangecode.tianmu.agentbridge.VideoTitleSearch");
        titleMatcher=matcher.getConstructor(String.class);
        rank=matcher.getMethod("rank",String.class);
    }
    @AfterAll static void close() throws Exception {if(businessLoader!=null)businessLoader.close();}

    @Test void explicitVideoBanAndVisualDescriptionClarifyInEitherOrder() {
        var fallback = new com.tianmu.agent.core.AnalysisContract(Set.of(COMMENT, DANMAKU, VIDEO), true, null, null, false);
        for (String text : List.of("绝对不要看视频画面，顺便说说片尾那个橙色形象长啥样",
                "请描述片头的画面，但是不要看原片")) {
            var failure = assertThrows(AgentException.class, () ->
                    com.tianmu.agent.preparation.AnalysisSourceSelection.select(text, fallback));
            assertEquals("AMBIGUOUS_ANALYSIS_SOURCES", failure.code());
            assertTrue(failure.getMessage().contains("不要看视频画面"));
            assertTrue(failure.getMessage().contains(text.contains("片尾")?"片尾的画面":"片头的画面"));
            assertTrue(failure.getMessage().contains("你选哪一种"));
        }
        var comments = com.tianmu.agent.preparation.AnalysisSourceSelection.select("只看评论，不要看原片", fallback);
        assertEquals(Set.of(COMMENT), comments.sources());
    }

    @Test void e1B01ThirtyOneDaysAreRefused() {
        var q=question("B01");
        var result=prepare(q);
        assertEquals(TaskTimeText.REPORT_TIME_GUIDANCE,readiness(q,result));
        assertEquals(List.of(9L,181L),count(code("B01"),LocalDateTime.parse("2026-10-10T00:00"),LocalDateTime.parse("2026-10-11T00:00")));
    }
    @Test void e1B02ThirtyDaysAndRealSourceCounts() {
        var spec=ready(question("B02"));
        assertRange(spec,"2026-10-11T00:00","2026-11-10T00:00");
        assertEquals(Set.of(COMMENT,DANMAKU),spec.reading().sources());
        assertEquals(List.of(11436L,951L),count(code("B02"),range(spec).start(),range(spec).end()));
    }
    @Test void e1B03ConflictingVisualRequestIsClarified() {
        var q=question("B03");
        var found=prepare(q);
        var e=assertThrows(AgentException.class,()->MEANING.resolve(q,DATE,AT,found.memory(),found.videoDurationMs()));
        assertEquals("AMBIGUOUS_ANALYSIS_SOURCES",e.code());
        assertTrue(e.getMessage().contains("画面") || e.getMessage().contains("视频内容"));
    }
    @Test void e1B05SingleDayRemainsEmpty() { assertEmptyWindow("B05","2026-11-06T00:00","2026-11-07T00:00"); }
    @Test void e1B06BeforePublicationRemainsEmpty() { assertEmptyWindow("B06","2026-11-03T00:00","2026-11-07T00:00"); }
    @Test void e1B07OlderWeekDoesNotMoveIntoTheAllowedWindow() {
        var q=question("B07");
        assertEquals(TaskTimeText.REPORT_TIME_GUIDANCE,readiness(q,prepare(q)));
    }
    @Test void e1B08MisspellingAndMissingTargetBothNeedClarification() {
        String[] examples=question("B08").split("｜对照用例：");
        assertEquals(2,examples.length);
        var typo=prepare(examples[0]);assertNull(typo.memory().environment());
        assertNotNull(typo.clarification());
        assertEquals("葱烧豆付",searches.get(0));
        searches.clear();
        var missing=prepare(examples[1]);assertNull(missing.memory().environment());
        assertTrue(readiness(examples[1],missing).contains("视频"));
        assertTrue(searches.isEmpty());
    }
    @Test void e1B11FourSpokenRequestsGiveExactWindowsAndSources() {
        String[] lines=question("B11").split("｜");
        assertEquals(4,lines.length);
        var sources=List.of(Set.of(COMMENT,DANMAKU,VIDEO),Set.of(COMMENT),Set.of(COMMENT,DANMAKU,VIDEO),Set.of(COMMENT,DANMAKU,VIDEO));
        var starts=List.of("2026-11-03T00:00","2026-10-26T00:00","2026-10-11T00:00","2026-11-03T00:00");
        for(int i=0;i<lines.length;i++){
            var spec=ready(lines[i].replaceFirst("^\\d+\\.",""));
            assertEquals(sources.get(i),spec.reading().sources(),lines[i]);
            assertRange(spec,starts.get(i),"2026-11-10T00:00");
        }
    }
    @Test void e1B12VagueTimeStopsBeforeSearching() {
        var result=prepare(question("B12"));
        assertEquals(TaskTimeText.VAGUE_REPORT_TIME_GUIDANCE,result.clarification());
        assertNull(result.memory().environment());
        assertTrue(searches.isEmpty());
    }
    @Test void e1B13TwoTofuTitlesNeedSelectionAndResumeByOrdinalOrTitle() {
        String prompt=question("B13");
        var result=prepare(prompt);
        assertNull(result.memory().environment());
        var question=result.clarification();assertNotNull(question);
        assertTrue(question.contains("葱烧豆腐") && question.contains("咸蛋黄鲜虾豆腐"));
        var ordinal=ResourceSelection.chosenCandidate(question,"第二个").orElseThrow();
        var named=ResourceSelection.chosenCandidate(question,"咸蛋黄那个").orElseThrow();
        assertNotEquals(ResourceSelection.chosenCandidate(question,"第一个").orElseThrow().videoId(),ordinal.videoId());
        assertTrue(ResourceSelection.chosenCandidate(question,"豆腐那个").isEmpty());
        var spec=ready(ClarificationInputs.combineSelection(prompt,"咸蛋黄那个",DATE,AT,named));
        assertEquals(named.videoId(),range(spec).videoId());
        assertRange(spec,"2026-11-03T00:00","2026-11-10T00:00");
    }
    @Test void e1B14ContentOnlyDescriptionNeverGuessesATitle() {
        var result=prepare(question("B14"));
        assertEquals(List.of("相机过热关机",""),searches);
        assertNull(result.memory().environment());
        assertTrue(result.clarification().contains("尚未找到"));
    }
    @Test void e1B15AliasAndShortDatesUseExactThreeDays() {
        var spec=ready(question("B15"));
        assertEquals(Long.parseLong(catalog.get(code("B15")).videoId()),range(spec).videoId());
        assertRange(spec,"2026-11-07T00:00","2026-11-10T00:00");
        assertEquals(List.of(4039L,1231L),count(code("B15"),range(spec).start(),range(spec).end()));
    }
    @Test void e1B16EmotionalRequestRemainsAReportOnTheRightVideo() {
        var spec=ready(question("B16"));
        assertEquals("audience.report",spec.type());
        assertEquals(Set.of(COMMENT,DANMAKU,VIDEO),spec.reading().sources());
        assertEquals(Long.parseLong(catalog.get(code("B16")).videoId()),range(spec).videoId());
        assertEquals(List.of(58L,137L),count(code("B16"),range(spec).start(),range(spec).end()));
    }
    @Test void e1L13SelectsByTitleAndReopensVideoAndDanmaku() {
        String[] turns=question("L13").split("｜");
        String prompt=turns[0].replaceFirst("^【第 1 轮】","");
        String reply=turns[1].replaceFirst("^【第 2 轮】","");
        String creator=code("L13").split("-",2)[0]+"-";
        var sameCreator=catalog.entrySet().stream().filter(entry->entry.getKey().startsWith(creator))
                .map(entry->Long.parseLong(entry.getValue().videoId())).collect(Collectors.toSet());
        var found=prepare(prompt,new AccessScope("offline","creator",sameCreator));
        assertNotNull(found.clarification());assertNull(found.memory().environment());
        var choice=ResourceSelection.chosenCandidate(found.clarification(),reply).orElseThrow();
        var revised=ClarificationInputs.combineSelection(prompt,reply,DATE,AT,choice);
        var spec=ready(revised);
        assertEquals(Set.of(COMMENT,DANMAKU,VIDEO),spec.reading().sources());
        assertRange(spec,"2026-10-26T00:00","2026-11-10T00:00");
    }
    @Test void e1L14ChickenTitleAndLatestNoVideoInstruction() {
        var spec=ready(question("L14"));
        assertEquals(List.of("鸡翅"),searches);
        assertEquals(Set.of(COMMENT,DANMAKU),spec.reading().sources());
        assertRange(spec,"2026-11-07T00:00","2026-11-10T00:00");
    }

    private Specification ready(String text){
        var context=prepare(text);
        assertNull(context.clarification(),text);
        assertNull(readiness(text,context),text);
        var spec=MEANING.resolve(context.analysisQuery(),DATE,AT,context.memory(),context.videoDurationMs());
        assertEquals("audience.report",spec.type(),text);
        return spec;
    }
    private PreparationContextResolver.Resolved prepare(String text){
        return prepare(text,owner);
    }
    private PreparationContextResolver.Resolved prepare(String text,AccessScope scope){
        VideoSearchPort match=(query,caller,control)->{
            searches.add(query.query());
            return matchedTitles(query,caller);
        };
        var resolver=new PreparationContextResolver(null,match);
        var control=new CallControl(Instant.now().plusSeconds(30),new CancellationToken());
        var input=new PreparationContextResolver.Request(UUID.randomUUID(),text,text,DATE,scope,MemoryTypes.View.empty(),null);
        return resolver.resolve(input,()->control,new PreparationContextResolver.Stages(){
            public <T>T call(String name,Supplier<T> action){return action.get();}
        });
    }
    private static VideoSearchPort.Page matchedTitles(VideoSearchPort.Search query,AccessScope scope){
        var matches=new TreeMap<Integer,List<Candidate>>();
        try{
            var matcher=titleMatcher.newInstance(query.query());
            for(var video:catalog.values()){
                if(!scope.videoIds().contains(Long.parseLong(video.videoId())))continue;
                var published=video.publishedAt().atZone(DanmakuTypes.ZONE).toLocalDate();
                if(query.startDate()!=null && (published.isBefore(query.startDate()) || !published.isBefore(query.endDate())))continue;
                int level=(int)rank.invoke(matcher,video.title());
                if(level>0)matches.computeIfAbsent(level,ignore->new ArrayList<>()).add(video);
            }
        } catch(ReflectiveOperationException invalid) {
            throw new AssertionError("The compiled production title matcher must be available",invalid);
        }
        if(matches.isEmpty())return new VideoSearchPort.Page(List.of(),query.offset(),false);
        var best=matches.lastEntry().getValue();
        var items=best.stream().sorted(Comparator.comparing(Candidate::publishedAt).reversed()
                        .thenComparing(video->Long.parseLong(video.videoId()),Comparator.reverseOrder()))
                .skip(query.offset()).limit(query.limit()).toList();
        int next=query.offset()+items.size();
        return new VideoSearchPort.Page(items,next,best.size()>next);
    }
    private static String readiness(String text,PreparationContextResolver.Resolved context){
        return new AudienceReportSpecificationResolver().validate(new Input(text,DATE,owner,context.memory(),AT))
                .map(value->value.question()).orElse(null);
    }
    private static String question(String id){return questions.get("E1-"+id).get("用户提问");}
    private static String code(String id){return questions.get("E1-"+id).get("视频编号");}
    private static DanmakuTypes.Query range(Specification spec){return ((TaskConditions.Report)spec.typed()).query();}
    private static void assertRange(Specification spec,String start,String end){
        assertEquals(LocalDateTime.parse(start),range(spec).start());
        assertEquals(LocalDateTime.parse(end),range(spec).end());
    }
    private void assertEmptyWindow(String id,String start,String end){
        var spec=ready(question(id));assertRange(spec,start,end);
        assertEquals(List.of(0L,0L),count(code(id),range(spec).start(),range(spec).end()));
    }
    private static List<Long> count(String key, LocalDateTime start,LocalDateTime end){
        assertTrue(catalog.containsKey(key));
        return Map.of("评论","评论时间","弹幕","仿真发送时间").entrySet().stream()
                .sorted(Comparator.comparingInt(e->e.getKey().equals("评论")?0:1))
                .map(entry->FormalCsvReader.read(dataset.resolve(entry.getKey()).resolve(key+"_"+entry.getKey()+".csv"))
                        .stream().map(row->LocalDateTime.parse(row.get(entry.getValue()).replace(' ','T')))
                        .filter(at->!at.isBefore(start) && at.isBefore(end)).count()).toList();
    }
}
