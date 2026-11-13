"""视频生成 Agent（对应 M3）：分镜 shots -> 图像/视频片段 assets。

大白话：分镜清单已经写好每个镜头要什么画面，这一棒负责把画面“做出来”——
先用文生图出每个镜头的关键画面（一张图），再以这张图为首帧用图生视频让画面
动起来，得到一段 MP4。真实生成用专用模型（豆包 Seedream 文生图、Seedance
文生视频，它们不是对话模型），统一经 model_gateway 调用。

两种模式：
- use_real=False（默认）：不调模型，按分镜生成占位资产，保证整条编排可跑、可测。
- use_real=True：真实生成；任一镜头失败会回退占位资产并标注原因，不中断整条编排。
"""
from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Any, Optional

from .base import BaseAgent
from .context import PipelineState

# 统一的儿童绘本风格前缀，保证所有镜头画风一致、贴合低龄儿童
STYLE_PREFIX = "温暖治愈的儿童绘本插画风格，柔和色彩，手绘质感，适合低龄儿童"


class VideoAgent(BaseAgent):
    name = "video"

    def __init__(
        self,
        image_provider: str = "doubao",
        video_provider: str = "seedance",
        use_real: bool = False,
        default_ratio: str = "16:9",
        poll_interval: float = 10.0,
        wait_timeout: float = 600.0,
    ) -> None:
        super().__init__(
            image_provider=image_provider,
            video_provider=video_provider,
            use_real=use_real,
            default_ratio=default_ratio,
        )
        self.image_provider = image_provider
        self.video_provider = video_provider
        self.use_real = use_real
        self.default_ratio = default_ratio
        self.poll_interval = poll_interval
        self.wait_timeout = wait_timeout

    def _stub_clip(
        self, shot: dict[str, Any], index: int, reason: Optional[str] = None
    ) -> dict[str, Any]:
        shot_id = shot.get("shot_id", f"shot_{index:03d}")
        record: dict[str, Any] = {
            "asset_id": f"asset_{index:03d}",
            "shot_id": shot_id,
            "page_no": shot.get("page_no"),
            "kind": "video_clip",
            "status": "stub",
            "path": str(Path("video") / f"{shot_id}.mp4"),
            "provider": self.video_provider,
            "image_provider": self.image_provider,
            "duration_seconds": shot.get("duration_seconds"),
        }
        if reason:
            record["fallback_reason"] = reason
        return record

    @staticmethod
    def _prompt(shot: dict[str, Any]) -> str:
        visual = shot.get("visual_prompt") or shot.get("narration") or ""
        return f"{STYLE_PREFIX}。画面：{visual}"

    @staticmethod
    def _duration(shot: dict[str, Any]) -> int:
        raw = shot.get("duration_seconds")
        try:
            seconds = int(round(float(raw)))
        except (TypeError, ValueError):
            seconds = 5
        # Seedance 常用 5/10 秒，就近取
        return 10 if seconds > 7 else 5

    @staticmethod
    def _download(url: str, dest: Path, timeout: float = 60.0) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            dest.write_bytes(resp.read())

    def _generate_clip(self, shot: dict[str, Any], index: int, work_dir: Path) -> dict[str, Any]:
        """真实文生图（关键帧）+ 图生视频（异步任务），并把产物下载到 work_dir。"""
        from model_gateway import ImageGenerationRequest, get_provider

        shot_id = shot.get("shot_id", f"shot_{index:03d}")
        prompt = self._prompt(shot)
        duration = self._duration(shot)
        provider = get_provider(self.image_provider)

        # 1) 文生图：出关键帧（返回 URL，链接 24 小时有效）
        image = provider.generate_image(ImageGenerationRequest(
            prompt=prompt,
            response_format="url",
            output_format="png",
            size=self.default_ratio,
        ))
        if not image.url:
            raise RuntimeError("文生图未返回图片 URL")
        image_url = image.url

        # 2) 下载关键帧留档
        image_path = Path("video") / "images" / f"{shot_id}.png"
        self._download(image_url, work_dir / image_path)

        # 3) 图生视频：以关键帧为首帧创建异步任务，轮询到完成
        task_id = provider.create_video_task(
            prompt=prompt,
            ratio=self.default_ratio,
            duration=duration,
            first_frame_url=image_url,
        )
        task = provider.wait_for_video(
            task_id,
            poll_interval=self.poll_interval,
            timeout=self.wait_timeout,
        )
        video_url = provider.extract_video_url(task)

        # 4) 下载 MP4 到本地
        rel_path = Path("video") / f"{shot_id}.mp4"
        self._download(video_url, work_dir / rel_path)

        return {
            "asset_id": f"asset_{index:03d}",
            "shot_id": shot_id,
            "page_no": shot.get("page_no"),
            "kind": "video_clip",
            "status": "real",
            "path": str(rel_path),
            "image_path": str(image_path),
            "video_task_id": task_id,
            "provider": self.video_provider,
            "image_provider": self.image_provider,
            "duration_seconds": duration,
        }

    def run(self, state: PipelineState) -> PipelineState:
        if not state.shots:
            raise RuntimeError("video 环节需要先有 shots，请确认 story 已完成。")
        with state.stage(self.name, provider=self.video_provider):
            work_dir = Path(state.work_dir)
            assets = []
            for index, shot in enumerate(state.shots, start=1):
                if self.use_real:
                    try:
                        asset = self._generate_clip(shot, index, work_dir)
                    except Exception as exc:
                        # 真实生成失败：回退占位资产并标注原因，保证整条编排不中断
                        asset = self._stub_clip(
                            shot, index, reason=f"真实生成失败，已降级：{exc}"
                        )
                else:
                    asset = self._stub_clip(shot, index)
                assets.append(asset)
            state.assets = assets
        return state
