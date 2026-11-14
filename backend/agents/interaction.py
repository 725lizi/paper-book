"""交互 Agent（对应 M4）：内容就绪后持续回答问题、响应触控。

大白话：前面三棒把绘本看懂、分好镜、做成视频，这一棒负责“陪孩子对话”——
孩子说话，先 ASR 把语音转成文字，再基于绘本检索答案，最后 TTS 把回答读出来；
点屏幕上的东西，就暂停并展示它的信息。

它和前三个一次性跑完的环节不同，是一个随时待命的服务：run() 只做初始化和
就绪检查，真正的问答通过 ask()/ask_voice()/tap() 随时调用。文字问答用内置的
关键词证据检索（不耗大模型、可复现，需要更聪明的回答时再让 DeepSeek 润色）；
语音用本地方案（ASR 用离线的 vosk、TTS 用 edge-tts，都不耗大模型），
语音链路已通过 backend/voice 接通，见 ask_voice()。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from .base import BaseAgent
from .context import PipelineState
from .hybrid_retrieval import HybridMemory, HybridRetriever
from .retrieval import ConversationMemory, M1Retriever
from .safety import ContentSafetyFilter


class InteractionAgent(BaseAgent):
    name = "interaction"

    def __init__(
        self,
        reasoning_provider: str = "deepseek",
        reasoning_model: str = "deepseek-chat",
        asr_engine: str = "vosk",
        tts_engine: str = "edge-tts",
        use_llm: bool = False,
        safety_enabled: bool = True,
        retriever_kind: str = "hybrid",
    ) -> None:
        super().__init__(
            reasoning_provider=reasoning_provider,
            reasoning_model=reasoning_model,
            asr_engine=asr_engine,
            tts_engine=tts_engine,
            use_llm=use_llm,
            safety_enabled=safety_enabled,
        )
        self.reasoning_provider = reasoning_provider
        self.reasoning_model = reasoning_model
        self.asr_engine = asr_engine
        self.tts_engine = tts_engine
        # 默认关闭：检索基线始终可复现、不耗模型；开启后才让 DeepSeek 润色
        self.use_llm = use_llm
        # 检索器：默认 hybrid（混合语义，已验证36问满分），设 keyword 可回退原关键词
        self.retriever_kind = retriever_kind
        # 内容安全默认开启：所有输出先过安全检查
        self.safety = ContentSafetyFilter(enabled=safety_enabled)
        self._retriever = None
        self._memory = None

    def _init_retriever(self, book_state: dict[str, Any]) -> tuple[Any, Any]:
        """按 retriever_kind 构建检索器与多轮记忆。
        hybrid：混合语义检索（词表扩展+指代+位置先验），书名用于加载分册词表；
        keyword：原纯关键词检索，作为可随时切回的降级底线。"""
        if self.retriever_kind == "keyword":
            return M1Retriever(book_state), ConversationMemory()
        title = (book_state.get("book") or {}).get("title")
        return HybridRetriever(book_state, book_name=title), HybridMemory()

    def run(self, state: PipelineState) -> PipelineState:
        if not state.book_state:
            raise RuntimeError("interaction 需要先有 book_state，请确认 understand 已完成。")
        with state.stage(self.name, provider=self.reasoning_provider):
            # 证据检索：只要 book_state 就绪就能问答，不依赖 M1 是否合并
            self._retriever, self._memory = self._init_retriever(state.book_state)
            state.assets.append({
                "asset_id": "interaction_service",
                "kind": "service",
                "status": "ready",
                "asr": self.asr_engine,
                "tts": self.tts_engine,
                "reasoning": self.reasoning_provider,
                "retriever": ("hybrid_semantic_retriever"
                              if self.retriever_kind == "hybrid" else "m1_keyword_retriever"),
            })
        return state

    def _polish_with_llm(self, query: str, evidence_answer: str) -> str:
        """让 DeepSeek 只基于证据，把答案改成一两句温暖的儿童口吻。"""
        from model_gateway import ChatRequest, Message, get_provider

        provider = get_provider(self.reasoning_provider)
        prompt = (
            "你是给3到8岁孩子讲绘本的温柔伴读。请只根据下面的绘本证据，"
            "用一两句简短、温暖、口语化的中文回答孩子的问题；不要添加证据之外的"
            "内容，也不要说“根据证据”这类生硬的话。\n"
            f"孩子问：{query}\n绘本证据：{evidence_answer}"
        )
        resp = provider.chat(ChatRequest(messages=[Message.user(prompt)]))
        return str(resp.content).strip()

    def ask(self, state: PipelineState, query: str) -> dict[str, Any]:
        """文字问答：先证据检索，再按开关决定是否 DeepSeek 润色，返回答案与证据页。"""
        if self._retriever is None:
            # 允许未跑 run() 时按需初始化，方便直接调用
            if not state.book_state:
                raise RuntimeError("还没有 book_state，无法回答，请先运行 understand。")
            self._retriever, self._memory = self._init_retriever(state.book_state)

        result = self._retriever.answer(query, self._memory)
        # 仅在有证据且开启润色时调用；任何异常都降级到证据答案，保证可运行、可复现
        if self.use_llm and result.get("evidence_pages"):
            try:
                result["raw_answer"] = result["answer"]
                result["answer"] = self._polish_with_llm(query, result["answer"])
                result["polished_by"] = self.reasoning_model
            except Exception:  # noqa: BLE001 - 降级保留证据答案
                result.pop("raw_answer", None)

        # 输出前过内容安全检查；命中则替换为安全话术并留痕
        safety = self.safety.check(result.get("answer", ""))
        if not safety["safe"]:
            result["answer"] = safety["text"]
            result["blocked_categories"] = safety["blocked_categories"]
        return result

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
        result = None
        for page in state.book_state.get("pages", []):
            if page_no is not None and int(page.get("page_no", -1)) != page_no:
                continue
            visual = page.get("visual_content", {})
            scene_name = page.get("scene", {}).get("name", "")

            # 1) 角色（人物/动物）
            for char in page.get("characters", []):
                if char.get("name") == target:
                    result = {
                        "target": target,
                        "page_no": page.get("page_no"),
                        "kind": "character",
                        "info": visual.get("summary", ""),
                        "emotion": visual.get("emotion", ""),
                        "bbox": char.get("bbox"),
                    }
                    break

            # 2) 物品（物体）
            if result is None:
                for obj in visual.get("objects", []):
                    obj_name = obj if isinstance(obj, str) else obj.get("name")
                    if obj_name == target:
                        bbox = obj.get("bbox") if isinstance(obj, dict) else None
                        result = {
                            "target": target,
                            "page_no": page.get("page_no"),
                            "kind": "object",
                            "info": f"{target}出现在{scene_name or '这一页'}。",
                            "bbox": bbox,
                        }
                        break
            if result is not None:
                break

        if result is None:
            result = {
                "target": target,
                "kind": None,
                "info": "没有找到这个对象的信息。",
                "bbox": None,
            }

        # 触控信息同样过安全检查
        safety = self.safety.check(result.get("info", ""))
        if not safety["safe"]:
            result["info"] = safety["text"]
            result["blocked_categories"] = safety["blocked_categories"]
        return result

    def ask_voice(
        self,
        state: PipelineState,
        audio_base64: str,
    ) -> dict[str, Any]:
        """语音问答：录音 -> ASR 转文字 -> 检索回答 -> TTS 播报，全程计时。

        大白话：前端把孩子的录音（base64 的 WAV）发进来，这里交给本地语音
        服务处理：先听成文字，再用和文字问答一样的检索逻辑找答案（含安全
        检查、复用同一份多轮记忆），最后把答案合成成 MP3 返回，并给出
        "话音结束到 TTS 首音"的耗时，用来核对 2 秒门槛。
        """
        if self._retriever is None:
            if not state.book_state:
                raise RuntimeError("还没有 book_state，无法语音问答，请先运行 understand。")
            self._retriever, self._memory = self._init_retriever(state.book_state)

        from backend.voice import VoiceService

        service = VoiceService()
        # 问答回调复用 self.ask：自动带上证据检索、安全过滤和多轮记忆
        return service.handle_voice(audio_base64, lambda query: self.ask(state, query))
