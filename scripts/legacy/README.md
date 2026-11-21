# scripts/legacy —— 已废弃脚本（只留档，不要再用于交付）

这里的脚本**不参与交付链路，也不在自动化自检里**。保留它们只是为了查历史、
对旧数据或复现早期实验；任何"现场启动 / 延迟达标 / 语音与触控验证"都不要用它们。

| 脚本 | 原来干什么 | 为什么废弃 | 现在用什么 |
|---|---|---|---|
| `measure_latency.py` | 只测"检索接口"耗时的旧脚本 | 口径不是官方的「话音结束 → TTS 首音」，得到的数字**不能当 2 秒达标依据**，混用会误导答辩 | `scripts/probe_voice_chain.py`（流式收尾 + 问答）、`scripts/latency_report.py`（达标比例报表） |

历史数据（如 11-15 的 `logs/latency_*_poststream.jsonl`）仍然可以用
`scripts/latency_report.py --paths <文件>` 复算，不需要这个脚本。

判断标准很简单：**官方口径只有一处实现**——前端 `frontend/src/utils/latency.js` 埋点、
后端 `backend/latency/` 统计。凡是绕开它们自己算的耗时，只能当参考，不能进说明书。