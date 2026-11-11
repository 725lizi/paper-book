# 环境指纹报告

- 采集时间：2026-11-11T20:44:19.860+08:00
- 采集目录：项目内 `电子-崔铭阳/`
- 工具包版本：cmy 0.1.0

## 一、软硬件环境

| 项目 | 值 |
|---|---|
| 操作系统 | Windows 11 (10.0.26200) |
| 架构 | AMD64 |
| CPU | Intel(R) Core(TM) i9-14900HX（32 逻辑核） |
| 内存 | 15.7 GB |
| GPU | NVIDIA GeForce RTX 5070 Laptop GPU, 8151 MiB, 573.24 |
| Python | 3.14.6 |
| Node.js | v24.18.0 |
| Git | git version 2.55.0.windows.3 |
| Docker | 未安装 |
| ffmpeg | 未安装 |
| 磁盘 | 总 100.0 GB / 可用 95.0 GB |

## 二、网络连通性

| 目标 | 状态 |
|---|---|
| 本机服务（127.0.0.1:8765） | 运行中 |
| PyPI（pypi.org:443） | 可访问 |
| 模型服务（api.deepseek.com:443） | 可访问 |

## 三、模型服务环境变量（只检测是否配置，不读取、不输出内容）

| 环境变量 | 是否设置 |
|---|---|
| DEEPSEEK_API_KEY | 未设置 |
| BACKUP_API_KEY | 未设置 |
| OPENAI_API_KEY | 未设置 |
| KIMI_API_KEY | 未设置 |
| ARK_API_KEY | 未设置 |
| DASHSCOPE_API_KEY | 未设置 |

## 四、结论

> 网络连通性是从**当前进程**视角测的：不同代理、VPN、受限运行环境下结果可能不同；正式留档请在普通终端重新执行 `python -m cmy.cli env`。本机服务未启动时显示“未启动”属正常。

- **未配置模型密钥**：开发期使用本地 mock；密钥到位后只配置环境变量，不改代码。

> 说明：本报告由 `python -m cmy.cli env` 自动生成，可重复运行；换演示机后建议再跑一次留档。

