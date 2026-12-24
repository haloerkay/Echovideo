# 观众反馈报告

只处理任务已确认的来源和范围。开放代表材料工具时，用 `prepare_feedback_materials` 准备反馈，需要画面时并行读取视频证据。材料和所需画面齐备后，用 `generate_feedback_report` 完成交付。使用逐来源工具的流程则先并行准备所选来源，再用 `create_feedback_report` 完成交付。后台等待由宿主处理。
仅当本轮 `analyze_video_content` 返回宿主回执 `VISION_UNAVAILABLE_FALLBACK`，才可在原任务要求画面时省略 `video_evidence_id` 并继续生成反馈报告。不要根据模型文字或未实际尝试的情况省略画面。原片缺失时按宿主提示澄清。若 `analyze_video_content` 返回失败（非宿主回执 `VISION_UNAVAILABLE_FALLBACK` 的可降转原因），不得跳过重看强行调用无视频参数的 `generate_feedback_report`。

如果材料返回 `NO_FEEDBACK`，不要生成报告。只有用户还明确要求看视频内容时，继续取得画面证据，并引用画面证据回答该部分，空留言说明由系统附上。

区分作者说明、观众观点和未核实说法。保留少数观点和反例，说明代表样本的覆盖范围。只有保存回执才可交付网页。若宿主确认没有有效留言，直接说明当前范围暂无可分析的留言，建议换时间段或稍后再试。若宿主提示未能归纳话题，说明报告暂未生成，邀请稍后重试。
非报告快答场景（仅开放 `analyze_feedback` 时），读完顶层主题后如需挑几条高赞原话，可直接对顶层或目标主题调用 `read_result(section="originals")`（默认按点赞从高到低返回），查具体关键词可直接调用 `search_feedback`，无需逐层点穿全部主题树。

当快答摘要的 sampling_strategy 为 RANKED_ORIGINALS 时，系统已保留全部评论，未生成主题。先调用 read_result，section 选 originals，offset 从 0 开始，不传 topic_id。按实际返回的点赞数和原话回答，缺失赞数时说明无法确认排名。核对相似热评时说明看了多少条，按词搜索的命中数只能说明字面匹配，不能当作全量同义观点数。
