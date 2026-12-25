# 第三阶段 · Vue 演示站点的日期追问和换片

2026-12-25（上海）使用同一 Vue 构建和四个独立浏览器上下文，对 [2a27ece](https://github.com/haloerkay/Echovideo/commit/2a27ece) 与本次 [query.py](../echoagent-python/src/echoagent/query.py) 调整分别启动内存演示服务。九轮检查由 [6/9](phase3-browser-before.json) 提高至 [9/9](phase3-browser-after.json)。使用最终版检查脚本再次从基线归档和修改后的工作区各跑一遍，输出与对应记录逐字节一致。

| 场景 | 改动前 | 改动后 |
| --- | --- | --- |
| A1 连续查视频 1001 的昨天、前天、“再往前一天” | 12 月 24 日、23 日正确，第三轮要求重述视频及日期 | 三次按顺序显示 24 日、23 日、22 日，证据均属于 1001 |
| A2 两日对比，换成 1002，再换成 2001 | 首次成功。换到 1002 后要求补充条件，2001 因此被当作上一轮的补答并再次澄清 | 1002 的两份回执都保留 23 日和 24 日。切到 2001 返回 `FAILED / FORBIDDEN`，无答案或指标证据 |
| A3 页面视频 1001，请求 1002 | 澄清 | 澄清，页面上下文随请求正确发送 |
| A3 “分别查”只给昨天，补答“昨天和前天” | 先澄清再成功 | 先澄清再成功，补答绑定上一运行和原会话，返回两个日值 |

A2 最后一轮的目标是观察到明确的权限拒绝。改前因上轮失败未到达这一分支，计为未通过，没有观察到私有数据泄漏。三轮未通过包含这一连带结果。

## 复验

从仓库根目录运行。准备可供 Node 的 `require('playwright')` 加载的 Playwright 和 Chromium，可选用 `NODE_PATH` 指向独立测试环境的 `node_modules`，`PW_CHROMIUM` 指向本机测试用 Chromium 可执行文件。没有改动前端锁文件。本次使用 Node 24.13.0、Playwright 1.67.0-alpha-2026-12-17、Chromium 153.0.8010.12。复用了第七轮的普通 Vue 生产构建，`be19ba1..2a27ece` 间前端源码未变。

按[本地助手](START.md)启动演示服务，另开终端运行第二行。已具备常规 Vue 构建和服务依赖时，也可以在 Python 服务目录下用 `python -m echoagent.webdemo <构建目录> --port 18210` 启动，将检查端口改为 18210。

```sh
python scripts/run_site.py assistant
node echoagent-python/scripts/browsercheck/metrics.cjs 8210 browser-check.json
```

[检查脚本](../echoagent-python/scripts/browsercheck/metrics.cjs)仅新建输出文件，退出码 0 表示全过，1 表示有未通过轮次，2 表示运行未完成。脚本点击实际发送按钮，核对浏览器提交的正文、上下文、会话和补答关系。读取 Vue 收到的 SSE 响应副本，核对序号连续及唯一末尾 `DONE`。从运行快照取得证据编号，经同一浏览器身份回读证据，核对目标、上海日期、数值、来源和页面文字。每个会话刷新一次并检查末轮可见。报告的 `display` 记录对照文字，权限失败时只记录已核对的提示片段。

这里的 `webdemo` 使用固定身份、规则路径和合成数据。账号持有 1001、1002，能看 2001 的公开视频但无权查询其创作者指标。日值固定为 128，不能单凭数值判断是否重复使用旧数据。另见[隔离业务浏览器记录](phase3-browser-site.json)，该组使用独立登录和有差异的 SQL 日值，单独计分。
