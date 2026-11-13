# 人工智能-冯硕腾：M0 启动周算法交付

仓库中的所有成果只放在本目录，不修改其他队员或系统文件。

本交付对应工作台中的五项 M0 启动周任务：

1. OCR/VLM 开源选型与公开样图 demo；
2. ASR/TTS 中文语音链路；
3. 文生故事与儿童风格提示词；
4. RAG/视频检索小样；
5. 触控万物识别预研。

## 先看什么

- `交付清单.md`：五项任务的状态、指标和证据入口；
- `docs/01_算法选型与架构.md`：OCR/VLM、ASR/TTS、检索和触控选型；
- `docs/02_StoryState接口.md`：与黎姿、吴宇婷、崔铭阳交接的数据结构；
- `docs/03_测试记录.md`：本轮可复现实验和已知限制；
- `artifacts/reports/acceptance_summary.md`：本轮机器生成验收摘要。

## 五项任务对应证据

| M0任务 | 代码或文档 | 运行证据 |
|---|---|---|
| OCR/VLM | `src/ai_book_engine/ocr.py`、`src/ai_book_engine/story_state.py` | `artifacts/structured/ocr_pages.json` |
| ASR/TTS | `src/ai_book_engine/speech.py` | `artifacts/audio/speech_validation.json` |
| 儿童故事提示词 | `prompts/page_understanding.md`、`prompts/story_generation.md` | `artifacts/structured/story_state.json` |
| RAG/视频检索 | `src/ai_book_engine/retrieval.py` | `artifacts/qa/qa_results.json` |
| 触控万物识别 | `src/ai_book_engine/grounding.py` | `artifacts/grounding/click_result.png` |

## 实测结果

- OCR：3/3 页，字符相似度 99.42%；
- 问答链路：4/4 题返回证据页，证据命中率 100%；
- TTS：成功生成 MP3 和 16 kHz 单声道 WAV；
- ASR：Vosk 小模型识别成功，字符相似度 81.58%；
- 触控：小目标实例正确选中，真值 IoU 0.5612；
- 自动化测试：4/4 通过。

这些是原创三页样图上的链路验证，不是六本官方绘本最终成绩。VLM真实模型尚未配置。

## 一键运行

```powershell
cd 人工智能-冯硕腾
powershell -ExecutionPolicy Bypass -File .\setup.ps1
powershell -ExecutionPolicy Bypass -File .\run_demo.ps1
```

运行后生成：

```text
artifacts/
  samples/            原创演示绘本页与点击真值
  structured/         OCR和StoryState结构化结果
  qa/                 问答、证据页和视频片段定位结果
  grounding/          触控候选、选中实例和可视化图
  audio/              TTS音频和ASR验证
  reports/            验收摘要与耗时
```

## 可选生产模型

模型与密钥都通过环境变量配置，不写入代码：

```powershell
$env:DEEPSEEK_API_KEY = 你的密钥
$env:DEEPSEEK_MODEL = deepseek-chat
$env:VLM_API_KEY = 你的密钥
$env:VLM_BASE_URL = 兼容服务地址
$env:VLM_MODEL = 视觉语言模型名称
```

未配置时会标注 `fallback`，不会伪装成真实模型输出。

## 目录说明

- `src/ai_book_engine/`：可运行代码；
- `prompts/`：页面理解、儿童故事和有证据问答提示词；
- `docs/`：选型、接口、测试、合规和答辩材料；
- `artifacts/`：本次运行证据；
- `tests/`：自动化验收；
- `models/download_models.py`：不提交模型权重，按需下载。

详细验收说明见 `docs/04_队长验收说明.md`。

## M1内容理解

M1的PDF/图片入库、OCR校验、VLM画面理解、跨页角色消歧、图文绑定和结构化叙事已经
接入，见 `docs/M1_内容理解实施说明.md`。公开样图验证：

```powershell
$env:PYTHONPATH=src
python -m ai_book_engine.m1_cli sample
```

官方评测接口仍在确认，预留说明见 `docs/M1_评测接口待定.md`。

## 校赛网页演示

项目根目录的阅读页和触控页已接入公开样图算法结果：

- `/api/m1/demo`：M1结构化结果、指标、证据问答和触控结果；
- `/api/m1/assets/page-1`：样图；
- `/api/m1/assets/touch-overlay`：触控识别可视化。

演示数据来自本地预计算文件，不依赖真实绘本或外部模型密钥，适合断网答辩兜底。

## M4实时交互

文字/语音问答、证据与视频片段定位、浏览器TTS、真实点击坐标和共享会话历史已接入，
详见 `docs/M4_实时交互说明.md`。

M5基线评测和启动命令见 `docs/M5_基线评测.md`。

M2故事和吴宇婷分镜交接包见 `docs/M2_故事分镜说明.md`。

11-12 FAQ的中英文、PDF标注、Query计数和2秒口径见 `docs/FAQ新口径对齐.md`。

当前中文10题加英文10题共20条Query，正确17条（85%）；中英文短语音问句服务端约1.4秒和1.2秒。
以上均为原创样书基线，官方绘本PDF到位后需复测。

