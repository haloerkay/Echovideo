const general = [
  { icon: 'question', title: '你能帮我做什么', description: '先了解助手的能力', text: '你能做什么？' },
  { icon: 'list', title: '整理观影笔记', description: '梳理电影笔记', text: '帮我把下面的观影笔记整理成主题、镜头和我的感受：' },
  { icon: 'info', title: '聊聊长镜头', description: '结合例子理解电影语言', text: '看电影时，怎么判断一个长镜头用得好不好？' },
  { icon: 'route', title: '制定摄影计划', description: '按时间和目标安排步骤', text: '帮我制定每天二十分钟的摄影入门学习计划。' },
]
const publicVideo = [
  { icon: 'clock', title: '讲懂这里', description: '解释当前内容，帮你理清楚', text: '讲讲这个视频当前播放位置的内容，帮我理解。' },
  { icon: 'play', title: '概括视频', description: '概括当前可用的视频材料', text: '概括这个视频的内容，并说明实际覆盖范围。' },
]
const creatorVideo = [
  { icon: 'list', title: '观众反馈报告', description: '整理弹幕与评论，查看主要话题和观众原话', text: '请分析这个视频全部的弹幕和评论，结合实际视频画面生成观众反馈报告，包含主要话题、观众原话和改进建议。' },
  { icon: 'stage', title: '智能评论', description: '生成作者评论草稿，确认后再发送', text: '请为这个视频生成3条智能评论草稿，以作者身份补充说明或引导讨论，先给我预览。' },
  { icon: 'play', title: '智能弹幕', description: '结合画面起草，核对内容与时间点', text: '请为这个视频生成5条智能弹幕草稿，以作者身份自然引导互动，标明播放时间点，先给我预览。' },
]

export function assistantSuggestionGroups({ videoId, creator = false, pending = false }) {
  if (pending) return []
  if (!videoId) return [{ id: 'general', title: '', items: general }]
  const groups = [{ id: 'public', title: '视频理解', items: publicVideo }]
  if (creator) groups.push({ id: 'creator', title: '作者专属', items: creatorVideo })
  return groups
}
