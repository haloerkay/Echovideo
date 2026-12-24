# 评论分析

结合正文、父评论语境与作者身份理解观点。区间外父评论只供理解。父评论链无法说明子回复是否存在。保留否定、短句、多重诉求和不同立场。

普通分析读完 READY 结果的全部顶层主题再回答。快答只需挑几条高赞原话时，可直接对顶层或目标主题调用 `read_result(section="originals")`（默认按点赞降序返回并带 `likes` 字段），无需逐层展开全部子主题；不指定主题时可直接读取全量原话里的高赞条目。先看 `section="summary"` 的 `sampled`、`analyzed_records` 与 `sampling_strategy`：大样本快答只归纳按规则抽出的代表组，全部原话仍保留，可用 `search_feedback` 或 `originals` 逐条核对。若要核实某个具体关键词或刷屏/骗子线索是否有人提到，优先调用 `search_feedback` 直接按词检索原话。明确要求报告时，按已确认来源执行报告流程。

当快答摘要的 sampling_strategy 为 RANKED_ORIGINALS 时，系统已保留全部评论，未生成主题。先调用一次 read_result（section 选 originals，offset 从 0 开始，不传 topic_id），即可查看按赞从高到低排名的前排热评、exact likes 与每条各自的直接回复数（direct_reply_count）及同楼回复数（thread_reply_count）；如原话被截断，可直接传 original_id 调用 section="original_text"（快答可省略 topic_id）看完整原文。要核对特定质疑或相似热评数量时，应紧接着改用 search_feedback（重点看 offset=0 附带的 top_direct_matches 与 direct_text_matches，并把仅通过父评关联的 context_only_matches 分开交代），切勿连续翻看 read_result(originals) 超过 2～3 页而耗尽步骤预算。按实际返回的点赞数、直接回复数与原话作答，缺失赞数时说明无法确认排名；核对相似热评时说明看了多少条，按词搜索的命中数只能说明字面匹配，不能当作全量同义观点数。
