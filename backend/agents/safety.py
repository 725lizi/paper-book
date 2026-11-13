"""儿童内容安全输出过滤（纯标准库，离线可复现，可审计）。

大白话：系统回答孩子、展示触控信息之前，先过一道“安全检查”。如果答案里
出现了不适合小朋友的内容——暴力、危险动作、成人恐怖等，就不直接念出来，
换成一句安全、温和的话；同时把这次拦截记下来，方便黎姿（内容安全复核
责任人）事后核对。正常内容原样放行，不影响阅读。

为什么用具体词而不是宽泛单字：像“刀”这种字可能出现在正常的“小剪刀”里，
所以词库尽量用“玩火、触电、跟陌生人走”这类明确的危险说法，减少误伤。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 分类词库：类别 -> 命中词（用具体说法，降低误伤）
BLOCKED_TERMS: dict[str, list[str]] = {
    "violence": ["杀人", "打死", "砍人", "流血", "自杀", "凶器", "打架斗殴"],
    "danger": ["玩火", "触电", "乱吃药", "跟陌生人走", "爬窗户", "跳楼", "摸插座"],
    "adult": ["色情", "裸体", "鬼故事", "恐怖画面", "成人内容"],
}

# 每类命中后的安全引导话术（温和、不制造恐慌）
SAFE_REPLIES: dict[str, str] = {
    "violence": "这个说法不太友好哦，我们一起看绘本里温暖的故事吧。",
    "danger": "这个很危险哦，小朋友不能自己尝试，要请大人帮忙。",
    "adult": "这个不适合小朋友，我们聊点绘本里有趣的内容吧。",
}
GENERIC_REPLY = "我们换个绘本里有趣的话题好吗？"


@dataclass
class ContentSafetyFilter:
    enabled: bool = True
    audit_log: list[dict[str, Any]] = field(default_factory=list)

    def scan(self, text: str) -> dict[str, list[str]]:
        """返回命中的类别和词，没命中就是空。"""
        found: dict[str, list[str]] = {}
        lowered = str(text).lower()
        for category, terms in BLOCKED_TERMS.items():
            matched = [t for t in terms if t in lowered]
            if matched:
                found[category] = matched
        return found

    def check(self, text: str) -> dict[str, Any]:
        """检查并返回安全后的文本；关闭时直接放行。"""
        if not self.enabled:
            return {
                "safe": True,
                "text": text,
                "blocked_categories": [],
                "matched_terms": [],
            }

        found = self.scan(text)
        if not found:
            return {
                "safe": True,
                "text": text,
                "blocked_categories": [],
                "matched_terms": [],
            }

        categories = list(found.keys())
        # 优先用第一个命中类别的专属引导话术
        safe_text = SAFE_REPLIES.get(categories[0], GENERIC_REPLY)
        record = {
            "safe": False,
            "text": safe_text,
            "blocked_categories": categories,
            "matched_terms": [t for terms in found.values() for t in terms],
        }
        self.audit_log.append({
            "original_excerpt": str(text)[:80],
            "blocked_categories": record["blocked_categories"],
            "matched_terms": record["matched_terms"],
        })
        return record
