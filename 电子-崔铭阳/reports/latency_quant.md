# 延迟量化表（草稿）

> 目标：2000ms；口径：**话音结束（speech_end）→ TTS 首音（first_audio）**；只统计 `backend=real` 的有效 run，预热按 `warmup.runs=2` 剔除。
> 官方未公布最低达标比例，`official.pass_rate_min=null`，本表只报比例，不自造及格线。
> 数据快照：优化前 `logs/latency_2026-11-15_prestreaming.jsonl`（报表 `reports/latency_voice_real.md`）；优化后 `logs/latency_2026-11-15_poststream.jsonl`（报表 `reports/latency_voice_real_after.md`）。

## 一、真实语音基线

| 日期 | 方案 | 设备/网络 | 数据源 | 有效次数 | 达标次数 | 达标比例 | p50(ms) | p95(ms) | 最大(ms) | 结论 |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| 2026-11-15 | 优化前：整段 Vosk ASR + deepseek-chat + edge-tts 整段 MP3 | 本机 / 本机回环 | real | 16 | 0 | **0.0%** | 5761.1 | 15123.0 | 15123.0 | 未达标；瓶颈：ASR 整段识别、TTS 等整段合成 |
| 2026-11-15 | 优化后：流式 ASR + 浏览器本地 TTS + deepseek 短回答 | 本机 / 本机回环 | real | 27 | 22 | **81.5%** | 1684.8 | 2512.7 | 4487.7 | 达标比例 81.5%；已剔除预热 2 次，仍有 5 次超 2 秒 |

## 二、结论与下一步

1. 优化前 16 次 real 全部超过 2 秒，主要耗时：ASR 约 1.8s、LLM 约 1.2s、TTS 整段约 3.2s（含网络抖动）。
2. 优化后 27 次 real：22 次 ≤2 秒，**达标比例 81.5%**，p50 1684.8ms、p95 2512.7ms；仍受 DeepSeek 波动、浏览器 TTS 启动和现场网络影响。
3. 已改：页面边说话边流式送 PCM（`/api/asr-chunk`）、TTS 默认浏览器本地语音、`/api/voice-query` 支持直接传识别文本、`max_tokens=80` + 40 字短回答。
4. 若答辩要求更高比例（如 ≥90%），下一步做“LLM 流式生成 + 首句先播”，把 LLM 等待压到首句。
5. 引用数字必须注明“优化前/优化后”、设备、网络与数据来源（real/mock/synthetic）。
