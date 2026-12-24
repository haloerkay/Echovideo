package com.tianmu.agent.application;

import com.tianmu.agent.core.*;
import com.tianmu.agent.core.MemoryTypes.Focus;
import java.util.*;

/** Retains the user's own request, never an LLM-generated assertion or permission grant. */
public final class ConversationFocus {
    private ConversationFocus() {}
    private static final java.util.regex.Pattern SWITCH_TARGET = java.util.regex.Pattern.compile(
            "(?:顺手|再|也)?(?:把|看|出|分析|换[成到]).{0,12}(?:第[1-9一二三四五六七八九十]+[集期条部]|另[一外](?:条|期|个|支))");
    public static boolean continuation(String text) {
        if (text == null || SWITCH_TARGET.matcher(text).find()) return false;
        if (ConversationTopics.switchesTopic(text)) return false;
        if (MetricReference.parse(text).isPresent()) return true;
        if (text.length() <= 100 && text.matches("(?s).*(?:刚才|刚刚|上一轮|上轮|前面|上一个|刚说的).{0,12}(?:概念|定义|片名|例子|回答|说法|结论|提到的|那部电影).*"))
            return true;
        return text.length() <= 80 && !ConversationTopics.general(text) && text.matches("(?s)(?:就是|就|对[，,]?|是[的，,]?|好[的]?[，,]|行[，,]|那(?:[，,]|不看|就|改|换|按|把)?|继续|再|更|按|基于|针对|只看|只分析|仅|不看|不要|不用|这次|加上|也看|改为|换成|算了|哦对了|先别看|别管|帮我生成(?:完整)?报告).*");
    }
    /** Existing sessions can recover a goal from user words without generating a summary. */
    public static Focus recover(List<MemoryTypes.Message> recent, RequestContext page) {
        for (int i=recent.size()-1;i>=0;i--) {
            var message=recent.get(i);
            if ("user".equals(message.role()) && !continuation(message.text().strip()))
                return update(message.runId(),message.text(),page,null);
        }
        return null;
    }
    /** The selected ID has already passed the host's scope checks. */
    public static Focus confirmed(UUID runId, String message, String videoId) {
        String current = message.strip();
        if (current.length() > 500)
            current = current.substring(0, Character.isHighSurrogate(current.charAt(479)) ? 479 : 480) + " [已截断，仅供指代]";
        return new Focus(current, runId, videoId);
    }

    public static MemoryTypes.View isolateVideoSwitch(MemoryTypes.View memory, RequestContext page, String selected) {
        var prior = memory.focus();
        if (selected != null && prior != null && prior.referenceVideoId() != null
                && !selected.equals(prior.referenceVideoId()))
            return new MemoryTypes.View(memory.version(), "", List.of(), true, page, null, memory.persistent());
        return memory.withContext(page, prior);
    }

    public static Focus update(UUID runId, String message, RequestContext page, Focus prior) {
        String current = message.strip();
        String video = page == null ? null : page.videoId();
        var explicit = DanmakuTarget.matcher(current);
        if (explicit.find()) video = explicit.group(1);
        else if(page==null && prior!=null && continuation(current))video=prior.referenceVideoId();
        if (continuation(current) && prior != null && Objects.equals(video, prior.referenceVideoId())) return prior;
        return confirmed(runId, current, video);
    }
}
