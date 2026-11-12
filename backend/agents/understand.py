"""内容理解 Agent（对应 M1）：绘本 PDF -> 结构化 m1_book_state。

大白话：这一棒把 PDF 先拆成页图，跑 OCR 认字、VLM 看懂画面、
把同一角色在不同页认成同一个，最后产出结构化的理解结果。
具体算法复用冯硕腾的 M1，这里只做编排层的封装，不重复实现。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .base import BaseAgent
from .context import PipelineState


class UnderstandAgent(BaseAgent):
    name = "understand"

    def __init__(
        self,
        dpi: int = 200,
        vlm_provider: Optional[str] = None,
        vlm_model: Optional[str] = None,
        manifest_path: Optional[str] = None,
    ) -> None:
        super().__init__(
            dpi=dpi,
            vlm_provider=vlm_provider,
            vlm_model=vlm_model,
            manifest_path=manifest_path,
        )
        self.dpi = dpi
        self.vlm_provider = vlm_provider
        self.vlm_model = vlm_model
        # 真值/样例模式：给定标注 manifest 就走 build_m1_from_manifest，
        # 不耗视觉模型，用于可复现的回归基线与离线联调
        self.manifest_path = manifest_path

    def run(self, state: PipelineState) -> PipelineState:
        with state.stage(self.name):
            try:
                # 延迟导入：M1 合并前 main 上没有 m1 子包，导入失败要给明确提示
                from ai_book_engine.m1 import pipeline as m1_pipeline
            except ImportError as exc:
                raise RuntimeError(
                    "当前分支还没有 M1 内容理解模块（ai_book_engine.m1）。"
                    "请先合并 feature/feng，再运行编排。"
                ) from exc

            if self.manifest_path:
                output_path = Path(state.work_dir) / "m1_book_state.json"
                book_state = m1_pipeline.build_m1_from_manifest(
                    Path(self.manifest_path),
                    output_path,
                )
            else:
                book_state = m1_pipeline.build_m1_from_source(
                    Path(state.source_path),
                    Path(state.work_dir),
                    dpi=self.dpi,
                    vlm_provider=self.vlm_provider,
                    vlm_model=self.vlm_model,
                )
            state.book_state = book_state
        return state
