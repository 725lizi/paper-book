"""适配 m1_book_state 的轻量问答检索（纯标准库，离线可复现）。

大白话：孩子问“小松鼠怎么了”，要能在绘本里找到讲小松鼠的那一页，
把那一页的内容当证据来回答，而不是凭空瞎编。这里把每页的正文、画面摘要、
场景、物品、角色名切成词，问题来了就给每一页打分，找出最相关的证据页，
再据证据组织答案并给出置信度。中文、英文绘本都能跑。

设计要点：
- 停用词（的/在/页/什么…）不参与打分，避免虚词在每页都命中造成误报；
- 必须有“实质词”命中且分数过门槛才算证据，否则老实说没找到，不硬答；
- 答案聚焦最相关的一页，只有分数很接近时才补充相邻页，避免把整本书都念出来。
它不依赖大模型、可复现；需要更自然的表达时，可在证据之上再让 DeepSeek 润色。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

# 英文/数字按整词，中文按单字
_ATOM_RE = re.compile(r"[a-z0-9]+|[一-鿿]")
_HAN_RE = re.compile(r"[一-鿿]")

# 停用词：高频虚词、疑问词、量词等，只有语法作用、没有检索区分度
STOP_WORDS = {
    "的", "了", "在", "是", "我", "你", "他", "她", "它", "们", "个", "一", "有",
    "和", "吗", "呢", "啊", "呀", "把", "被", "就", "都", "也", "还", "上", "下",
    "里", "页", "第", "几", "什么", "怎么", "怎样", "为什么", "谁", "哪", "哪里",
    "哪个", "做", "回事", "一个", "这个", "那个", "着", "不", "很", "让", "给",
    "什", "么", "怎", "哪", "啥", "为", "会", "这", "意", "思",
    "他们", "她们", "它们", "我们",
    "the", "a", "an", "is", "are", "was", "were", "in", "on", "at", "to", "of",
    "what", "why", "who", "how", "do", "does", "did", "page",
    "it", "can", "he", "this", "there", "they", "now", "s",
}

# 水印/版权噪声：斜向水印被 OCR 识别后产生的词，儿童绘本正文不会出现，检索时剔除
NOISE_TERMS = {
    "仅供", "使用", "创新", "参赛", "外传", "大赛", "智伴", "纸书", "请勿", "赛题",
    "第二届", "北京市", "大学生", "人工智能",
}


def tokenize(text: str) -> list[str]:
    atoms = _ATOM_RE.findall(str(text).lower())
    han = [t for t in atoms if _HAN_RE.fullmatch(t)]
    # 中文相邻字组成 bigram，让“松鼠”“雨伞”这类词更有区分度
    atoms.extend(han[i] + han[i + 1] for i in range(len(han) - 1))
    return atoms


def content_terms(text: str) -> list[str]:
    """切词并去掉停用词和水印噪声，得到真正用于检索的实质词。"""
    terms = []
    for t in tokenize(text):
        if t in STOP_WORDS or t in NOISE_TERMS:
            continue
        # 中文 bigram 里只要含一个停用单字（如“搭什/们在”），就视为噪声组合
        if (len(t) == 2 and _HAN_RE.fullmatch(t[0]) and _HAN_RE.fullmatch(t[1])
                and (t[0] in STOP_WORDS or t[1] in STOP_WORDS)):
            continue
        terms.append(t)
    return terms


def _join_items(items: Any) -> str:
    """把可能是字符串、或 {subject,predicate,object} 字典的列表统一拼成文本。"""
    out: list[str] = []
    for x in (items or []):
        if isinstance(x, dict):
            out.append(" ".join(str(v) for v in x.values() if v))
        else:
            out.append(str(x))
    return " ".join(s for s in out if s)


@dataclass
class M1Retriever:
    book_state: dict[str, Any]
    _docs: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._build()

    def _page_text(self, page: dict[str, Any]) -> str:
        visual = page.get("visual_content", {})
        # 真实 book_state 里 objects 可能是带 name 的对象字典，也可能直接是名词，
        # 这里统一取出名字，避免直接 join 报错。
        object_names = [
            o.get("name", "") if isinstance(o, dict) else str(o)
            for o in (visual.get("objects") or [])
        ]
        parts = [
            page.get("text", {}).get("raw", ""),
            visual.get("summary", ""),
            visual.get("action", ""),
            page.get("scene", {}).get("name", ""),
            " ".join(name for name in object_names if name),
            " ".join(c.get("name", "") for c in page.get("characters", [])),
        ]
        return " ".join(str(p) for p in parts if p)

    def _build(self) -> None:
        for page in self.book_state.get("pages", []):
            text = self._page_text(page)
            tokens = [t for t in tokenize(text) if t not in NOISE_TERMS]
            self._docs.append({
                "page_no": page.get("page_no"),
                "text": text,
                "tokens": tokens,
                "length": len(tokens) or 1,
            })

    def search(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        q_terms = list(dict.fromkeys(content_terms(query)))
        if not q_terms:
            return []
        n_q = len(q_terms)
        hits = []
        for doc in self._docs:
            matched = 0
            tf = 0
            for term in q_terms:
                count = doc["tokens"].count(term)
                if count:
                    matched += 1
                    tf += count
            if not matched:
                continue
            # 覆盖度：问题里有多少实质词在这页命中，是最主要的相关性信号
            coverage = matched / n_q
            # 原文连续子串命中再加分
            compact = re.sub(r"\s+", "", doc["text"].lower())
            q_compact = re.sub(r"\s+", "", query.lower())
            phrase = 1.0 if (q_compact and q_compact in compact) else 0.0
            raw = coverage * 1.5 + min(tf, 5) * 0.1 + phrase
            # 温和长度归一：长页面只做轻微折减，避免单字命中被稀释到门槛以下
            score = raw / (1.0 + 0.005 * doc["length"])
            hits.append({
                "page_no": doc["page_no"],
                "score": round(score, 4),
                "matched_terms": matched,
            })
        return sorted(hits, key=lambda h: (-h["score"], h["page_no"]))[:top_k]

    def answer(self, query: str, memory: Optional["ConversationMemory"] = None) -> dict[str, Any]:
        rewritten = memory.rewrite(query) if memory else query
        hits = self.search(rewritten)

        # 门槛：必须有实质词命中，且 top 分数达到阈值；否则判无证据，不硬答
        if not hits or hits[0]["score"] < 0.35:
            result = {
                "query": query,
                "answer": "这本绘本里没有找到相关的内容。",
                "evidence_pages": [],
                "characters": [],
                "confidence": 0.0,
                "generator": "m1_keyword_retriever",
                "hits": hits,
            }
            if memory:
                memory.remember(query, result)
            return result

        # 聚焦：top1 为主，分数达到 top1 的 60% 以上才纳入。
        # 普通问题最多 2 页，避免把整本书念出来；列举类问题才放宽到 3 页。
        top_score = hits[0]["score"]
        listing = any(w in query for w in ["哪些", "都", "所有", "谁", "list", "all"])
        limit = 3 if listing else 2
        kept = [h for h in hits if h["score"] >= top_score * 0.6][:limit]
        evidence_pages = [h["page_no"] for h in kept]
        pages_by_no = {p["page_no"]: p for p in self.book_state.get("pages", [])}
        evidence = [pages_by_no[n] for n in evidence_pages if n in pages_by_no]

        characters: list[str] = []
        for page in evidence:
            for char in page.get("characters", []):
                name = char.get("name")
                if name and name not in characters:
                    characters.append(name)

        if any(w in query for w in ["谁", "哪个", "人物", "who"]):
            answer_text = ("相关的角色有：" + "、".join(characters)) if characters else \
                "没有找到对应的角色。"
        elif any(w in query for w in ["哪", "哪里", "几页", "where", "which page"]):
            answer_text = "相关内容在第" + "、".join(str(n) for n in evidence_pages) + "页。"
        else:
            summaries = [p.get("visual_content", {}).get("summary", "") for p in evidence]
            answer_text = "；".join(s for s in summaries if s)

        confidence = round(min(0.95, 0.4 + top_score / 4), 3)
        result = {
            "query": query,
            "rewritten_query": rewritten,
            "answer": answer_text or "绘本里没有足够的证据回答这个问题。",
            "evidence_pages": evidence_pages,
            "characters": characters,
            "confidence": confidence,
            "generator": "m1_keyword_retriever",
            "hits": kept,
        }
        if memory:
            memory.remember(query, result)
        return result


@dataclass
class ConversationMemory:
    """轻量多轮记忆：处理“她/他/它”指代，记住当前角色与页。"""

    current_character: Optional[str] = None
    current_page: Optional[int] = None
    turns: list[dict[str, Any]] = field(default_factory=list)

    def rewrite(self, query: str) -> str:
        if any(w in query for w in ["她", "他", "它", "she", "he", "it"]) and self.current_character:
            return f"{self.current_character} {query}"
        return query

    def remember(self, query: str, answer: dict[str, Any]) -> None:
        chars = answer.get("characters", [])
        if chars:
            self.current_character = chars[0]
        if answer.get("evidence_pages"):
            self.current_page = answer["evidence_pages"][0]
        self.turns.append({"query": query, "answer": answer.get("answer")})
