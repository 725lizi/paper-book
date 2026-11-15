# Pull Request 说明

## 标题

`崔铭阳：M0–M4 设备侧交付（单机部署 / 真实语音 / 2 秒达标比例 / 网络降级）`

## 分支

`feature/cui` → `main`

> 本次交付范围：**M0–M4 设备侧**。

## 变更内容

1. 新增 `电子-崔铭阳/`：M0–M4 设备侧交付（可运行、可复算）。
2. 设备探针页（`web/`）：单机同源徽标、语音链路「话音结束→TTS 首音」、预热计数、麦克风采集、播放、触控 9 点精度、多点、帧率、点按→画面反馈；可导出并上报埋点。
3. 延迟埋点（`cmy/latency/`）：统一 span、`speech_end` 锚点、JSONL 采集、分环节 p50/p95、**预热（warmup）剔除 + 达标比例**；synthetic/mock/real/mixed 数据分级。
4. 网络韧性（`cmy/net/` + `/api/chat`）：主备路由、超时、指数退避重试、熔断、缓存/静态兜底；9 个故障场景演练通过。
5. 接口契约与本地 mock（`cmy/contracts/`、`cmy/mock/`）：ASR/TTS/触控/问答/健康检查/网络状态，接入真实模型只改配置。
6. 单机部署（`deploy/`）：`start.cmd` 双击启动、`start.ps1`（优先 `.venv`、验健康/首页/`single-machine`）、`stop.ps1`、健康检查、环境指纹、Dockerfile（可选）。
7. 协作材料：`09` 埋点接入、`10` 环境与运行、`11` 浏览器与触控适配、`12` 联调问题清单、`GIT_操作手册`。
8. 素材台账模板（`assets_ledger.csv`）与校验器（6 本 × 50 条报缺）。
9. 真实语音（`cmy/voice/`，可选）：Vosk 离线中文 ASR + 真实 DeepSeek 回答 + TTS；新增 `/api/asr-chunk` 流式识别、`/api/voice-query` 文本问答，TTS 支持浏览器本地语音/edge-tts；缺依赖或 Key 时回退 mock，`real/mixed` 严格区分。
10. 环境：项目内便携 Python 3.13、`.env` 自动加载、`auto_enable_with_key`；`start.ps1` 修复并支持一键启动。

> 官方口径（2026-11-12 FAQ）：网页版、**单机部署**（后端与页面同一台设备）、延迟目标 2 秒；允许 warmup 后按**达标比例**统计。

## 验证方式

```powershell
cd 电子-崔铭阳
python -m cmy.cli checks --browser          # 全量自检（含单机同源 + 无头 Edge，12 项）
python -m unittest discover -s tests -q     # 87 项测试
python -m cmy.cli drills --verbose          # 9 场景 + 熔断恢复
python -m cmy.cli contracts                 # 6/6
```

预期结果：自检全 PASS、测试 OK、演练 9/9、契约 6/6。

浏览器端：

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy\scripts\run_autotest.ps1
```

2026-11-11 实测：0 个 JS 错误；语音链路（mock）275.8ms、TTS 首包 35.4ms、解码 11.9ms、触控 1.4ms、帧间隔 p95 17.8ms、掉帧率 0%。

## 证据

- `reports/self_check.md`（M4：11 项无浏览器 / 12 项含浏览器，含单机部署同源自检）
- `reports/fault_drills.md`、`reports/latency_baseline.md`（含预热剔除与达标比例）、`reports/env_fingerprint.md`
- `reports/probe.png`（无头 Edge 渲染截图，2026-11-15 已更新）
- `reports/latency_voice.md`（本机 mock 18 次：p50 319ms / p95 402ms，2026-11-11 旧格式证据）
- `reports/latency_voice_real.md`（**真实优化前：16 次有效，0/16 达标，p50 5761ms / p95 15123ms**）
- `reports/latency_voice_real_after.md`（**真实优化后：27 次有效，22/27 达标，81.5%，p50 1684.8ms / p95 2512.7ms**）
- `reports/autotest_2026-11-14.md`（M4 复跑：0 个 JS 错误，282.5ms；11-11 旧结果为 275.8ms）

## 已知限制

- 分环节官方阈值未公布：`official` 下各环节为 `null`，报表显示「分环节阈值未公布」。
- 官方未公布达标比例最低线：`official.pass_rate_min=null`，报表只报比例，不自造及格线；队内确定后填一个 0~1 的数字即可。
- 预热次数当前默认 2 次（`warmup.runs`），报表和页面都读配置。
- **真实语音优化前 0/16 达标；优化后 22/27（81.5%）达标**，仍有 5 次超 2 秒；不声称 100% 达标。
- 浏览器 TTS 音色为系统语音，不如 edge-tts 自然；可把 `configs/real_voice.json` 的 `tts.engine` 改回 `edge-tts`，但延迟会增加。
- 真实语音依赖 Python 3.12/3.13（项目内 `.python313`）；Python 3.14 缺 cffi/aiohttp 轮子。
- 6 本绘本与 300 条音频待下发后实填台账。

## 合规

- 代码为本队自研，零第三方运行时依赖；不包含密钥、日志与生成数据；探针页仅访问本机 `127.0.0.1`。
- `.env` 与真实 Key 不入库；对外材料不展示 Key。

## 提交记录

- commit：见 `feature/cui` 最新提交（`git log -1 --oneline`）
- 提交时间：2026-11-15
- 提交人：miang26
