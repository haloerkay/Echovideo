package com.tianmu.agent.api;

import com.tianmu.agent.access.IdentityPort;
import com.tianmu.agent.adapters.storage.MemoryRunRepository;
import com.tianmu.agent.application.ClarificationInputs;
import com.tianmu.agent.application.ResourceSelection;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.core.AgentTypes.*;
import com.tianmu.agent.core.PreparationTypes.*;
import com.tianmu.agent.core.StopReason;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.query.VideoSearchPort.Candidate;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;

import java.time.Instant;
import java.time.LocalDate;
import java.util.*;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class Stage7bVideoPickerEndpointTest {

    @Test
    @SuppressWarnings("unchecked")
    void mineVideosEndpointValidatesAuthParamsAndPagination() {
        IdentityPort identity = mock(IdentityPort.class);
        VideoSearchPort search = mock(VideoSearchPort.class);
        ObjectProvider<VideoSearchPort> provider = mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(search);

        var owner = new AccessScope("t", "creator-1", Set.of(10008L, 10013L), "", Set.of(10008L, 10013L));
        when(identity.authenticate("valid-tok")).thenReturn(owner);
        when(search.search(any(), eq(owner), any())).thenAnswer(inv -> {
            VideoSearchPort.Search req = inv.getArgument(0);
            var c1 = new Candidate("10013", "葱烧豆腐 | 唯一的缺点是特别费白米饭", 61000L, Instant.parse("2026-10-30T00:00:00Z"));
            var items = req.query().isEmpty() || "豆腐".contains(req.query()) || c1.title().contains(req.query())
                    ? List.of(c1) : List.<Candidate>of();
            return new VideoSearchPort.Page(items, req.offset() + items.size(), req.limit() == 1);
        });

        var controller = new CreatorAccessController(identity, provider);

        assertEquals("UNAUTHORIZED", assertThrows(AgentException.class, () -> controller.mine("", 0, 10, null)).code());
        assertEquals("INVALID_REQUEST", assertThrows(AgentException.class, () -> controller.mine("", 0, 21, "Bearer valid-tok")).code());
        assertEquals("INVALID_REQUEST", assertThrows(AgentException.class, () -> controller.mine("", -1, 10, "Bearer valid-tok")).code());
        verifyNoInteractions(search);

        var res = controller.mine("豆腐", 0, 1, "Bearer valid-tok");
        assertEquals(1, res.get("nextOffset"));
        assertEquals(true, res.get("hasMore"));
        var items = (List<Map<String, Object>>) res.get("items");
        assertEquals(1, items.size());
        assertEquals("10013", items.get(0).get("videoId"));
        assertEquals("葱烧豆腐 | 唯一的缺点是特别费白米饭", items.get(0).get("title"));

        assertThrows(AgentException.class, () -> controller.history(1L,null));
        assertThrows(AgentException.class, () -> controller.history(0L,"Bearer valid-tok"));
        assertEquals(items,controller.history(10014L,"Bearer valid-tok").get("items"));
        verify(search).search(eq(new VideoSearchPort.Search("",null,null,0,10,10014L)),eq(owner),any());
        var lastPageLink = controller.mine("豆腐", 999, 1, "Bearer valid-tok");
        assertEquals(1000, lastPageLink.get("nextOffset"));
        assertEquals(true, lastPageLink.get("hasMore"));
        var lastPage = controller.mine("豆腐", 1000, 1, "Bearer valid-tok");
        assertEquals(1000, lastPage.get("nextOffset"));
        assertEquals(false, lastPage.get("hasMore"));
        assertEquals(items, lastPage.get("items"));
        assertEquals("INVALID_REQUEST", assertThrows(AgentException.class,
                () -> controller.mine("豆腐", 1001, 1, "Bearer valid-tok")).code());
    }

    @Test
    void clarificationInputsPreservesOralDanmakuFeedbackQueriesWithoutRewritingToMetricCount() {
        LocalDate biz = LocalDate.of(2026, 11, 10);
        Instant at = Instant.parse("2026-11-10T02:00:00Z");

        String o001 = "帮我瞄一眼前7天佳能R5二代那期评论区和弹幕，大家到底都在杠什么呀？";
        String combined001 = ClarificationInputs.combine(o001, "视频10001", biz, at);
        assertFalse(combined001.contains("弹幕数"), combined001);
        assertTrue(combined001.startsWith("视频10001 "));
        assertTrue(combined001.contains("佳能R5二代"));

        String o006 = "红警第一集坐标那期最近30天看的人都在弹幕里夸啥吐槽啥，带上片子梳理下。";
        var choice = new ResourceSelection.Choice(10007L, LocalDate.of(2026, 9, 22));
        String combined006 = ClarificationInputs.combineSelection(o006, "视频10007", biz, at, choice);
        assertFalse(combined006.contains("弹幕数"), combined006);
        assertTrue(combined006.startsWith("视频10007 "));
        assertTrue(combined006.contains("夸啥吐槽啥"));

        String o018 = "刚发一个月的这集评论没几条是吧？那把近30天弹幕挑重头给我捋明白，对照着片子看。";
        String combined018 = ClarificationInputs.combine(o018, "视频10007", biz, at);
        assertFalse(combined018.contains("弹幕数"), combined018);
        assertTrue(combined018.startsWith("视频10007 "));
        assertTrue(combined018.contains("捋明白"));

        String chatColloquial1 = "红警第一集最近30天弹幕都在聊啥";
        assertTrue(ClarificationInputs.isFeedbackAnalysis(chatColloquial1));
        String combinedColloquial1 = ClarificationInputs.combine(chatColloquial1, "视频10007", biz, at);
        assertFalse(combinedColloquial1.contains("弹幕数"), combinedColloquial1);
        assertTrue(combinedColloquial1.startsWith("视频10007 "), combinedColloquial1);
        assertTrue(combinedColloquial1.contains("聊啥"), combinedColloquial1);

        String chatColloquial2 = "这条片子最近7天弹幕都说啥了";
        assertTrue(ClarificationInputs.isFeedbackAnalysis(chatColloquial2));
        String combinedColloquial2 = ClarificationInputs.combine(chatColloquial2, "视频10007", biz, at);
        assertFalse(combinedColloquial2.contains("弹幕数"), combinedColloquial2);
        assertTrue(combinedColloquial2.startsWith("视频10007 "), combinedColloquial2);
        assertTrue(combinedColloquial2.contains("说啥"), combinedColloquial2);

        String pureDanmakuSay = "最近7天弹幕都说啥了";
        assertTrue(ClarificationInputs.isFeedbackAnalysis(pureDanmakuSay));
        String combinedPureSay = ClarificationInputs.combine(pureDanmakuSay, "视频10007", biz, at);
        assertFalse(combinedPureSay.contains("弹幕数"), combinedPureSay);
        assertTrue(combinedPureSay.startsWith("视频10007 "), combinedPureSay);

        String metricQuery = "红警第一集昨天有多少条弹幕";
        assertFalse(ClarificationInputs.isFeedbackAnalysis(metricQuery));
        String combinedMetric = ClarificationInputs.combine(metricQuery, "视频10007", biz, at);
        assertEquals("查询视频10007 2026-11-09的弹幕数", combinedMetric);
    }

    @Test
    void memoryRunRepositoryAllowsResumingVideoClarificationOnOralFeedbackQuery() {
        var repo = new MemoryRunRepository();
        var owner = new AccessScope("t", "u", Set.of(10007L, 10008L), "", Set.of(10007L, 10008L));

        String original = "红警坐标那期最近30天看的人都在弹幕里夸啥吐槽啥，带上片子梳理下。";
        var created = repo.create(original, owner, null, "k1", null, null);
        var originRun = created.run();

        String question = "找到了多条视频，请选一条：\n1. 红警第一集（视频10007 · 2026-09-22）\n2. 红警第二集（视频10008 · 2026-10-04）\n可以回复“第一个”、“第二个”、片名关键词或视频ID。";
        var prep = new PreparedRequest(original, original, Emotion.UNKNOWN, Set.of(), Set.of(), Intent.OTHER,
                new Specification("resource.lookup", Map.of("selection_required", true), Map.of()));
        originRun.prepared(new Result(Route.HARNESS, prep, null, null));
        originRun.clarify(question);

        var pending = repo.create(original,owner,null,"selection",null,null).run();
        pending.prepared(new Result(Route.CLARIFY,prep,null,question));
        pending.clarify(question);
        var other = new AccessScope("t","another",Set.of(10007L,10008L));
        assertEquals("SESSION_NOT_FOUND",assertThrows(AgentException.class,
                () -> repo.create("第一条",other,pending.sessionId,"other",pending.id,null)).code());
        assertThrows(AgentException.class,()->repo.reportClarificationVideo(pending.id,pending.sessionId,other,"第一条"));
        assertTrue(repo.reportClarificationVideo(pending.id,pending.sessionId,owner,"视频10009").isEmpty());
        assertEquals(10007L,repo.reportClarificationVideo(pending.id,pending.sessionId,owner,"第一条").orElseThrow());
        var resumed = repo.create("视频10007", owner, originRun.sessionId, "k2", originRun.id, null);
        assertTrue(resumed.run().query().startsWith("视频10007 "));
        assertFalse(resumed.run().query().contains("弹幕数"));
        assertNotEquals(StopReason.USER_CANCELLED, resumed.run().snapshot().stopReason());
    }
}
