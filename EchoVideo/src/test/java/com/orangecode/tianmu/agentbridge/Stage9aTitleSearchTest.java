package com.orangecode.tianmu.agentbridge;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;

/** Stage 9A: spoken word order and currency words stay generic title signals. */
class Stage9aTitleSearchTest {
    @Test void reorderedMultiCharacterBlocksAndSpokenCurrencyMatchWithoutAliases() {
        assertEquals(VideoTitleSearch.NORMALIZED,
                new VideoTitleSearch("R5 佳能").rank("佳能 R5 深度体验"));
        assertEquals(VideoTitleSearch.NORMALIZED,
                new VideoTitleSearch("30块以内露营灯").rank("露营灯 30 元以内 实测"));
        assertNotEquals(VideoTitleSearch.NORMALIZED,
                new VideoTitleSearch("露营灯五十次").rank("露营灯摔了一百次"));
        assertNotEquals(VideoTitleSearch.NORMALIZED,
                new VideoTitleSearch("评测").rank("完全无关的日常记录"));
    }

    @Test void reorderedQueriesRequireTheExactDigitOrEpisode() {
        String firstEpisode = "【鲍里斯：红色利刃】红色警戒电影级AI短片 第一集 坐标";
        String secondEpisode = "【鲍里斯：红色利刃】红色警戒电影级AI短片第二集";

        var third = new VideoTitleSearch("红色警戒 3");
        assertNotEquals(VideoTitleSearch.NORMALIZED, third.rank(firstEpisode));
        assertNotEquals(VideoTitleSearch.NORMALIZED, third.rank(secondEpisode));
        assertNotEquals(VideoTitleSearch.NORMALIZED, new VideoTitleSearch("红色警戒 1").rank(secondEpisode));
        assertNotEquals(VideoTitleSearch.NORMALIZED,
                new VideoTitleSearch("iPhone 9").rank("选哪个？iPhone 18 Pro&Duo深度上手"));
        assertNotEquals(VideoTitleSearch.NORMALIZED, new VideoTitleSearch("R5 佳能").rank("佳能 R6 深度体验"));

        var second = new VideoTitleSearch("第二集 红色警戒");
        assertEquals(VideoTitleSearch.NORMALIZED, second.rank(secondEpisode));
        assertNotEquals(VideoTitleSearch.NORMALIZED, second.rank(firstEpisode));
    }
}
