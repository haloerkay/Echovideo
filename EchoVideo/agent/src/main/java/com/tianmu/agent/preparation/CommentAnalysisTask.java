package com.tianmu.agent.preparation;

import com.tianmu.agent.core.ConversationTopics;

public final class CommentAnalysisTask {
    private CommentAnalysisTask() {}
    public static boolean requested(String text) {
        String effective=AnalysisSourceSelection.stripReportNegation(text);
        return !VideoContentTask.videoDespiteAbsentFeedback(text) && !AudienceReportTask.requested(text) && !AudienceReportTask.isImpureOrNonReport(text)
                && effective.contains("评论") && !effective.contains("弹幕") && !ConversationTopics.general(text)
                && !effective.matches("(?s).*(?:不用管|不要看|不用看|别看|别读|不读|排除|去掉).{0,6}评论.*")
                && effective.matches("(?s).*(分析|统计|查询|查一下|讨论|反馈|几条|多少|总结|读取|看看|看一下|只看|仅看).*")
                && !effective.matches("(?s).*(生成|写|发送|发布|智能评论|报告).*");
    }
}
