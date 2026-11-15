# M4 交付自检报告（电子-崔铭阳）

- 生成时间：2026-11-14T21:58:50.810+08:00
- 工具包版本：cmy 0.1.0
- Python：3.14.6   平台：win32
- 口径：单机部署（后端与页面同源）；2 秒按预热后「达标比例」统计
- 结果：**12/12 通过**

| 检查项 | 结果 | 耗时(ms) | 关键输出 |
|---|---|---|---|
| 单元测试（unittest） | PASS | 1228 | sv [ledger] 已登记行数：2；类型分布：{'绘本': 1, 'Query音频': 1} [ledger] 绘本：1/6 本  音频：1/300 条   - 绘本 B01: 1 条（缺 49） [ledger] 严格模式：未通过 [ledger] 文件：logs/tmp/ledger-215833-bccd0d/ok.csv [ledger] 已登记行数：306；类型分布：{'绘本': 6, 'Query音频': 300} [l |
| 契约样例校验 | PASS | 166 | [PASS] asr.request      合法 [PASS] asr.response     合法 [PASS] tts.request      合法 [PASS] touch.request    合法 [PASS] touch.response   合法 [PASS] health.response  合法  契约校验：6/6 通过 |
| 生成合成埋点（200 次 run，前 2 次预热） | PASS | 729 | [simulate] 已写入 2002 条合成 span（200 次 run，其中预热 2 次）→ logs/latency.jsonl [simulate] 合成全过程合计：p50=3143.21ms  p95=4904.69ms  max=6863.58ms [simulate] 合成话音结束→首音：有效 198 次，达标比例 4.0%，p50=2951.85ms  p95=4642.4ms（仅流程演练，非实测） |
| 延迟报表 + 门槛对照 | PASS | 142 | 真正出声）」。统计按「达标比例」：预热（warmup）后的有效 run 里，e2e_voice ≤ e2e_voice 目标的比例；official.stat 只作为参考分位，不再作为达标依据。official.pass_rate_min 官方尚未公布，保持 null，报表只报达标比例与样本数，不编造及格线；若队内确定最低比例，填一个 0~1 的数字即可。分环节官方阈值仍未公布，official 下各环节保持 null，报表显示“分环节 |
| 网络故障演练（9 场景 + 熔断恢复） | PASS | 10731 | [drills] 故障场景 9/9 通过；熔断恢复 PASS [drills] 报告：reports/fault_drills.md |
| 环境指纹 | PASS | 1680 | [env] 已写入 reports/env_fingerprint.md 与 reports/env_fingerprint.json [env] GPU=NVIDIA GeForce RTX 5070 Laptop GPU, 8151 MiB, 573.24 ｜ Python=3.14.6 ｜ Docker=未安装 |
| 素材台账校验 | PASS | 110 | [ledger] 文件：assets_ledger.csv [ledger] 已登记行数：0；类型分布：空 [ledger] 绘本：0/6 本  音频：0/300 条 [ledger] 当前为模板/待填状态（素材到位后实填，再用 --strict 验收） |
| 语音链路锚点与 2 秒口径 | PASS | 2 | 锚点样本 1 条（期望 1）；缺锚点 1（期望 1）；时间倒挂 1（期望 1）；预热剔除 1 次（期望 1）；达标比例 100.0%（期望 100.0）；官方目标 2000ms |
| 单机部署同源自检 | PASS | 526 | 监听 127.0.0.1（回环）；首页资源均为相对路径；/api/config mode=single-machine，预热 2 次 |
| 在线契约校验（mock 服务） | PASS | 260 | h.response          合法 / [PASS] health.response         合法 / [PASS] GET /health             HTTP 200 / [PASS] POST /api/asr           HTTP 200 / [PASS] POST /api/tts           HTTP 200, 60524 bytes, RIFF=True / [PASS] PO |
| 探针页静态与 JS 语法校验 | PASS | 67 | index.html 结构完整；probe.js 语法通过（node --check） |
| Edge 无头渲染探针页 | PASS | 1613 | dump-dom 退出码 0，data-probe-ready=是；截图 已生成并更新（113975 bytes） |

## 产物索引

| 文件 | 说明 |
|---|---|
| `reports/latency_baseline.md` | 分环节延迟统计、官方「话音结束→TTS首音」达标比例（已剔除预热；当前为合成数据，仅验证流程） |
| `reports/fault_drills.md` | 9 个网络故障场景 + 熔断恢复演练报告 |
| `reports/env_fingerprint.md` | 本机环境指纹（换演示机后再跑一次留档） |
| `logs/latency.jsonl` | 埋点原始数据（JSONL，一行一条 span；`attrs.warmup/demo` 标记的 run 不参与统计） |
| `logs/server_access.jsonl` | mock 服务访问日志 |
| `reports/probe.png` | 无头 Edge 渲染的探针页截图（加 --browser 时生成） |

> 说明：合成数据（`synthetic: true`）只用于验证埋点与报表流程；对外材料中的延迟数字必须来自真机实测。
> 单机部署自检会启动一个临时回环服务，只访问本机，不依赖第二台设备或外网。

