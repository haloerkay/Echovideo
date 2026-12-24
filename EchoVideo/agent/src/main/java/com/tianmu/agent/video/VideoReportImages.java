package com.tianmu.agent.video;

import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.VideoContent;

import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.Base64;
import javax.imageio.ImageIO;

public final class VideoReportImages {
    private static final int MAX_JPEG_BYTES=18_000;
    private VideoReportImages(){}

    static VideoContent.Frame thumbnail(VideoContent.Frame frame){
        return thumbnail(frame,MAX_JPEG_BYTES);
    }

    public static VideoContent.Frame compactFrame(VideoContent.Frame frame){
        return frame.jpegBase64().length()<=12_000?frame:thumbnail(frame,9_000);
    }

    public static String compactCover(String cover){
        if(!cover.startsWith("data:image/") || cover.length()>350_000)return "";
        int comma=cover.indexOf(',');
        if(comma<0)return "";
        String encoded=cover.substring(comma+1);
        var frame=thumbnail(new VideoContent.Frame(0,encoded),6_000);
        return frame==null?"":"data:image/jpeg;base64,"+frame.jpegBase64();
    }

    private static VideoContent.Frame thumbnail(VideoContent.Frame frame,int limit){
        try{
            var image=FrameComposer.decode(frame.jpegBase64());
            for(int edge:new int[]{384,256,128,64}){
                double scale=Math.min(1.0,edge/(double)Math.max(image.getWidth(),image.getHeight()));
                int width=Math.max(1,(int)Math.round(image.getWidth()*scale));
                int height=Math.max(1,(int)Math.round(image.getHeight()*scale));
                var scaled=new BufferedImage(width,height,BufferedImage.TYPE_INT_RGB);
                var graphics=scaled.createGraphics();
                try{
                    graphics.setRenderingHint(RenderingHints.KEY_INTERPOLATION,RenderingHints.VALUE_INTERPOLATION_BILINEAR);
                    graphics.drawImage(image,0,0,width,height,null);
                }finally{graphics.dispose();}
                var jpeg=new ByteArrayOutputStream();
                if(ImageIO.write(scaled,"jpeg",jpeg) && jpeg.size()<=limit)
                    return new VideoContent.Frame(frame.atMs(),Base64.getEncoder().encodeToString(jpeg.toByteArray()));
            }
        }catch(IOException | IllegalArgumentException | AgentException invalid){
            // Display images are optional. A missing image does not change accepted visual facts.
        }
        return null;
    }
}
