# 电子-崔铭阳 · M0–M4 设备侧交付

> 项目：纸书智伴（灵犀一页队）｜模块负责人：崔铭阳（电子）
> 仓库：https://github.com/725lizi/paper-book ｜ 分支：`feature/cui` ｜ 目录：`电子-崔铭阳/`
> 范围：M0–M4 设备侧（单机部署、2 秒延迟埋点与预热后统计、真实语音、网络降级、一键启动）。
> 2026-11-12 官方 FAQ 口径：**不需要云 GPU、现场单机部署（后端与网页同一台设备）、延迟目标 2 秒（话音结束→TTS 首音）、允许 warmup 后按「达标比例」统计**；交付已按此对齐。

## 阶段对照

| 阶段 | 已完成 |
|---|---|
| M0 | 探针页、统一 span 埋点、契约与本地 mock、网络主备/超时/熔断/降级、一键启动、自检 |
| M4 | 单机部署（后端与页面同源）、预热后达标比例、真实 Vosk ASR、真实 DeepSeek 回答、流式 ASR、浏览器本地 TTS、真实语音 81.5% 达标比例 |

## 一、交付概览

| 顺序 | 任务 | 交付物 | 状态 |
|---|---|---|---|
| ① | 音频采集 + 触控验证 | `web/` 探针页、`01_技术验证报告.md` | 页面与链路可运行；本机实测数据待填 |
| ② | 分环节延迟埋点（2 秒靶子） | `cmy/latency/`、`02_延迟埋点规范.md`、`09_埋点接入一页纸.md` | 完成：锚点式 `e2e_voice` + 预热剔除 + 达标比例 + mock/real 分级 |
| ③ | 网络主备、超时重试、降级 | `cmy/net/`、`cmy/mock/server.py`、`04_网络降级演练报告.md` | 完成（9 场景 + 熔断恢复通过） |
| ④ | 单机一键启动 | `deploy/scripts/start.cmd` / `start.ps1`、`03_部署手册.md`、`10_环境与运行说明.md` | 完成（后端与页面同源，本机启停已验证） |
| ⑤ | 真实 ASR/TTS 设备侧联调 | `cmy/voice/`（可选 Vosk + edge-tts）、`/api/voice-query`、`05_设备侧联调清单.md` | 代码与契约就绪；默认关闭，需 Python 3.12/3.13 安装依赖后开启 |
| 协作 | 6 本绘本与 300 条 Query 音频台账 | `assets_ledger.csv` 模板 + 校验器 | 模板与校验器完成；素材下发后实填 |

## 二、快速开始

在 `电子-崔铭阳` 目录下：

```powershell
# 方式 A（推荐）：双击
#   deploy\scripts\start.cmd

# 方式 B：命令行
powershell -ExecutionPolicy Bypass -File .\deploy\scripts\start.ps1

# 全量自检（无浏览器环境 11 项；普通终端加 --browser 为 12 项）
python -m cmy.cli checks

# 停止服务
powershell -ExecutionPolicy Bypass -File .\deploy\scripts\stop.ps1
```

补充测试命令：

```powershell
python tools\api_bench.py                      # 接口性能（p50/p95）
powershell -File .\deploy\scripts\run_autotest.ps1   # 浏览器端自动测试（需能启动 Edge）
python -m cmy.cli latency-report               # 看「话音结束→TTS首音」达标比例（已剔除预热）
```

运行要求：Python 3.10+。**零第三方运行时依赖、可离线运行**（接口全部本地 mock）。

### 可选：真实语音（Vosk + edge-tts）

默认关闭，页面走 mock；要真实识别/合成时：

```powershell
# 本机已放置项目内便携 Python 3.13（.python313），start.ps1 会优先用它
# 换机可用 Python 3.12/3.13 重建 .venv，再运行同一个安装脚本
powershell -ExecutionPolicy Bypass -File .\deploy\scripts\setup_real_voice.ps1
# configs/real_voice.json 已启用；换机安装后确认为 true，再 start.cmd
```

- `real` = ASR/TTS/回答都真实，才计入达标比例；默认浏览器本地 TTS（首音快），可切 `edge-tts` 保留音色；
- `mixed` = 回答降级或走本地兜底，只作参考；
- 缺少依赖/断网时 `/api/voice-query` 返回 503，页面可用「用 mock 重试」继续演示。

**真实回答还需要 LLM Key**：项目根创建 `.env`（已 gitignore）：

```text
DEEPSEEK_API_KEY=sk-...
```

`start.ps1` 启动时自动读取；`primary` 配置了 `auto_enable_with_key`，有 Key 就自动启用。页面会显示「LLM Key 已配置」，接口才会从 `mixed` 变 `real`；没有 Key 时直接走 mock，不会反复 401。

## 三、验证结果

- **2026-11-14 复跑**：`python -m cmy.cli checks --browser` → **12/12 通过**（单元测试 87 项、契约 6 项、延迟报表、9 场景故障演练、熔断恢复、环境指纹、台账校验、语音锚点与预热口径、**单机部署同源自检**、在线契约、JS 语法、Edge 无头渲染并更新 `reports/probe.png`）。
- 单机部署：`start.cmd` 起服务后浏览器打开 `127.0.0.1:8765`，页面显示「单机（后端与页面同源）」「页面/接口同源=是」，不依赖第二台设备。
- 预热后统计：页面第 1、2 次语音链路显示「预热，不计入统计」，第 3 次起计入；报表顶部显示「预热剔除 2 次（配置 warmup.runs=2）」，官方区按「达标次数 / 有效次数 / 达标比例」出表。
- 浏览器端自动测试：**通过，0 个 JS 错误**；M4 复跑语音链路（mock）282.5ms、TTS 首包 35.6ms、音频解码 8.3ms、触控 1.3ms、帧间隔 p95 17.7ms、掉帧率 0%（`reports/autotest_2026-11-14.md`；11-11 旧结果为 275.8ms）。
- 网络故障演练：**9/9 通过**，主备切换 20–1719ms，完全断网 359ms 给出兜底，D9 在 409ms 内拿到可播文本且页面不白屏。
- 延迟报表：`reports/latency_baseline.md` 为 200 次**合成**数据（标记 synthetic），仅验证流程；`mock` 45 次只作参考。
- **真实语音优化前：16 次有效，0 次 ≤2 秒，达标比例 0.0%，p50 5761.1ms / p95 15123.0ms**（`reports/latency_voice_real.md`）。
- **真实语音优化后：27 次有效，22 次 ≤2 秒，达标比例 81.5%，p50 1684.8ms / p95 2512.7ms**（`reports/latency_voice_real_after.md`；快照 `logs/latency_2026-11-15_poststream.jsonl`）。
- 真实语音优化后仍有 5 次超 2 秒，不能声称 100% 达标。
- **本机语音链路（mock）：18 次，p50 319ms / p95 402ms，锚点缺失 0、错误 0**（`reports/latency_voice.md`，2026-11-11 旧格式证据，原始 JSONL 未入库）。

## 四、目录结构

```
电子-崔铭阳/
├─ README.md                     本文件
├─ 00_M0任务解读.md               任务拆解、依赖关系、验收标准
├─ 01_技术验证报告.md             语音链路/音频/触控/帧率：方法与实测状态
├─ 02_延迟埋点规范.md             span 定义、锚点、2 秒口径、预热/达标比例
├─ 03_部署手册.md                 单机部署、一键启动、venv、Docker 备选与排障
├─ 04_网络降级演练报告.md          9 个故障场景结论与证据索引
├─ 05_设备侧联调清单.md            ASR/TTS/触控契约与联调步骤（第 5 部分）
├─ 06_素材台账.md                 6 本绘本 × 50 条音频台账填写与校验
├─ 07_待确认事项.md               尚未公布的官方口径与待补数据
├─ 08_现场网络主备与备用方案.md     现场故障预案与切换流程
├─ 09_埋点接入一页纸.md           加 3 行接入、锚点规则、常见错误
├─ 10_环境与运行说明.md           运行方式、真实服务接入、报错对照
├─ 11_浏览器与触控适配.md          44px / DPR / 反馈 / 自检清单
├─ 12_联调问题清单.md             问题记录模板、定级、关闭标准
├─ GIT_操作手册.md                克隆 / 分支 / 提交 / PR / 冲突处理
├─ PR_说明.md                     Pull Request 说明草稿
├─ 团队协作记录.md                进度记录与分工说明
├─ cmy/                          工具包（latency / net / contracts / mock / envreport）
├─ web/                          设备探针页 + 自动测试页（原生 HTML/CSS/JS）
├─ configs/                      2 秒目标、提供方、故障剧本、设备口径
├─ deploy/                       启停脚本、健康检查、自动测试、Docker
├─ tests/                        87 个单元/冒烟测试
├─ tools/                        自检入口、接口性能测试（api_bench.py）
├─ assets_ledger.csv             素材台账模板（6 本 × 50 条）
├─ logs/                         运行期产物（已 gitignore）
└─ reports/                      自检 / 演练 / 环境 / 自动测试 / 截图（验收证据）
```

## 五、Git 与协作

- 仓库：`https://github.com/725lizi/paper-book`；个人分支：`feature/cui`；提交目录：`电子-崔铭阳/`。
- 本地仓库位于工作区 `paper-book/`，提交作者为 `miang26`；推送与 PR 由仓库所有者账号执行。
- 详细命令、冲突处理与常见报错见 `GIT_操作手册.md`；PR 文案见 `PR_说明.md`。
- `cmy/` 为自包含模块，不依赖队仓其他代码；`.gitignore` 已排除 `logs/`、`reports/*.json`、`__pycache__/`。`.env` 与密钥一律不入库。

## 六、协作材料

| 材料 | 使用方 | 用途 |
|---|---|---|
| `09_埋点接入一页纸.md` | 模型 / 界面 / 编排同学 | 3 行接入埋点、锚点规则、run_id 透传 |
| `10_环境与运行说明.md` | 模型同学 | 运行方式、真实服务接入、报错对照 |
| `11_浏览器与触控适配.md` | 界面/动效同学 | 44px、DPR、按下反馈、降级状态 |
| `12_联调问题清单.md` | 全组 | 问题记录、定级、每日同步、关闭标准 |

## 七、已知边界

- **本机数据**：语音链路（mock）已实测 18 次；麦克风起音、触控等其余指标仍待补测。
- **mock 与 real**：ASR/LLM/TTS 目前都是本地 mock，报表明确标"仅参考"；真实服务接入后才是官方 2 秒达标比例。
- **预热口径**：官方允许预热后统计，当前默认前 2 次不计入；预热次数在 `configs/latency_budget.json` 可调。
- **分环节阈值**：官方只给了端到端 2 秒，分环节阈值未公布，报表显示"分环节阈值未公布"。
- **Docker**：本机未安装 Docker，配置作为可选备份，未实测。
- **浏览器自动化**：受限进程可能起不了 Edge；请在普通 PowerShell 窗口运行。

## 八、来源与合规

- 本模块代码均为本队自研，未复用外部工程代码；无第三方运行时依赖（仅 Python 标准库）。
- 不包含密钥、用户数据与运行日志；探针页仅访问本机 `127.0.0.1`。
- 素材与第三方工具的使用范围、授权与赛后处理，按队内《来源清单与知识产权承诺书》统一披露。
