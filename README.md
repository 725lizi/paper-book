# paper-book 纸书智伴

纸质图书多模态智能升级与智能伴读系统（第二届北京市大学生"人工智能+"创新大赛 · 企业赛题）。

把静态纸质绘本升级为"会动、会讲、能问答"的互动读物：识别绘本内容、生成风格一致的互动视频、支持语音问答与触控万物识别，并通过多 Agent 协同编排。

## 核心模块
- `backend/` 后端：OCR/VLM 内容理解、文生故事、文生视频、ASR/TTS、多 Agent 编排
- `frontend/` 网页/平板 Demo：儿童友好界面、语音与触控交互
- `model_gateway/` 模型接入层：统一 Provider 抽象，支持 DeepSeek、Qwen、豆包、智谱、Kimi 热替换
- `config/` 配置（密钥走 `.env`，不入库）
- `tests/` 测试（`python -m pytest tests -q` 全绿）
- `scripts/` 一键启动、自检探测（`probe_voice_chain.py` / `probe_touch_chain.py`）、延迟报表
- `scripts/legacy/` 已废弃脚本（只留档，不要用于交付）
- `docs/` 说明书、来源清单、合规材料、测试链路与目录约定

> 目录职责与「单一事实源」约定见 `docs\目录与单一事实源.md`：正式代码只在 `paper-book`，
> 另两个历史目录（`E:\AI+competition`、`E:\ds\电子-崔铭阳`）已冻结/关闭，不要再往里放东西。

## 快速开始

### 1. 环境要求
- Python 3.10 以上（项目目标 3.13）；只跑后端不需要 Node。
- 想同时起网页前端，再装 Node.js 22（含 npm）。

### 2. 配置模型 Key
复制 `.env.example` 为 `.env`，把要用的模型 Key 填进去。没有 Key 也能启动，
健康检查和离线问答可跑，需要调模型的功能会自动降级、不会崩。

### 3. 启动方式只有两种，别混用

| 场景 | 命令 | 说明 |
|---|---|---|
| **现场演示 / 交付** | `scripts\start_demo.ps1`（或双击 `start_demo.cmd`） | 一个进程一个端口（8010），后端 + 构建好的前端同源托管，**不需要 Node**；停止用 `stop_demo.cmd` |
| 日常开发（带热更新） | `scripts\dev.bat` / `bash scripts/dev.sh` | 前端 5173 + 后端 8010 两个进程，改代码即时生效 |

现场/答辩只用 **start_demo**；`dev.*` 是开发用的，不要拿它当交付启动方式。
访问 `http://127.0.0.1:8010`（必须 127.0.0.1 / localhost，麦克风需要安全上下文，不能用局域网 IP）。

### 4. 启动后自检（不需要麦克风，几十秒）

```powershell
<python> scripts\probe_voice_chain.py --repeat 3      # 语音：流式收尾 + 文字问答 + 统计接口
<python> scripts\probe_touch_chain.py                 # 触控：命中判定 + 容差 + 标注图
```

两条都打印 PASS 且退出码 0 再开始手测。判定门槛、报告字段见
`docs\测试链路_语音与触控.md`。

### 5. 跑测试（离线，不耗模型、不发网络）

```powershell
<python> -m pytest tests -q          # 全部离线测试
```

`tests\` 下每个文件也都能单独 `python tests\xxx.py` 直接跑（打印逐项检查结果）。

### 主要接口（前缀 /api）
- `POST /pipeline/run`：上传绘本 PDF，后台启动整条 Agent 链路
- `GET  /pipeline/jobs/{job_id}`：查任务状态与各环节埋点
- `POST /pipeline/jobs/{job_id}/ask`：文字问答
- `POST /pipeline/jobs/{job_id}/tap`：触控对象信息
- `POST /m4/asr-chunk`：流式识别分片（边说边识别）；`POST /m4/ask`：文字问答
- `POST /m4/touch`：点击坐标识别；`GET /m4/overlay/{name}.png`：标注图
- `GET  /m4/voice-status`：流式会话与模型状态；`GET /latency/summary`：延迟达标统计

## 分支规范
- `main`：保持随时可运行
- 各人在 `feature/名字-模块` 分支开发，完成后合并回 `main`

## 团队
软件工程 黎姿（队长/编排/内容安全复核）、人工智能 冯硕腾（算法）、珠宝 吴宇婷（AI 视频动画）、电子 崔铭阳（设备/性能）
