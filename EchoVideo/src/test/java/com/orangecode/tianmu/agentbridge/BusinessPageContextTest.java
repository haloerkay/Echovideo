package com.orangecode.tianmu.agentbridge;

import org.springframework.jdbc.core.JdbcTemplate;
import org.junit.jupiter.api.Test;
import java.util.*;
import static org.mockito.Mockito.*;
import static org.junit.jupiter.api.Assertions.*;

class BusinessPageContextTest {
    @Test void metadataIsReadFromTheOwnedVideoAndDoesNotRequireVideoInference() {
        var db = new JdbcTemplate(new org.springframework.jdbc.datasource.DriverManagerDataSource(
                "jdbc:h2:mem:" + UUID.randomUUID() + ";MODE=MySQL;DB_CLOSE_DELAY=-1", "sa", ""));
        var principal=new BusinessAuthentication.Principal("t","10001");
        db.execute("CREATE TABLE video(video_id BIGINT PRIMARY KEY,user_id BIGINT,status INT,is_delete INT,title VARCHAR(100),duration DOUBLE,cover_url VARCHAR(2048),create_time TIMESTAMP)");
        db.execute("CREATE TABLE `user`(user_id BIGINT PRIMARY KEY,nickname VARCHAR(100))");
        db.update("INSERT INTO video VALUES(1001,10001,1,0,'动物 · 鸭子',31.698,'http://minio:9000/tianmu-upload/cover_file.jpg','2026-11-05 07:32:19')");
        var service=new BusinessMetrics(db,new BridgeProperties("t",Set.of("normal"),"Asia/Shanghai",5));
        var images=mock(com.orangecode.tianmu.application.ReportCoverImages.class);service.reportCovers(images);
        when(images.read(anyString())).thenReturn("data:image/jpeg;base64,eA==");
        var page=service.page(principal,1001L);
        verifyNoInteractions(images);assertEquals("",page.coverDataUrl());
        assertEquals("data:image/jpeg;base64,eA==",service.page(principal,1001L,true).coverDataUrl());
        verify(images).read("http://minio:9000/tianmu-upload/cover_file.jpg");
        assertEquals("1001",page.videoId());assertEquals("动物 · 鸭子",page.title());assertEquals(31698L,page.durationMs());
        assertEquals("FORBIDDEN",assertThrows(BridgeException.class,()->service.page(new BusinessAuthentication.Principal("t","10002"),1001L)).code());
        assertEquals(java.time.Instant.parse("2026-11-05T07:32:19Z"), page.publishedAt());
        db.update("UPDATE video SET create_time=NULL WHERE video_id=1001");
        assertNull(service.page(principal,1001L).publishedAt());
    }
}
