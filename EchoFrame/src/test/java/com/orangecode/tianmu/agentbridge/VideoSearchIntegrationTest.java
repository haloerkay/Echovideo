package com.orangecode.tianmu.agentbridge;

import java.time.*;
import java.util.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import static org.junit.jupiter.api.Assertions.*;

@EnabledIfEnvironmentVariable(named="BUSINESS_SEARCH_IT",matches="true")
class VideoSearchIntegrationTest {
    @Test void authorScopeLiteralKeywordsPublicationBoundsAndPagination(){
        String url=System.getenv("BUSINESS_SEARCH_JDBC_URL");
        assertTrue(url.matches("jdbc:mysql://[^/]+/[^?]*_it(?:\\?.*)?"));
        var source=new DriverManagerDataSource(url,"root","ci-only-test-password");var db=new JdbcTemplate(source);
        db.execute("CREATE TABLE IF NOT EXISTS video(video_id BIGINT PRIMARY KEY,user_id BIGINT,title VARCHAR(300),duration DOUBLE,create_time DATETIME,is_delete INT)");
        db.update("DELETE FROM video");
        for(long id=1;id<=5;id++)db.update("INSERT INTO video VALUES(?,?,?,?,?,?)",id,id==4?2:1,"小鸭100% "+id,31,"2026-10-28 10:00:00",id==5?1:0);
        db.update("INSERT INTO video VALUES(6,1,'小鸭100% boundary',31,'2026-11-02 00:00:00',0)");
        var metrics=new BusinessMetrics(db,new BridgeProperties("fixture",Set.of("1"),"Asia/Shanghai",2));
        var principal=new BusinessAuthentication.Principal("fixture","1");
        var first=metrics.search(principal,"100%",LocalDate.of(2026,10,26),LocalDate.of(2026,11,2),0,2);
        assertEquals(List.of("3","2"),first.items().stream().map(BusinessMetrics.VideoCandidate::videoId).toList());
        assertTrue(first.hasMore());assertEquals(2,first.nextOffset());
        assertEquals(Instant.parse("2026-10-28T02:00:00Z"),first.items().get(0).publishedAt());assertEquals(31000,first.items().get(0).durationMs());
        var second=metrics.search(principal,"100%",LocalDate.of(2026,10,26),LocalDate.of(2026,11,2),2,2);
        assertEquals(List.of("1"),second.items().stream().map(BusinessMetrics.VideoCandidate::videoId).toList());assertFalse(second.hasMore());
        assertTrue(metrics.search(principal,"' OR 1=1 --",null,null,0,10).items().isEmpty());
        assertThrows(BridgeException.class,()->metrics.search(principal,"",null,null,0,21));
        var secondOwner = new BusinessAuthentication.Principal("fixture","2");
        db.update("DELETE FROM video");
        db.update("INSERT INTO video VALUES(10,1,'山谷豆腐',5,'2016-04-03',0),"
                + "(11,2,'山谷豆腐',5,'2026-04-03',0),(12,2,'远山豆腐',5,'2026-04-02',0),"
                + "(13,1,'过期豆腐',5,'2026-04-04',1),(14,1,'自制豆腐',5,'2026-04-05',0)");
        assertTrue(metrics.search(principal,"远山",null,null,0,20).items().isEmpty());
        assertEquals("11",metrics.search(secondOwner,"山谷豆腐",null,null,0,1).items().get(0).videoId());
        var ids = Set.of(10L,11L,12L,13L,14L);
        assertEquals(Set.of(10L,14L),metrics.allowed(principal,ids));
        assertEquals(Set.of(11L,12L),metrics.allowed(secondOwner,ids));
        for (String term : List.of("", "豆腐", "toufu", "豆付")) {
            var a = metrics.search(principal,term,null,null,0,1);
            assertTrue(a.hasMore(),term);
            assertEquals("14",a.items().get(0).videoId());
            var b = metrics.search(principal,term,null,null,a.nextOffset(),1);
            assertFalse(b.hasMore());
            assertEquals("10",b.items().get(0).videoId());
        }
        assertTrue(metrics.search(principal,"",null,null,0,20,11L).items().isEmpty());
        db.update("INSERT INTO video WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<600)"
                + " SELECT n+100,1,'新作',1,'2026-05-01',0 FROM seq UNION ALL SELECT n+800,1,'新作',1,'2026-05-01',0 FROM seq");
        var seen = new HashSet<String>();
        Long cursor = null;
        while (true) {
            var page = metrics.search(principal,"",null,null,0,20,cursor);
            for (var item : page.items()) assertTrue(seen.add(item.videoId()));
            if (!page.hasMore()) break;
            cursor = Long.valueOf(page.items().get(19).videoId());
        }
        assertEquals(1202,seen.size());
        assertTrue(seen.contains("10"));
        db.update("UPDATE video SET user_id=2 WHERE video_id=10");
        assertTrue(metrics.allowed(principal,Set.of(10L)).isEmpty());
        assertTrue(metrics.search(principal,"山谷豆腐",null,null,0,10).items().isEmpty());
    }
}
