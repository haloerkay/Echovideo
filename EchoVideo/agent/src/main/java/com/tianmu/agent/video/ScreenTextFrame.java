package com.tianmu.agent.video;

import com.tianmu.agent.core.AgentException;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.Base64;
import javax.imageio.ImageIO;

/** Attach a detail strip inside the same sampled image, never as an extra time point. */
final class ScreenTextFrame {
    private ScreenTextFrame() {}

    static String enlarge(String original) {
        try {
            var frame = FrameComposer.decode(original);
            int w = frame.getWidth(), h = frame.getHeight();
            if (w < 320 || h < 180 || h > w * 3 / 4) return original;
            int strip = Math.min(w - h - 4, w / 3);
            var detail = isolatedLine(frame, w / 4, strip / 4);
            if (detail == null) detail = denseRegion(frame, w / 2, strip / 2);
            if (detail == null) return original;
            var image = new BufferedImage(w, h + 4 + strip, BufferedImage.TYPE_INT_RGB);
            var g = image.createGraphics();
            try {
                g.drawImage(frame, 0, 0, null);
                g.setRenderingHint(RenderingHints.KEY_INTERPOLATION, RenderingHints.VALUE_INTERPOLATION_BICUBIC);
                g.drawImage(detail, 0, h + 4, w, strip, null);
            } finally {
                g.dispose();
            }
            var out = new ByteArrayOutputStream();
            if (!ImageIO.write(image, "jpeg", out) || out.size() > 105_000) return original;
            return Base64.getEncoder().encodeToString(out.toByteArray());
        } catch (IOException | IllegalArgumentException | AgentException e) {
            return original;
        }
    }

    // A short bright message on a dark display has fewer edges than a printed label.
    // Prefer small lines surrounded by a quiet margin, excluding the subtitle band.
    private static BufferedImage isolatedLine(BufferedImage image, int width, int height) {
        int w=image.getWidth(), rows=image.getHeight()*4/5;
        int[][] lit=new int[rows+1][w+1];
        for (int y=0; y<rows; y++) {
            int sum=0;
            for (int x=0; x<w; x++) {
                int rgb=image.getRGB(x,y);
                if (((rgb>>16&255)+2*(rgb>>8&255)+(rgb&255))/4>75) sum++;
                lit[y+1][x+1]=lit[y][x+1]+sum;
            }
        }
        int best=width*height/150, left=-1, top=0;
        for (int y=0; y+height<=rows; y+=2) for (int x=0; x+width<=w; x+=2) {
            int inner=count(lit,x+width/5,y+height/4,width*3/5,height/2);
            if (inner<=best || inner>width*height/12 || count(lit,x,y,width,height)>inner+3) continue;
            if (count(lit,x+width/5,y+height/4,width/4,height/2)<inner/8
                    || count(lit,x+width*11/20,y+height/4,width/4,height/2)<inner/8) continue;
            left=x; top=y; best=inner;
        }
        return left<0 ? null : image.getSubimage(left,top,width,height);
    }

    private static int count(int[][] sums,int x,int y,int w,int h) {
        return sums[y+h][x+w]-sums[y+h][x]-sums[y][x+w]+sums[y][x];
    }

    // Count sharp horizontal brightness changes over a sliding window. Avoid the subtitle band.
    private static BufferedImage denseRegion(BufferedImage image, int width, int height) {
        int w = image.getWidth(), rows = image.getHeight() * 4 / 5;
        int[] sums = new int[w + 1];
        int[][] ring = new int[height][w + 1];
        int best = width * height / 50; // Require edges in at least 2% of the window.
        int left = -1, top = 0;
        for (int y = 0; y < rows; y++) {
            int[] line = ring[y % height];
            int previous = 0, edges = 0;
            for (int x = 1; x <= w; x++) {
                int rgb = image.getRGB(x - 1, y);
                int brightness = ((rgb >> 16 & 255) + 2 * (rgb >> 8 & 255) + (rgb & 255)) / 4;
                if (x > 1 && Math.abs(brightness - previous) >= 55) edges++;
                previous = brightness;
                sums[x] += edges - line[x];
                line[x] = edges;
                if (x >= width && y + 1 >= height && sums[x] - sums[x - width] > best) {
                    best = sums[x] - sums[x - width];
                    left = x - width;
                    top = y + 1 - height;
                }
            }
        }
        return left < 0 ? null : image.getSubimage(left, top, width, height);
    }
}
