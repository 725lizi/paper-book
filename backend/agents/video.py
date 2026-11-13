"""视频生成 Agent（对应 M3）：分镜 shots -> 图像/视频片段 assets。

大白话：分镜清单已经写好每个镜头要什么画面，这一棒负责把画面“做出来”——
先用文生图出每个镜头的关键画面，再用图生视频/文生视频让画面动起来，得到片段。
真实生成要用专用模型（豆包文生图、Seedance 文生视频，它们不是对话模型）。

目前 model_gateway 还没接入生成接口，先提供“桩模式”：不调模型，按分镜生成
占位资产记录，保证整条编排可跑、可测；真实接口位置预留，接入后打开 use_real 即可。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .base import BaseAgent
from .context import PipelineState


class VideoAgent(BaseAgent):
    name = "video"

    def __init__(
        self,
        image_provider: str = "doubao",
        video_provider: str = "seedance",
        use_real: bool = False,
    ) -> None:
        super().__init__(
            image_provider=image_provider,
            video_provider=video_provider,
            use_real=use_real,
        )
        self.image_provider = image_provider
        self.video_provider = video_provider
        self.use_real = use_real

    def _stub_clip(self, shot: dict[str, Any], index: int) -> dict[str, Any]:
        shot_id = shot.get("shot_id", f"shot_{index:03d}")
        return {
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

    def _generate_clip(self, shot: dict[str, Any], index: int, work_dir: Path) -> dict[str, Any]:
        """真实文生图 + 图生视频；待 model_gateway 接入生成接口后实现。"""
        raise NotImplementedError(
            "文生图/文生视频接口尚未接入 model_gateway。请先接入豆包文生图与 Seedance，"
            "或在桩模式（use_real=False）下跑通编排。"
        )

    def run(self, state: PipelineState) -> PipelineState:
        if not state.shots:
            raise RuntimeError("video 环节需要先有 shots，请确认 story 已完成。")
        with state.stage(self.name, provider=self.video_provider):
            work_dir = Path(state.work_dir)
            assets = []
            for index, shot in enumerate(state.shots, start=1):
                if self.use_real:
                    asset = self._generate_clip(shot, index, work_dir)
                else:
                    asset = self._stub_clip(shot, index)
                assets.append(asset)
            state.assets = assets
        return state
