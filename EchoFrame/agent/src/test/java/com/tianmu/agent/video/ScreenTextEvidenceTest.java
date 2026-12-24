package com.tianmu.agent.video;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.VideoContent;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class ScreenTextEvidenceTest {
    @Test void enlargesFineStrokesAndKeepsTheWholeFrame() throws Exception {
        var image = new java.awt.image.BufferedImage(800, 450, 1);
        var g = image.createGraphics();
        g.setColor(java.awt.Color.RED);
        g.fillRect(0, 0, 40, 40);
        g.setColor(java.awt.Color.WHITE);
        for (int x = 220; x < 360; x += 4) g.fillRect(x, 160, 2, 18);
        g.dispose();
        String encoded = ScreenTextFrame.enlarge(jpeg(image));
        var result = FrameComposer.decode(encoded);
        assertEquals(800, result.getWidth());
        assertTrue(result.getHeight() > 450 && result.getHeight() <= 800);
        assertTrue(encoded.length() <= 140_000);
        assertTrue(new java.awt.Color(result.getRGB(20, 20)).getRed() > 200);
        int bright = 0;
        for (int y = 450; y < result.getHeight(); y++)
            for (int x = 0; x < 800; x++) if ((result.getRGB(x,y) & 255) > 170) bright++;
        assertTrue(bright > 2000);
    }

    @Test void prefersTransientLineOverPrintedLabelAndSubtitleWithoutReusingIt() throws Exception {
        var frame = new java.awt.image.BufferedImage(640,360,1);
        var g = frame.createGraphics();
        g.setColor(java.awt.Color.WHITE);
        for (int x=390;x<560;x+=4) g.fillRect(x,120,2,36);
        g.fillRect(220,330,200,14);
        g.setColor(java.awt.Color.YELLOW);
        for (int x=130;x<190;x+=4) g.fillRect(x,155,2,10);
        g.dispose();
        var enlarged=FrameComposer.decode(ScreenTextFrame.enlarge(jpeg(frame)));
        int yellow=0;
        for (int y=364;y<enlarged.getHeight();y++) for (int x=0;x<640;x++) {
            int rgb=enlarged.getRGB(x,y);
            if ((rgb>>8&255)>165 && (rgb&255)<100) yellow++;
        }
        assertTrue(yellow>1000);
        g=frame.createGraphics();
        g.setColor(java.awt.Color.BLACK);
        g.fillRect(120,140,100,40);
        g.dispose();
        var next=FrameComposer.decode(ScreenTextFrame.enlarge(jpeg(frame)));
        for (int y=364;y<next.getHeight();y++) for (int x=0;x<640;x++) {
            int rgb=next.getRGB(x,y);
            assertFalse((rgb>>8&255)>165 && (rgb&255)<100);
        }
    }

    @Test void keepsOriginalForBlankPortraitOrUnreadableInput() throws Exception {
        for (String data : List.of(jpeg(new java.awt.image.BufferedImage(640,360,1)),
                jpeg(new java.awt.image.BufferedImage(360,640,1)), "invalid"))
            assertEquals(data, ScreenTextFrame.enlarge(data));
    }

    private static String jpeg(java.awt.image.BufferedImage image) throws Exception {
        var out = new java.io.ByteArrayOutputStream();
        javax.imageio.ImageIO.write(image, "jpeg", out);
        return java.util.Base64.getEncoder().encodeToString(out.toByteArray());
    }

    @Test void keepsAnchoredVisibleFieldsAndDropsUnapprovedParameters() throws Exception {
        var json = new ObjectMapper();
        var source = new VideoContent.Source(31L, "a".repeat(64), 8_000L);
        var media = new VideoContent.Media(source, 1_000L, 5_000L,
                List.of(new VideoContent.Frame(2_000L, "jpeg"), new VideoContent.Frame(3_000L, "jpeg")), "");
        var input = json.readTree("""
                {
                  "summary": "模型推断的未知参数",
                  "moments": [
                    {"atMs":2000,"heading":"影片设置","status":"ON","subtitle":"大约需要3分钟",
                     "observation":"凭空补的选项为 5000"},
                    {"atMs":3000,"heading":"24.3 kHz","warning":"请关机！","subtitle":"500Mbps","gain":"20"},
                    {"atMs":4000,"heading":"未采样的标题"}
                  ]
                }
                """);
        var result = ScreenTextEvidence.normalize(json, media, input);
        assertEquals(2, result.path("moments").size());
        assertEquals("标题 · 影片设置\n状态 · ON\n画面字幕 · 大约需要3分钟",
                result.path("moments").get(0).path("observation").asText());
        assertEquals("警告 · 请关机！", result.path("moments").get(1).path("observation").asText());
        assertFalse(result.toString().contains("500"));
        assertFalse(result.toString().contains("未采样"));
        assertFalse(result.toString().contains("推断"));
    }

    @Test void distinguishesHighlightedLabelsFromValuesAndDoesNotGuessUnclearText() throws Exception {
        assertTrue(ScreenTextEvidence.PROMPT.contains("高亮选中行"));
        assertTrue(ScreenTextEvidence.PROMPT.contains("逐字核对"));
        var json=new ObjectMapper();
        var media=new VideoContent.Media(new VideoContent.Source(2,"a".repeat(64),5000),0,5000,
                List.of(new VideoContent.Frame(300,"jpeg"),new VideoContent.Frame(700,"jpeg")),"");
        var result=ScreenTextEvidence.normalize(json,media,json.readTree("""
                {"moments":[{"atMs":300,"heading":"显示模式","status":"1080P"},
                            {"atMs":700,"heading":null},{"atMs":800,"heading":"其他设置"}]}
                """));
        assertEquals(1,result.path("moments").size());
        assertEquals("标题 · 显示模式",result.path("moments").get(0).path("observation").asText());
    }
}
