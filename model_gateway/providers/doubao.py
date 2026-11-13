"""豆包（火山方舟 Ark）Provider，走 Ark 的 OpenAI 兼容接口。

特点：中文表达与儿童文案友好、前端接线与报错处理顺手；火山同时提供语音
（TTS/ASR）、视觉理解与文生图/文生视频能力，语音通常另走专用接口，这里仅标记能力。

注意：
- 对话/视觉的 model 字段填"推理接入点 ID（endpoint id）"，在配置里设置。
- 文生视频（Seedance）是异步任务，标准 openai SDK 没有对应命名空间，
  这里用底层 httpx 直连方舟的 contents/generations/tasks 接口。
"""
from __future__ import annotations

import time
from typing import Any, Optional

from ..base import Capabilities
from .openai_compatible import OpenAICompatibleProvider


class DoubaoProvider(OpenAICompatibleProvider):
    _name = "doubao"
    _capabilities = Capabilities(
        vision=True,
        streaming=True,
        tool_calling=True,
        json_mode=True,
        reasoning=False,
        tts=True,
        asr=True,
        image_generation=True,
        video_generation=True,
    )

    DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
    DEFAULT_MODEL = "your-endpoint-id"  # 火山控制台创建推理接入点后替换

    def __init__(
        self,
        image_model: Optional[str] = None,
        video_model: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        # 生成类模型与对话/视觉接入点分开配置（yaml 的 extra 透传）；缺省回退主 model
        self.image_model = image_model
        self.video_model = video_model

    @property
    def _http(self):
        """底层 httpx 客户端：base_url 已设方舟 v3，可发相对路径、自动带认证。"""
        return self.client._client

    # ---- 文生视频（Seedance）：异步任务，底层 httpx 直连方舟 REST ----
    VIDEO_TASK_PATH = "/contents/generations/tasks"

    def create_video_task(
        self,
        prompt: str,
        model: Optional[str] = None,
        ratio: str = "16:9",
        duration: int = 5,
        first_frame_url: Optional[str] = None,
        watermark: bool = False,
        generate_audio: bool = False,
    ) -> str:
        """创建视频生成任务，返回任务 id（不阻塞，结果靠轮询）。"""
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        if first_frame_url:
            # 图生视频：把文生图的关键帧作为首帧，保证画面一致
            content.append({
                "type": "image_url",
                "image_url": {"url": first_frame_url},
                "role": "first_frame",
            })
        body: dict[str, Any] = {
            "model": model or self.video_model or self.model,
            "content": content,
            "duration": duration,
            "watermark": watermark,
        }
        # 首帧图生视频：输出比例自动跟随首帧图片，传 ratio 反而报错；
        # 只有纯文生视频（无参考图）才显式指定 ratio。
        if not first_frame_url:
            body["ratio"] = ratio
        if generate_audio:
            body["generate_audio"] = True
        resp = self._http.post(
            self.VIDEO_TASK_PATH, json=body, headers=self.client.auth_headers
        )
        resp.raise_for_status()
        return resp.json()["id"]

    def get_video_task(self, task_id: str) -> dict[str, Any]:
        """查询任务状态（原始字典）。"""
        resp = self._http.get(
            f"{self.VIDEO_TASK_PATH}/{task_id}", headers=self.client.auth_headers
        )
        resp.raise_for_status()
        return resp.json()

    def wait_for_video(
        self,
        task_id: str,
        poll_interval: float = 10.0,
        timeout: float = 600.0,
    ) -> dict[str, Any]:
        """轮询直到 succeeded/failed/超时；成功时返回含 video_url 的任务字典。"""
        deadline = time.monotonic() + timeout
        while True:
            task = self.get_video_task(task_id)
            status = task.get("status")
            if status == "succeeded":
                return task
            if status == "failed":
                raise RuntimeError(f"视频任务失败：{task.get('error')}")
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"视频任务 {task_id} 在 {timeout}s 内未完成（状态 {status}）"
                )
            time.sleep(poll_interval)

    @staticmethod
    def extract_video_url(task: dict[str, Any]) -> str:
        """从成功任务里取 MP4 链接（content.video_url）。"""
        content = task.get("content") or {}
        if isinstance(content, dict):
            url = content.get("video_url")
            if url:
                return url
        raise KeyError(f"任务结果里没有 content.video_url：{task}")
