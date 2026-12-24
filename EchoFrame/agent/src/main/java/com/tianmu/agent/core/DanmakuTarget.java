package com.tianmu.agent.core;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Video and live-room names resolve to the same authorized videoId namespace. */
public final class DanmakuTarget {
    private DanmakuTarget() {}
    public static final String ID_PATTERN = "(?:(?:https?://[a-zA-Z0-9.\\-]+(?::\\d{1,5})?)?/video/|(?:视频|直播间)(?:\\s*(?:ID|编号|号|序号))?|视频编号|视频号|视频序号|编号为|(?<![A-Za-z0-9_])video_?id(?![A-Za-z_]))\\s*[:：=#]?\\s*(\\d+)(?![\\d.\\-/年月])";
    private static final Pattern IDS = Pattern.compile(ID_PATTERN, Pattern.CASE_INSENSITIVE);
    public static Matcher matcher(String text) { return IDS.matcher(text); }
}
