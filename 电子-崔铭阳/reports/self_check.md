# M0 交付自检报告（电子-崔铭阳）

- 生成时间：2026-11-11T20:44:33.900+08:00
- 工具包版本：cmy 0.1.0
- Python：3.14.6   平台：win32
- 结果：**11/11 通过**

| 检查项 | 结果 | 耗时(ms) | 关键输出 |
|---|---|---|---|
| 单元测试（unittest） | PASS | 994 | sv [ledger] 已登记行数：2；类型分布：{'绘本': 1, 'Query音频': 1} [ledger] 绘本：1/6 本  音频：1/300 条   - 绘本 B01: 1 条（缺 49） [ledger] 严格模式：未通过 [ledger] 文件：logs/tmp/ledger-204407-2b1310/ok.csv [ledger] 已登记行数：306；类型分布：{'绘本': 6, 'Query音频': 300} [l |
| 契约样例校验 | PASS | 127 | [PASS] asr.request      合法 [PASS] asr.response     合法 [PASS] tts.request      合法 [PASS] touch.request    合法 [PASS] touch.response   合法 [PASS] health.response  合法  契约校验：6/6 通过 |
| 生成合成埋点（200 次 run） | PASS | 399 | [simulate] 已写入 2002 条合成 span（200 次 run）→ logs/latency.jsonl [simulate] 合成全过程合计：p50=3140.15ms  p95=4553.03ms  max=6863.58ms [simulate] 合成话音结束→首音：p50=2912.05ms  p95=4367.42ms（仅流程演练，非实测） |
| 延迟报表 + 门槛对照 | PASS | 99 | ） ｜ - ｜ 200 ｜ 0 ｜ 0 ｜ 0.0% ｜ 3182.27 ｜ 3140.15 ｜ 4091.6 ｜ 4553.03 ｜ 6280.78 ｜ 6863.58 ｜ — ｜ 内部参考，不参与官方判定 ｜  > 门槛说明：官方口径（2026-11-11 队内转达）：网页版、在自己电脑浏览器演示；延迟目标 2 秒，计时口径为「话音结束（松开说话按钮/检测到静音结束）→ TTS 首音（浏览器真正出声）」。本表按 p95 判定；若队内 |
| 网络故障演练（9 场景 + 熔断恢复） | PASS | 11118 | [drills] 故障场景 9/9 通过；熔断恢复 PASS [drills] 报告：reports/fault_drills.md |
| 环境指纹 | PASS | 11698 | [env] 已写入 reports/env_fingerprint.md 与 reports/env_fingerprint.json [env] GPU=NVIDIA GeForce RTX 5070 Laptop GPU, 8151 MiB, 573.24 ｜ Python=3.14.6 ｜ Docker=未安装 |
| 素材台账校验 | PASS | 83 | [ledger] 文件：assets_ledger.csv [ledger] 已登记行数：0；类型分布：空 [ledger] 绘本：0/6 本  音频：0/300 条 [ledger] 当前为模板/待填状态（素材到位后实填，再用 --strict 验收） |
| 语音链路锚点与 2 秒口径 | PASS | 1 | 锚点样本 1 条（期望 1）；缺锚点 1（期望 1）；时间倒挂 1（期望 1）；官方目标 2000ms |
| 在线契约校验（mock 服务） | PASS | 184 | h.response          合法 / [PASS] health.response         合法 / [PASS] GET /health             HTTP 200 / [PASS] POST /api/asr           HTTP 200 / [PASS] POST /api/tts           HTTP 200, 60524 bytes, RIFF=True / [PASS] PO |
| 探针页静态与 JS 语法校验 | PASS | 56 | index.html 结构完整；probe.js 语法通过（node --check） |
| Edge 无头渲染探针页 | PASS | 1403 | dump-dom 退出码 0，data-probe-ready=是；截图 已生成并更新（104391 bytes） |

## 产物索引

| 文件 | 说明 |
|---|---|
| `reports/latency_baseline.md` | 分环节延迟统计、官方「话音结束→TTS首音」2 秒判定（当前为合成数据，仅验证流程） |
| `reports/fault_drills.md` | 9 个网络故障场景 + 熔断恢复演练报告 |
| `reports/env_fingerprint.md` | 本机环境指纹（换演示机后再跑一次留档） |
| `logs/latency.jsonl` | 埋点原始数据（JSONL，一行一条 span） |
| `logs/server_access.jsonl` | mock 服务访问日志 |
| `reports/probe.png` | 无头 Edge 渲染的探针页截图（加 --browser 时生成） |

> 说明：合成数据（`synthetic: true`）只用于验证埋点与报表流程；对外材料中的延迟数字必须来自真机实测。

