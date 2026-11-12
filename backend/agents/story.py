"""故事分镜 Agent（对应 M2）：m1_book_state -> 视频分镜 shots。

大白话：理解环节已经知道“每一页讲了什么、有谁、在干嘛”，这一棒把它
翻译成拍视频用的“分镜清单”——每个镜头拍哪页、旁白说什么、画面里有谁、
建议几秒、给画图模型的画面描述、哪些东西能点。

分镜是结构化清单，用 DeepSeek 做规划和润色（它擅长结构化 JSON）；
模型没配好或调用失败时，先用不依赖模型的确定性基础分镜兜底，流程不中断。
"""
from __future__ import annotations

import json
from typing import Any

from .base import BaseAgent
from .context import PipelineState

DEFAULT_SECONDS_PER_SHOT = 6.0


class StoryAgent(BaseAgent):
    name = "story"

    def __init__(
        self,
        reasoning_provider: str = "deepseek",
        reasoning_model: str = "deepseek-chat",
        use_llm: bool = True,
        seconds_per_shot: float = DEFAULT_SECONDS_PER_SHOT,
    ) -> None:
        super().__init__(
            reasoning_provider=reasoning_provider,
            reasoning_model=reasoning_model,
            use_llm=use_llm,
            seconds_per_shot=seconds_per_shot,
        )
        self.reasoning_provider = reasoning_provider
        self.reasoning_model = reasoning_model
        self.use_llm = use_llm
        self.seconds_per_shot = seconds_per_shot

    # ---- 不依赖模型：每页直接映射成一个基础分镜，保证流程随时可跑 ----
    def _base_shots(self, book_state: dict[str, Any]) -> list[dict[str, Any]]:
        shots = []
        for index, page in enumerate(book_state.get("pages", []), start=1):
            page_no = int(page.get("page_no", index))
            visual = page.get("visual_content", {})
            text = page.get("text", {})
            narration = text.get("raw") or visual.get("summary", "")
            shots.append({
                "shot_id": f"shot_{index:03d}",
                "page_no": page_no,
                "sequence": page.get("narrative_order", f"P{page_no:03d}"),
                "narration": narration,
                "scene": (page.get("scene") or {}).get("name", ""),
                "characters": [
                    c.get("name") for c in page.get("characters", []) if c.get("name")
                ],
                "objects": visual.get("objects", []),
                "emotion": visual.get("emotion", ""),
                "duration_seconds": self.seconds_per_shot,
                "visual_prompt": self._visual_prompt(page),
                "click_targets": self._click_targets(page),
            })
        return shots

    @staticmethod
    def _visual_prompt(page: dict[str, Any]) -> str:
        visual = page.get("visual_content", {})
        parts = [
            (page.get("scene") or {}).get("name", ""),
            visual.get("action", ""),
            "角色：" + "、".join(c.get("name", "") for c in page.get("characters", [])),
        ]
        return "，".join(p for p in parts if p)

    @staticmethod
    def _click_targets(page: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {"name": c.get("name"), "bbox": c.get("bbox")}
            for c in page.get("characters", [])
            if c.get("name")
        ]

    # ---- DeepSeek 润色：只优化画面描述，保持结构不变；失败则原样返回 ----
    def _enhance_with_llm(self, shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from model_gateway import ChatRequest, Message, get_provider

        provider = get_provider(self.reasoning_provider)
        prompt = (
            "你是儿童绘本视频分镜师。请基于下面的分镜 JSON，把每个镜头的 visual_prompt "
            "优化成更适合文生图模型的画面描述（保持温暖儿童绘本风格、角色和场景一致），"
            "其余字段原样保留，只返回 JSON 数组：\n"
            + json.dumps(shots, ensure_ascii=False)
        )
        resp = provider.chat(ChatRequest(messages=[Message.user(prompt)]))
        enhanced = json.loads(resp.content)
        if isinstance(enhanced, list) and len(enhanced) == len(shots):
            return enhanced
        return shots

    def run(self, state: PipelineState) -> PipelineState:
        if not state.book_state:
            raise RuntimeError("story 环节需要先有 book_state，请确认 understand 已完成。")
        with state.stage(
            self.name, provider=self.reasoning_provider, model=self.reasoning_model
        ):
            shots = self._base_shots(state.book_state)
            if self.use_llm:
                try:
                    shots = self._enhance_with_llm(shots)
                except Exception:
                    # 模型不可用/返回异常时保留基础分镜，保证整条流程不中断
                    shots = self._base_shots(state.book_state)
            state.shots = shots
        return state
