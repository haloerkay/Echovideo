package com.tianmu.agent.preparation;

import java.time.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class CalendarWindowTest {
    @Test void confirmationFreezesTheOriginalRequestTime() {
        var date=LocalDate.of(2026,11,10);
        var at=Instant.parse("2026-11-10T05:25:16Z");
        for (String term:new String[]{"这周","近七天"}) {
            var combined=com.tianmu.agent.application.ClarificationInputs.combineSelection(
                    term+"观众反馈报告","视频42",date,at,
                    new com.tianmu.agent.application.ResourceSelection.Choice(42L,date.minusMonths(1)));
            assertTrue(combined.contains(term.equals("这周")?"2026-11-10T13:25:16":"2026-11-10T00:00"),combined);
        }
    }

    @Test void businessWeekIncludesPartialDayAndCrossesCalendarBoundaries() {
        for (var day : new String[]{"2026-11-09","2026-11-10","2027-01-01","2026-11-01"}) {
            var now=LocalDate.parse(day).atTime(13,25,16).atZone(ZoneId.of("Asia/Shanghai"));
            for (var term : new String[]{"本周","这周","这礼拜"}) {
                var q=DanmakuReportTask.parse("视频42"+term+"观众反馈报告",now.toLocalDate(),now.withZoneSameInstant(ZoneOffset.UTC));
                assertEquals(now.toLocalDate().with(DayOfWeek.MONDAY).atStartOfDay(),q.start());
                assertEquals(now.toLocalDateTime(),q.end());
            }
            for (var term : new String[]{"近七天","过去7天"}) {
                var q=DanmakuReportTask.parse("视频42"+term+"弹幕报告",now.toLocalDate(),now);
                assertEquals(now.toLocalDate().minusDays(7).atStartOfDay(),q.start());
                assertEquals(now.toLocalDate().atStartOfDay(),q.end());
            }
        }
    }

    @Test void currentWeekDayPreservesWeekdayAndRejectsWeekendOrFutureDays() {
        var friday = LocalDate.of(2026, 11, 13);
        var fridayNow = friday.atTime(15, 0, 0).atZone(ZoneId.of("Asia/Shanghai"));

        var wed = DanmakuReportTask.parse("视频21本周三的评论", friday, fridayNow);
        assertEquals(LocalDateTime.of(2026, 11, 11, 0, 0), wed.start());
        assertEquals(LocalDateTime.of(2026, 11, 12, 0, 0), wed.end());

        var mon = DanmakuReportTask.parse("视频21这周一的评论", friday, fridayNow);
        assertEquals(LocalDateTime.of(2026, 11, 9, 0, 0), mon.start());
        assertEquals(LocalDateTime.of(2026, 11, 10, 0, 0), mon.end());

        var thu = DanmakuReportTask.parse("视频21本礼拜四的评论", friday, fridayNow);
        assertEquals(LocalDateTime.of(2026, 11, 12, 0, 0), thu.start());
        assertEquals(LocalDateTime.of(2026, 11, 13, 0, 0), thu.end());

        var wholeWeek = DanmakuReportTask.parse("视频21本周的评论", friday, fridayNow);
        assertEquals(LocalDateTime.of(2026, 11, 9, 0, 0), wholeWeek.start());
        assertEquals(LocalDateTime.of(2026, 11, 13, 15, 0), wholeWeek.end());

        var measureGuard = DanmakuReportTask.parse("视频21本周一条评论", friday, fridayNow);
        assertEquals(LocalDateTime.of(2026, 11, 9, 0, 0), measureGuard.start());
        assertEquals(LocalDateTime.of(2026, 11, 13, 15, 0), measureGuard.end());

        for (String clarify : new String[]{
                "视频21本周末的评论", "视频21这周末的评论", "视频21本周日的评论",
                "视频21本周六的评论", "视频21本周五的评论", "视频21本周三四的评论",
                "视频21本周的周三的评论"}) {
            assertFalse(TaskTimeText.currentWeek(clarify), clarify);
            assertThrows(IllegalArgumentException.class,
                    () -> DanmakuReportTask.parse(clarify, friday, fridayNow), clarify);
        }
    }
}
