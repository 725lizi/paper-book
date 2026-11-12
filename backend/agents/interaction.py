"""交互 Agent（对应 M4）：内容就绪后持续回答问题、响应触控。

大白话：前面三棒把绘本看懂、分好镜、做成视频，这一棒负责“陪孩子对话”——
孩子说话，先 ASR 把语音转成文字，再基于绘本检索答案，最后 TTS 把回答读出来；
点屏幕上的东西，就暂停并展示它的信息。

它和前三个一次性跑完的环节不同，是一个随时待命的服务：run() 只做初始化和
就绪检查，真正的问答通过 ask()/ask_voice()/tap() 随时调用。语音用本地方案
（ASR 用 vosk、TTS 用 edge-tts，都不耗大模型），问答推理默认走 DeepSeek。
M1 未合并时，延迟导入会给出明确提示。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from .base import BaseAgent
from .context import PipelineState


class InteractionAgent(BaseAgent):
    name = "interaction"

    def __init__(
        self,
        reasoning_provider: str = "deepseek",
        asr_engine: str = "vosk",
        tts_engine: str = "edge-tts",
    ) -> None:
        super().__init__(
            reasoning_provider=reasoning_provider,
            asr_engine=asr_engine,
            tts_engine=tts_engine,
        )
        self.reasoning_provider = reasoning_provider
        self.asr_engine = asr_engine
        self.tts_engine = tts_engine
        self._index = None
        self._memory = None

    def run(self, state: PipelineState) -> PipelineState:
        if not state.book_state:
            raise RuntimeError("interaction 需要先有 book_state，请确认 understand 已完成。")
        with state.stage(self.name, provider=self.reasoning_provider):
            try:
                from ai_book_engine.retrieval import ConversationMemory
            except ImportError as exc:
                raise RuntimeError(
                    "当前分支还没有交互检索模块（ai_book_engine.retrieval）。"
                    "请先合并 feature/feng，再运行交互编排。"
                ) from exc
            # 检索索引依赖 M1 合并后的最终数据结构，合并后在此建立
            self._memory = ConversationMemory()
            state.assets.append({
                "asset_id": "interaction_service",
                "kind": "service",
                "status": "ready",
                "asr": self.asr_engine,
                "tts": self.tts_engine,
                "reasoning": self.reasoning_provider,
            })
        return state

    def ask(self, state: PipelineState, query: str) -> dict[str, Any]:
        """文字问答：真实检索待 M1 合并后接通。"""
        try:
            from ai_book_engine.retrieval import answer_question  # noqa: F401
        except ImportError as exc:
            raise RuntimeError("请先合并 feature/feng 以启用问答检索。") from exc
        if self._index is None:
            raise RuntimeError("交互索引尚未初始化，请先在编排中运行 run()。")

    def tap(
        self,
        state: PipelineState,
        target: str,
        page_no: Optional[int] = None,
    ) -> dict[str, Any]:
        """触控：不依赖大模型，基于 book_state 做确定性信息展示。

        支持两类可点对象（对应企业要求的人物/动物/物品）：
        角色在 pages[].characters（通常带 bbox）；物品在 visual_content.objects，
        可能只是字符串、没有坐标，此时 bbox 诚实返回 None。
        """
        for page in state.book_state.get("pages", []):
            if page_no is not None and int(page.get("page_no", -1)) != page_no:
                continue
            visual = page.get("visual_content", {})
            scene_name = page.get("scene", {}).get("name", "")

            # 1) 角色（人物/动物）
            for char in page.get("characters", []):
                if char.get("name") == target:
                    return {
                        "target": target,
                        "page_no": page.get("page_no"),
                        "kind": "character",
                        "info": visual.get("summary", ""),
                        "emotion": visual.get("emotion", ""),
                        "bbox": char.get("bbox"),
                    }

            # 2) 物品（物体）
            for obj in visual.get("objects", []):
                obj_name = obj if isinstance(obj, str) else obj.get("name")
                if obj_name == target:
                    bbox = obj.get("bbox") if isinstance(obj, dict) else None
                    return {
                        "target": target,
                        "page_no": page.get("page_no"),
                        "kind": "object",
                        "info": f"{target}出现在{scene_name or '这一页'}。",
                        "bbox": bbox,
                    }

        return {
            "target": target,
            "kind": None,
            "info": "没有找到这个对象的信息。",
            "bbox": None,
        }

    def ask_voice(
        self,
        state: PipelineState,
        audio_path: str,
        output_path: str,
    ) -> dict[str, Any]:
        """语音问答：ASR 转文字 -> 问答 -> TTS 播报，待 M1/speech 接通。"""
        try:
            from ai_book_engine.speech import recognize_vosk, synthesize  # noqa: F401
        except ImportError as exc:
            raise RuntimeError(
                "请先合并 feature/feng 并安装语音依赖，以启用语音问答。"
            ) from exc
