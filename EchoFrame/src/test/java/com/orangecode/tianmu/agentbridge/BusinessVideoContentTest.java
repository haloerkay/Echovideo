package com.orangecode.tianmu.agentbridge;

import io.minio.GetObjectArgs;
import io.minio.GetObjectResponse;
import io.minio.MinioClient;
import io.minio.StatObjectArgs;
import io.minio.StatObjectResponse;
import org.springframework.jdbc.core.JdbcTemplate;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import javax.imageio.ImageIO;
import java.awt.Color;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import java.util.concurrent.TimeUnit;
import static org.mockito.Mockito.*;
import static org.junit.jupiter.api.Assertions.*;

class BusinessVideoContentTest {
    @TempDir Path temporary;

    @Test void unauthorizedVideoNeverReachesObjectStorage() {
        var db=mock(JdbcTemplate.class); var minio=mock(MinioClient.class);
        var service=new BusinessVideoContent(db,minio,"tianmu-upload");
        when(db.queryForList(anyString(),any(Object[].class))).thenReturn(List.of());
        assertEquals(403,assertThrows(BridgeException.class,()->service.source(new BusinessAuthentication.Principal("tenant","1"),7)).status());
        assertEquals(403,assertThrows(BridgeException.class,()->service.exactFrame(new BusinessAuthentication.Principal("tenant","1"),7,"version",127)).status());
        verifyNoInteractions(minio);
    }
    @Test void arbitraryMediaUrlsCannotBeFetched() {
        var db=mock(JdbcTemplate.class); var minio=mock(MinioClient.class);
        when(db.queryForList(anyString(),any(Object[].class))).thenReturn(List.of(Map.of("file_url","http://127.0.0.1/private.mp4","duration",10)));
        var service=new BusinessVideoContent(db,minio,"tianmu-upload");
        assertEquals(422,assertThrows(BridgeException.class,()->service.source(new BusinessAuthentication.Principal("tenant","1"),7)).status());
        verifyNoInteractions(minio);
    }

    @Test void rejectsStaleVersionOutsideRangesAndExcessiveFrameLimitsWithoutEncoder() throws Exception {
        var db=mock(JdbcTemplate.class);
        when(db.queryForList(anyString(),any(Object[].class))).thenReturn(List.of(Map.of("file_url","http://local/tianmu-upload/two-colors.mp4","duration",12)));
        var minio=mock(MinioClient.class);
        var stat=mock(StatObjectResponse.class);
        when(stat.etag()).thenReturn("fixture");
        when(stat.size()).thenReturn(1024L);
        when(minio.statObject(any(StatObjectArgs.class))).thenReturn(stat);
        var service=new BusinessVideoContent(db,minio,"tianmu-upload");
        var principal=new BusinessAuthentication.Principal("tenant","1");
        var version=service.source(principal,7).sourceVersion();
        assertEquals(409,assertThrows(BridgeException.class,()->service.exactFrame(principal,7,"stale",527)).status());
        assertEquals(400,assertThrows(BridgeException.class,()->service.exactFrame(principal,7,version,12000)).status());
        assertEquals(400,assertThrows(BridgeException.class,()->service.sample(principal,7,version,0,12_000,13)).status());
        assertEquals(400,assertThrows(BridgeException.class,()->service.sample(principal,7,version,0,12_000,0)).status());
        verify(minio,never()).getObject(any(GetObjectArgs.class));
    }

    @Test void exactFrameUsesTheRequestedMillisecondAndRejectsStaleOrOutsideRanges() throws Exception {
        ffmpegAvailable();
        Path input=temporary.resolve("two-colors.mp4");
        var ffmpeg=new ProcessBuilder("ffmpeg","-nostdin","-v","error","-f","lavfi","-i","color=red:s=64x32:r=25:d=6",
                "-f","lavfi","-i","color=blue:s=64x32:r=25:d=6","-filter_complex","[0:v][1:v]concat=n=2:v=1:a=0[out]",
                "-map","[out]","-c:v","mpeg4","-threads","1",input.toString()).redirectErrorStream(true).start();
        try{
            assertTrue(ffmpeg.waitFor(10,TimeUnit.SECONDS));
            assertEquals(0,ffmpeg.exitValue(),()->"Could not create local video fixture");
        }finally{if(ffmpeg.isAlive())ffmpeg.destroyForcibly();}
        byte[] bytes=Files.readAllBytes(input);
        var db=mock(JdbcTemplate.class);
        when(db.queryForList(anyString(),any(Object[].class))).thenReturn(List.of(Map.of("file_url","http://local/tianmu-upload/two-colors.mp4","duration",12)));
        var minio=mock(MinioClient.class);
        var stat=mock(StatObjectResponse.class);
        when(stat.etag()).thenReturn("fixture");when(stat.size()).thenReturn((long)bytes.length);
        when(minio.statObject(any(StatObjectArgs.class))).thenReturn(stat);
        when(minio.getObject(any(GetObjectArgs.class))).thenAnswer(call->{
            var body=mock(GetObjectResponse.class);
            var inputBytes=new ByteArrayInputStream(bytes);
            when(body.read(any(byte[].class))).thenAnswer(read->inputBytes.read(read.getArgument(0,byte[].class)));
            return body;
        });
        var service=new BusinessVideoContent(db,minio,"tianmu-upload");
        var principal=new BusinessAuthentication.Principal("tenant","1");
        var version=service.source(principal,7).sourceVersion();
        assertEquals(409,assertThrows(BridgeException.class,()->service.exactFrame(principal,7,"stale",527)).status());
        assertEquals(400,assertThrows(BridgeException.class,()->service.exactFrame(principal,7,version,12000)).status());
        verify(minio,never()).getObject(any(GetObjectArgs.class));
        var before=service.exactFrame(principal,7,version,173);
        var after=service.exactFrame(principal,7,version,6527);
        var red=color(before);var blue=color(after);
        assertEquals(173,before.atMs());assertTrue(red.getRed()>200 && red.getBlue()<40);
        assertEquals(6527,after.atMs());assertTrue(blue.getBlue()>200 && blue.getRed()<40);

        var standard = service.sample(principal, 7, version, 0, 12_000);
        var limited = service.sample(principal, 7, version, 0, 12_000, 6);
        assertEquals(12, standard.frames().size());
        assertEquals(List.of(1000L, 3000L, 5000L, 7000L, 9000L, 11000L),
                limited.frames().stream().map(BusinessVideoContent.Frame::atMs).toList());
        assertTrue(color(limited.frames().get(0)).getRed() > 200);
        assertTrue(color(limited.frames().get(5)).getBlue() > 200);
        assertEquals(400, assertThrows(BridgeException.class,
                () -> service.sample(principal, 7, version, 0, 12_000, 13)).status());
    }

    private static void ffmpegAvailable() throws Exception {
        try {
            var process = new ProcessBuilder("ffmpeg", "-version")
                    .redirectOutput(ProcessBuilder.Redirect.DISCARD)
                    .redirectError(ProcessBuilder.Redirect.DISCARD)
                    .start();
            try {
                Assumptions.assumeTrue(process.waitFor(5, TimeUnit.SECONDS) && process.exitValue() == 0);
            } finally {
                if (process.isAlive()) process.destroyForcibly();
            }
        } catch (IOException e) {
            Assumptions.abort("FFmpeg integration requires the runtime encoder");
        }
    }

    private static Color color(BusinessVideoContent.Frame frame) throws Exception {
        var image=ImageIO.read(new ByteArrayInputStream(Base64.getDecoder().decode(frame.jpegBase64())));
        return new Color(image.getRGB(16,16));
    }
}
