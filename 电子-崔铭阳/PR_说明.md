# Pull Request 说明

## 标题

`崔铭阳：M0 本机演示交付（2 秒埋点 / 网络降级 / 一键启动 / 探针）`

## 分支

`feature/cui` → `main`

## 变更内容

1. 新增 `电子-崔铭阳/`：M0 设备侧完整交付（可运行、可复算）。
2. 设备探针页（`web/`）：语音链路「话音结束→TTS 首音」、麦克风采集、播放、触控 9 点精度、多点、帧率、点按→画面反馈；可导出并上报埋点。
3. 延迟埋点（`cmy/latency/`）：统一 span、`speech_end` 锚点、JSONL 采集、分环节 p50/p95、官方 2 秒判定；synthetic/mock/real 数据分级。
4. 网络韧性（`cmy/net/` + `/api/chat`）：主备路由、超时、指数退避重试、熔断、缓存/静态兜底；9 个故障场景演练通过。
5. 接口契约与本地 mock（`cmy/contracts/`、`cmy/mock/`）：ASR/TTS/触控/问答/健康检查/网络状态，接入真实模型只改配置。
6. 部署（`deploy/`）：`start.cmd` 双击启动、`start.ps1`（优先 `.venv`、验健康与首页）、`stop.ps1`、健康检查、环境指纹、Dockerfile（可选）。
7. 协作材料：`09` 埋点接入、`10` 环境与运行、`11` 浏览器与触控适配、`12` 联调问题清单、`GIT_操作手册`。
8. 素材台账模板（`assets_ledger.csv`）与校验器（6 本 × 50 条报缺）。

> 官方口径：网页版、本机浏览器演示、延迟目标 2 秒。

## 验证方式

```powershell
cd 电子-崔铭阳
python -m cmy.cli checks --browser          # 全量自检（含无头 Edge，11 项）
python -m unittest discover -s tests -q     # 68 项测试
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

- `reports/self_check.md`、`reports/fault_drills.md`、`reports/latency_baseline.md`、`reports/env_fingerprint.md`
- `reports/probe.png`（无头 Edge 渲染截图，2026-11-11 已更新）
- `reports/latency_voice.md`（本机 mock 18 次：p50 319ms / p95 402ms）
- `reports/autotest_2026-11-11.md`（浏览器自动测试，0 个 JS 错误）

## 已知限制

- 分环节官方阈值未公布：`official` 下各环节为 `null`，报表显示「分环节阈值未公布」。
- 2 秒按 p95 判定的假设待队内确认；若改按典型值，只改 `official.stat`。
- ASR/LLM/TTS 当前为本地 mock，报表标「仅参考」；真实服务接入后重测 `real` 行。
- 本机语音链路与触控数据待实测填入 `01_技术验证报告.md`。
- 6 本绘本与 300 条音频待下发后实填台账。

## 合规

- 代码为本队自研，零第三方运行时依赖；不包含密钥、日志与生成数据；探针页仅访问本机 `127.0.0.1`。

## 提交记录

- commit：见 `feature/cui` 最新提交（`git log -1 --oneline`）
- 提交时间：2026-11-11
- 提交人：miang26
