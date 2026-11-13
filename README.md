# paper-book 纸书智伴

纸质图书多模态智能升级与智能伴读系统（第二届北京市大学生"人工智能+"创新大赛 · 企业赛题）。

把静态纸质绘本升级为"会动、会讲、能问答"的互动读物：识别绘本内容、生成风格一致的互动视频、支持语音问答与触控万物识别，并通过多 Agent 协同编排。

## 核心模块
- `backend/` 后端：OCR/VLM 内容理解、文生故事、文生视频、ASR/TTS、多 Agent 编排
- `frontend/` 网页/平板 Demo：儿童友好界面、语音与触控交互
- `model_gateway/` 模型接入层：统一 Provider 抽象，支持 DeepSeek、Qwen、豆包、智谱、Kimi 热替换
- `config/` 配置（密钥走 `.env`，不入库）
- `tests/` 测试
- `scripts/` 一键启动、部署、延迟埋点脚本
- `docs/` 说明书、来源清单、合规材料
- `assets/` 素材（私有素材不入库）

## 快速开始

### 1. 环境要求
- Python 3.10 以上（项目目标 3.13）；只跑后端不需要 Node。
- 想同时起网页前端，再装 Node.js 22（含 npm）。

### 2. 配置模型 Key
复制 `.env.example` 为 `.env`，把要用的模型 Key 填进去。没有 Key 也能启动，
健康检查和离线问答可跑，需要调模型的功能会自动降级、不会崩。

### 3. 一键启动（推荐）
- Windows：双击或运行 `scripts\dev.bat`
- macOS / Linux：`bash scripts/dev.sh`

它会自动检查环境、缺依赖就装、同时起后端和前端，按 `Ctrl+C` 一起停。

启动后访问前端 `http://127.0.0.1:5173`，三个页面：
- **Read 阅读页**：上传 PDF 绘本，实时查看各环节进度、耗时和最终分镜。
- **Touch 触控页**：基于绘本文字问答、触控对象查询，保留多轮记录。
- **Chat 对话页**：直接和模型对话，用于验证模型连通。

### 4. 只起后端
- Windows：`scripts\run_backend.bat`
- macOS / Linux：`bash scripts/run_backend.sh`

默认服务在 `http://127.0.0.1:8010`，健康检查 `http://127.0.0.1:8010/health`。

### 5. 跑测试（离线，不耗模型、不发网络）
```
python tests/test_agents_orchestrator_offline.py
python tests/test_pipeline_gateway_offline.py
```

### 主要接口（前缀 /api）
- `POST /pipeline/run`：上传绘本 PDF，后台启动整条 Agent 链路
- `GET  /pipeline/jobs/{job_id}`：查任务状态与各环节埋点
- `POST /pipeline/jobs/{job_id}/ask`：文字问答
- `POST /pipeline/jobs/{job_id}/tap`：触控对象信息

## 分支规范
- `main`：保持随时可运行
- 各人在 `feature/名字-模块` 分支开发，完成后合并回 `main`

## 团队
软件工程 黎姿（队长/编排/内容安全复核）、人工智能 冯硕腾（算法）、珠宝 吴宇婷（AI 视频动画）、电子 崔铭阳（设备/性能）
