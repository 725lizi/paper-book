"""混合语义检索器：关键词 + 双语词表查询扩展 + 多轮指代 + 阅读位置先验。

在原 backend/agents/retrieval.py（M1Retriever）之上叠加，原文件不动：
- 索引侧：每页分字段切词（正文/摘要/情绪/事件/关系/场景/物品/角色），英文粘连词分解，
  中文沿用“字 + bigram”，记录每字段词频、情绪词否定次数、物品数、具名角色；
- 查询侧：词形变体闭合 → 双语语义词表扩展（同义词/中英对照/概念，降权）→ 代词改写；
- 打分：覆盖度（扩展词降权）+ 词频（扩展词二次降权）+ 连续子串奖励
  × 长度归一 × 对话窗口门控 + 阅读位置先验 + 问题类型加成；
- 纯代词问题走“阅读窗口”路径；全部确定性计算，离线可复现，无网络/模型依赖。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .lexicon import Lexicon, en_variants, is_named_character
from .retrieval import NOISE_TERMS, STOP_WORDS, _join_items, tokenize

# 各字段基准权重（索引侧）
FIELD_WEIGHTS = {
    "raw": 1.0,
    "summary": 1.0,
    "v_action": 0.9,
    "v_emotion": 1.0,
    "events": 0.9,
    "relations": 0.8,
    "scene": 0.7,
    "objects": 0.9,
    "c_names": 1.1,
    "c_appearance": 0.6,
    "c_action": 0.9,
    "c_emotion": 1.0,
}

# 问题类型 → 字段加权（查询侧）
TYPE_FIELD_MULT = {
    "who": {"c_names": 1.4, "c_action": 1.2},
    "where": {"scene": 1.4},
    "emotion": {"v_emotion": 1.5, "c_emotion": 1.5},
    "what": {"objects": 1.3, "v_action": 1.2},
    "meaning": {"raw": 1.5},
}

# 阅读位置先验（页）。先验是有界、温和的加分，只在内容相近时让近页优先。
PRIOR_RECENCY_A = 0.20
PRIOR_RECENCY_SIGMA = 2.0
PRIOR_FORWARD_A = 0.12
PRIOR_FORWARD_SIGMA = 3.0
# 阅读窗口与温和门控：窗口内为 1；窗口外平滑衰减，地板 0.5（弱远页被抑制，
# 顺读时锚点不乱跳；强内容远页配合词表仍能胜出）
WINDOW_BACK = 2
WINDOW_FORWARD = 4
GATE_FLOOR = 0.5
GATE_SIGMA = 2.0
EVIDENCE_THRESHOLD = 0.35
TYPE_BONUS = {"who_named": 0.5, "who_any": 0.1, "where": 0.04, "emotion": 0.05}
WHAT_OBJ_BONUS = 0.02

_EN_RE = re.compile(r"[a-z0-9]+")


@dataclass
class _DocPage:
    page: dict[str, Any]
    page_no: int
    tokens: dict[str, dict[str, int]] = field(default_factory=dict)  # token -> field -> tf
    total_tf: dict[str, int] = field(default_factory=dict)
    compact: str = ""
    length: int = 1
    objects_count: int = 0
    named_chars: bool = False
    has_chars: bool = False
    scene_name: str = ""
    emotion_neg: dict[str, int] = field(default_factory=dict)  # 情绪词 -> 否定出现次数


class HybridRetriever:
    generator = "hybrid_semantic_retriever"

    def __init__(self, book_state: dict[str, Any], book_name: Optional[str] = None) -> None:
        self.book_state = book_state
        self.book_name = book_name
        self.lexicon = Lexicon(book_name)
        # 真正的指代词集合：只有命中这些词的“无实质内容”问题才走阅读窗口，
        # 空/纯标点/纯虚词不硬答
        self._pronoun_set = {
            str(w).lower()
            for words in self.lexicon.pronouns.values()
            for w in words
        }
        self._docs: list[_DocPage] = []
        self._build()

    # ---------- 索引 ----------
    def _field_texts(self, page: dict[str, Any]) -> dict[str, str]:
        visual = page.get("visual_content", {}) or {}
        object_names: list[str] = []
        object_descs: list[str] = []
        for o in (visual.get("objects") or []):
            if isinstance(o, dict):
                object_names.append(o.get("name") or o.get("object_name") or "")
                object_descs.append(o.get("description", "") or o.get("appearance", ""))
            else:
                object_names.append(str(o))
        c_names: list[str] = []
        c_app: list[str] = []
        c_act: list[str] = []
        c_emo: list[str] = []
        for c in page.get("characters", []) or []:
            c_names.append(c.get("name", ""))
            c_names.extend(c.get("aliases") or [])
            c_app.append(c.get("appearance", ""))
            c_act.append(c.get("action", ""))
            c_emo.append(c.get("emotion", ""))
        return {
            "raw": page.get("text", {}).get("raw", ""),
            "summary": visual.get("summary", ""),
            "v_action": visual.get("action", ""),
            "v_emotion": visual.get("emotion", ""),
            "events": _join_items(visual.get("events")),
            "relations": _join_items(visual.get("relations")),
            "scene": page.get("scene", {}).get("name", ""),
            "objects": " ".join(str(x) for x in object_names + object_descs if x),
            "c_names": " ".join(str(x) for x in c_names if x),
            "c_appearance": " ".join(str(x) for x in c_app if x),
            "c_action": " ".join(str(x) for x in c_act if x),
            "c_emotion": " ".join(str(x) for x in c_emo if x),
        }

    def _build(self) -> None:
        emotion_words = self.lexicon.emotion_words_zh()
        for page in self.book_state.get("pages", []):
            page_no = page.get("page_no")
            fields = self._field_texts(page)
            doc = _DocPage(page=page, page_no=page_no)
            for fname, text in fields.items():
                for tok in tokenize(str(text)):
                    if tok in NOISE_TERMS:
                        continue
                    if _EN_RE.fullmatch(tok) and tok in STOP_WORDS:
                        continue  # 英文停用词不索引进正文索引
                    if _EN_RE.fullmatch(tok):
                        pieces = self.lexicon.decompose_en(tok)
                    else:
                        pieces = [tok]
                    for p in pieces:
                        if p in NOISE_TERMS:
                            continue
                        doc.tokens.setdefault(p, {}).setdefault(fname, 0)
                        doc.tokens[p][fname] += 1
                        doc.total_tf[p] = doc.total_tf.get(p, 0) + 1
                        doc.length += 1
            # 情绪词否定统计（整页拼接文本扫一遍）
            all_text = re.sub(r"\s+", "", " ".join(str(x) for x in fields.values()))
            for w in emotion_words:
                neg = 0
                for m in re.finditer(w, all_text):
                    start = max(0, m.start() - 2)
                    if any(ch in "不没别无未" for ch in all_text[start:m.start()]):
                        neg += 1
                if neg:
                    doc.emotion_neg[w] = neg
            doc.compact = re.sub(r"\s+", "", " ".join(str(x) for x in fields.values())).lower()
            visual = page.get("visual_content", {}) or {}
            doc.objects_count = len(visual.get("objects") or [])
            chars = page.get("characters", []) or []
            doc.has_chars = bool(chars)
            doc.named_chars = any(
                is_named_character(c.get("name", ""), c.get("aliases") or []) for c in chars
            )
            doc.scene_name = page.get("scene", {}).get("name", "")
            self._docs.append(doc)

    def _page_by_no(self, n: Any) -> Optional[dict[str, Any]]:
        for p in self.book_state.get("pages", []):
            if p.get("page_no") == n:
                return p
        return None

    def _doc_by_no(self, n: Any) -> Optional[_DocPage]:
        for d in self._docs:
            if d.page_no == n:
                return d
        return None

    # ---------- 打分 ----------
    def _weighted_tf(self, doc: _DocPage, tok: str, type_mult: dict[str, float]) -> float:
        tf = 0.0
        for fname, cnt in doc.tokens.get(tok, {}).items():
            tf += cnt * FIELD_WEIGHTS[fname] * type_mult.get(fname, 1.0)
        return tf

    def search(
        self,
        query: str,
        memory: Optional["HybridMemory"] = None,
        top_k: int = 3,
    ) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
        """返回 (hits, 路径, 内部信息)。路径: keyword / pronoun_window / no_content。"""
        qtype = self.lexicon.detect_question_type(query)
        e = memory.current_page if memory else None
        anchor = max(memory.context_pages) if (memory and memory.context_pages) else e

        # 实质词为 0 且没命中问题模式时，只有真正含指代词的问题才走阅读窗口；
        # 空/纯标点/纯虚词（的吗呢啊）一律判无内容，不硬答邻近页
        content_toks = [t for t in tokenize(query.lower())
                        if t not in STOP_WORDS and t not in NOISE_TERMS]
        if not content_toks and not self.lexicon.has_pattern(query):
            has_pronoun = any(t in self._pronoun_set for t in tokenize(query.lower()))
            if has_pronoun and anchor is not None:
                return self._pronoun_window(qtype, anchor, top_k), "pronoun_window", {"qtype": qtype, "e": anchor}
            return [], "no_content", {"qtype": qtype}

        expanded = self.lexicon.expand(query)

        # meaning 类问题剔除脚手架词（单词/意思/词…），只保留被问的词本身
        if qtype == "meaning":
            scaffolding = self.lexicon.scaffolding_tokens(qtype)
            expanded = {k: v for k, v in expanded.items() if k not in scaffolding}

        # 指代改写：他/她/he/she -> 当前角色；它/it/this -> 上一轮话题实体
        if memory:
            for term, w in memory.rewrite_terms(query).items():
                if _EN_RE.fullmatch(term):
                    base = self.lexicon.irregulars.get(term, term)
                    toks = sorted(en_variants(base))
                else:
                    toks = [t for t in tokenize(term) if t not in STOP_WORDS]
                cur = expanded.setdefault(term, {"weight": 0.0, "tokens": [], "phrase": ()})
                cur["weight"] = max(cur["weight"], w)
                cur["tokens"] = sorted(set(cur["tokens"]) | set(toks))

        if not expanded:
            return [], "no_content", {"qtype": qtype}

        # 书目级过滤：整本书都匹配不到的词条剔除（避免稀释覆盖度）
        kept: list[dict[str, Any]] = []
        for key, info in expanded.items():
            phrase = info.get("phrase") or ()
            if phrase:
                present = any(all(d.total_tf.get(c, 0) for c in phrase) for d in self._docs)
            else:
                present = any(
                    any(d.total_tf.get(t, 0) for t in info.get("tokens", []))
                    for d in self._docs
                )
            if present:
                kept.append({
                    "key": key,
                    "weight": float(info["weight"]),
                    "tokens": list(info.get("tokens", [])),
                    "phrase": tuple(phrase),
                    "is_emotion": any(
                        t in self.lexicon.emotion_terms
                        for t in ([key] + list(info.get("tokens", [])) + list(phrase))
                    ),
                })
        if not kept:
            # meaning 类问题（“这句话什么意思”）剔除脚手架词后只剩碎片、无实质可检索词，
            # 但伴读中已有锚点：回退到锚点页解释当前页。其他类型（含无关问题）不借锚点硬答
            if qtype == "meaning" and anchor is not None:
                return self._pronoun_window(qtype, anchor, top_k), "pronoun_window", \
                    {"qtype": qtype, "e": anchor, "fallback": True}
            return [], "no_content", {"qtype": qtype}

        total_w = sum(k["weight"] for k in kept)
        type_mult = TYPE_FIELD_MULT.get(qtype, {})
        q_compact = re.sub(r"\s+", "", query.lower())

        # 对话上下文：本轮引用的证据页集合作为“阅读位置锚点”
        anchors = memory.context_pages if memory else None
        lo_anchor = min(anchors) if anchors else None
        hi_anchor = max(anchors) if anchors else None

        hits: list[dict[str, Any]] = []
        for doc in self._docs:
            matched_w = 0.0
            tf_w = 0.0
            n_sources = 0
            emo_matched = 0
            for entry in kept:
                w = entry["weight"]
                if entry["phrase"]:
                    comps = list(entry["phrase"])
                    if all(doc.total_tf.get(c, 0) for c in comps):
                        tf = min(self._weighted_tf(doc, c, type_mult) for c in comps)
                        matched_w += w
                        tf_w += w * w * max(tf, 0.0)
                        n_sources += 1
                else:
                    # 词频只统计“显著 token”（≥2 字符：词/bigram）；中文单字太歧义，
                    # 仅在没有词级命中时按半权兜底（“狗”不应靠单字蹭满 tf）
                    big_tf = 0.0
                    small_tf = 0.0
                    for tok in entry["tokens"]:
                        t = self._weighted_tf(doc, tok, type_mult)
                        if t > 0:
                            if len(tok) >= 2:
                                big_tf += t
                            else:
                                small_tf += t
                    if big_tf > 0:
                        credit = 1.0
                        tf = big_tf
                    elif small_tf > 0:
                        credit = 0.5
                        tf = small_tf
                    else:
                        continue
                    matched_w += w * credit
                    eff = tf * credit
                    if qtype == "emotion" and entry["is_emotion"]:
                        neg = sum(doc.emotion_neg.get(t, 0) for t in entry["tokens"])
                        eff = max(0.05, tf * credit - 0.75 * neg)
                        emo_matched += 1
                    tf_w += w * w * eff
                    n_sources += 1
            if n_sources == 0:
                continue
            coverage = matched_w / total_w if total_w else 0.0
            raw = 1.5 * coverage + 0.12 * min(tf_w, 8.0)
            phrase_bonus = 1.0 if (q_compact and q_compact in doc.compact) else 0.0

            gate = 1.0
            prior = 0.0
            if anchors:
                gate = self._position_gate(doc.page_no, lo_anchor, hi_anchor)
                if qtype == "who":
                    # who 问句常指向“稍后几页”的答案（谁买了零食→下一页面的对话），
                    # 先验峰放在 max 锚点 +3，再叠一个弱近邻项
                    for a in (hi_anchor,):
                        prior += 0.45 * math.exp(-(((doc.page_no - a - 3) / 2.0) ** 2)) + \
                            0.10 * math.exp(-(((doc.page_no - a) / 2.0) ** 2))
                else:
                    for a in anchors:
                        d_e = abs(doc.page_no - a)
                        d_f = max(0, doc.page_no - a)
                        prior = max(prior,
                                    PRIOR_RECENCY_A * math.exp(-((d_e / PRIOR_RECENCY_SIGMA) ** 2)) +
                                    PRIOR_FORWARD_A * math.exp(-((d_f / PRIOR_FORWARD_SIGMA) ** 2)))

            length_norm = 1.0 / (1.0 + 0.10 * math.log(doc.length or 1))
            bonus = 0.0
            if qtype == "who":
                bonus = TYPE_BONUS["who_named"] if doc.named_chars else \
                    (TYPE_BONUS["who_any"] if doc.has_chars else 0.0)
            elif qtype == "where":
                bonus = TYPE_BONUS["where"] if doc.scene_name else 0.0
            elif qtype == "emotion" and emo_matched:
                bonus = TYPE_BONUS["emotion"]
            elif qtype == "what":
                bonus = WHAT_OBJ_BONUS * min(doc.objects_count, 5) / 5.0

            base_score = (raw + phrase_bonus) * length_norm + prior + bonus
            score = (raw + phrase_bonus) * length_norm * gate + prior + bonus * gate
            hits.append({
                "page_no": doc.page_no,
                "score": round(score, 4),
                "base_score": round(base_score, 4),
                "gate": gate,
                "matched_terms": n_sources,
                "coverage": round(coverage, 4),
            })
        hits.sort(key=lambda h: (-h["score"], h["page_no"]))
        return hits[:top_k], "keyword", {"qtype": qtype, "e": e, "expanded": len(kept)}

    def _position_gate(
        self, page_no: int, lo_anchor: int, hi_anchor: int
    ) -> float:
        """阅读位置温和门控：窗口内为 1；窗口外按“超出窗口的距离”平滑衰减到 GATE_FLOOR。

        大白话：门控只让“离当前阅读位置近的页”略微优先。顺读时弱远页被轻微压一下，
        锚点不会乱跳；跳着问、正确答案在后面时，远页最多只打七折，强内容仍能赢。
        """
        lo_edge = lo_anchor - WINDOW_BACK
        hi_edge = hi_anchor + WINDOW_FORWARD
        if lo_edge <= page_no <= hi_edge:
            return 1.0
        excess = (lo_edge - page_no) if page_no < lo_edge else (page_no - hi_edge)
        return GATE_FLOOR + (1.0 - GATE_FLOOR) * math.exp(-((excess / GATE_SIGMA) ** 2))

    def _pronoun_window(self, qtype: str, e: int, top_k: int) -> list[dict[str, Any]]:
        """纯代词问题：围绕当前阅读位置选页。who 向前看，what 紧邻当前页前后。"""
        if qtype == "who":
            lo, hi = e, e + 2
        elif qtype == "what":
            lo, hi = e - 1, e + 1
        else:
            lo, hi = e - 1, e + 2
        cands = [d for d in self._docs if lo <= int(d.page_no or 0) <= hi]
        cands.sort(key=lambda d: (
            -d.objects_count,
            abs(int(d.page_no) - e),
            int(d.page_no),
        ))
        return [{
            "page_no": d.page_no,
            "score": round(0.5, 4),
            "matched_terms": 0,
            "coverage": 0.0,
        } for d in cands[:top_k]]

    # ---------- 回答 ----------
    def answer(self, query: str, memory: Optional["HybridMemory"] = None) -> dict[str, Any]:
        qtype = self.lexicon.detect_question_type(query)
        rewritten = memory.rewrite(query) if memory else query
        # 取更宽候选池（top6），证据页仍由 70% 门控与补洞逻辑收敛，
        # 避免正确紧邻页因排在前三之外而彻底丢失
        hits, path, info = self.search(query, memory, top_k=6)

        if not hits or (path == "keyword" and hits[0]["score"] < EVIDENCE_THRESHOLD):
            result = {
                "query": query,
                "answer": "这本绘本里没有找到相关的内容。",
                "evidence_pages": [],
                "characters": [],
                "confidence": 0.0,
                "generator": self.generator,
                "hits": [],
            }
            if memory:
                memory.remember(query, result, self)
            return result

        top_score = hits[0]["score"]
        listing = qtype == "list"
        limit = 3 if listing else 2
        # 聚焦：top1 为主，分数达到 top1 的 70% 以上才纳入（防止低分“陪跑页”污染
        # 下一轮阅读位置锚点）
        kept = [h for h in hits if h["score"] >= top_score * 0.7][:limit]
        # 补洞：两个选中页之间若夹着同样达到门控的页（如正确页以极微差被挤出），
        # 补入，避免证据页出现页码空洞、漏掉紧邻的关键页
        if len(kept) >= 2:
            kept_nos = {h["page_no"] for h in kept}
            qualified = {h["page_no"]: h for h in hits if h["score"] >= top_score * 0.7}
            fill = []
            for a, b in zip(sorted(kept, key=lambda h: h["page_no"]),
                            sorted(kept, key=lambda h: h["page_no"])[1:]):
                for mid in range(a["page_no"] + 1, b["page_no"]):
                    if mid not in kept_nos and mid in qualified:
                        fill.append(qualified[mid])
            if fill:
                kept = sorted(kept + fill, key=lambda h: (-h["score"], h["page_no"]))
        evidence_pages = [h["page_no"] for h in kept]
        # 转变/结果题（一开始…后来、最后…）答案常落在后面的叙事页，补入后续
        # 有实质内容的页（跳过水印/空页），让 braver、snack 这类结果词进证据
        extra = self._transition_extra(query, evidence_pages)
        for n in extra:
            if n not in evidence_pages:
                evidence_pages.append(n)
        pages = [p for p in (self._page_by_no(n) for n in evidence_pages) if p]

        characters: list[str] = []
        for page in pages:
            for char in page.get("characters", []) or []:
                name = char.get("name")
                if name and name not in characters:
                    characters.append(name)

        if qtype == "who":
            named = [c for c in characters if is_named_character(c, [])]
            answer_text = ("相关的角色有：" + "、".join(named)) if named else \
                (("相关的角色有：" + "、".join(characters)) if characters else "没有找到对应的角色。")
        elif qtype == "where":
            scenes = [str(p.get("scene", {}).get("name", "")) for p in pages if p]
            answer_text = "相关内容在第" + "、".join(str(n) for n in evidence_pages) + "页。" + \
                (("（场景：" + scenes[0] + "）") if scenes and scenes[0] else "")
        elif qtype == "emotion":
            answer_text = "看起来" + ("开心" if self._emotion_polarity(pages) else "不太开心") + "。"
        elif qtype == "meaning":
            sentence = self._find_sentence(pages, query)
            answer_text = sentence or \
                "相关词句在第" + "、".join(str(n) for n in evidence_pages) + "页。"
        else:
            # 先给书里的原文（精确词，如 POPCORN/braver），再补画面理解摘要，
            # 两者都没有时才退回“在第几页”
            raw_text = self._raw_evidence_text(pages)
            summaries = [p.get("visual_content", {}).get("summary", "") for p in pages if p]
            parts = [raw_text] + [s for s in summaries if s]
            answer_text = "；".join(x for x in parts if x) or \
                "相关内容在第" + "、".join(str(n) for n in evidence_pages) + "页。"

        confidence = round(min(0.9, 0.45 + top_score / 4), 3) if path == "keyword" else 0.45
        result = {
            "query": query,
            "rewritten_query": rewritten,
            "answer": answer_text or "绘本里没有足够的证据回答这个问题。",
            "evidence_pages": evidence_pages,
            "characters": characters,
            "confidence": confidence,
            "generator": self.generator,
            "search_path": path,
            "hits": kept,
        }
        if memory:
            memory.remember(query, result, self)
        return result

    def _emotion_polarity(self, pages: list[dict[str, Any]]) -> bool:
        """top 页情绪词正/负出现次数比较：否定占多 → 负面情绪。"""
        emotion_words = self.lexicon.emotion_words_zh()
        pos = neg = 0
        parts: list[str] = []
        for p in pages:
            f = self._field_texts(p)
            parts.extend([f.get("c_emotion", ""), f.get("v_emotion", ""), f.get("raw", "")])
        compact = re.sub(r"\s+", "", " ".join(parts))
        for w in emotion_words:
            for m in re.finditer(w, compact):
                start = max(0, m.start() - 2)
                if any(ch in "不没别无未" for ch in compact[start:m.start()]):
                    neg += 1
                else:
                    pos += 1
        return pos >= neg

    # 原文水印/噪声：含这些片段的句子直接丢弃，独立页码数字也去掉
    _WATERMARK_HINTS = (
        "参赛", "请勿外传", "仅供", "创新大赛", "纸书智伴", "人工智能",
        "阅读指导", "汉字源流", "甲骨文", "小篆", "隶书", "楷书", "金文",
    )

    def _raw_evidence_text(self, pages: list[dict[str, Any]]) -> str:
        """提取证据页原文 OCR，去掉水印与页码，保留绘本真正的叙事文字。

        大白话：把页面上“书里本来印的话”挑出来，系统自带的水印和页码不算；
        这样像 POPCORN、braver 这种书里的原词能直接进答案，不会被丢掉。
        """
        kept: list[str] = []
        for p in pages:
            raw = str(p.get("text", {}).get("raw", ""))
            for s in re.split(r"[。！？!?]|(?<=[a-z])\s+(?=[A-Z])", raw):
                s = re.sub(r"\b\d+\b", "", s)
                s = re.sub(r"\s+", " ", s).strip(" ，,.;；")
                if not s:
                    continue
                if any(h in s for h in self._WATERMARK_HINTS):
                    continue
                kept.append(s)
        # 去重保序
        seen: set[str] = set()
        uniq = []
        for s in kept:
            if s not in seen:
                seen.add(s)
                uniq.append(s)
        return "；".join(uniq)

    # 转变/结果题标记：问“变化、后来、最后”的问题，答案在后面的叙事页
    _TRANSITION_MARKERS = (
        "后来", "一开始", "最后", "然后", "不再", "later", "then", "finally", "now",
    )

    def _transition_extra(self, query: str, evidence_pages: list[int]) -> list[int]:
        """转变题：从最靠后的证据页向后找，补入有实质叙事文字的页（跳过空/水印页）。

        大白话：孩子问“他一开始害怕，后来怎么了”，答案不在当前页、而在后面那页。
        这里就往后翻，把真正有字（不是水印）的页补进来；最多补两页、范围不超过 +4。
        """
        q = query.lower()
        if not any(m in q for m in self._TRANSITION_MARKERS):
            return []
        start = max(evidence_pages)
        out: list[int] = []
        for n in range(start + 1, start + 5):
            page = self._page_by_no(n)
            if not page:
                continue
            if self._raw_evidence_text([page]):
                out.append(n)
            if len(out) >= 2:
                break
        return out

    def _find_sentence(self, pages: list[dict[str, Any]], query: str) -> str:
        """找包含查询中英文实词（含词形变体）的原文句子（“单词是什么意思”类问题）。"""
        q = query.lower()
        words = [t for t in tokenize(q) if re.fullmatch(r"[a-z]{3,}", t)]
        if not words:
            return ""
        variants: set[str] = set()
        for w in words:
            variants |= en_variants(self.lexicon.irregulars.get(w, w))
        for p in pages:
            for s in re.split(r"[。！？!?]", p.get("text", {}).get("raw", "")):
                if set(tokenize(s.lower())) & variants:
                    return s.strip() + f"（第{p.get('page_no')}页）"
        return ""


@dataclass
class HybridMemory:
    """多轮记忆：当前页集合（锚点）、当前角色、上一轮话题实体，用于代词改写与阅读窗口。"""

    current_page: Optional[int] = None
    context_pages: list[int] = field(default_factory=list)
    current_character: Optional[str] = None
    topic: Optional[str] = None
    turns: list[dict[str, Any]] = field(default_factory=list)

    def rewrite(self, query: str) -> str:
        q = query.lower()
        char_pronoun = bool(re.search(r"[她他]|\bhe\b|\bshe\b", q)) and not re.search(r"who|谁", q)
        if char_pronoun and self.current_character:
            return f"{self.current_character} {query}"
        return query

    def rewrite_terms(self, query: str) -> dict[str, float]:
        """代词 → 记忆实体的带权词表。他/她→当前角色；它/it/this→上一轮话题（仅限角色/物品）。"""
        q = query.lower()
        out: dict[str, float] = {}
        char_pronoun = bool(re.search(r"[她他]|\bhe\b|\bshe\b", q)) and not re.search(r"who|谁", q)
        obj_pronoun = bool(re.search(r"它|\bit\b|\bthis\b|\bthat\b", q))
        if char_pronoun and self.current_character:
            out[self.current_character] = 0.6
        if obj_pronoun and self.topic:
            out[self.topic] = 0.6
        return out

    def remember(self, query: str, answer: dict[str, Any], retriever: "HybridRetriever") -> None:
        pages = answer.get("evidence_pages") or []
        if pages:
            self.current_page = pages[0]
            # 锚点：本轮引用的全部证据页（上一轮 top1 可能是“陪跑页”，用集合更稳）
            self.context_pages = list(dict.fromkeys(pages))[:3]

        expanded = retriever.lexicon.expand(query)
        query_tokens: set[str] = set()
        for key, info in expanded.items():
            query_tokens.add(key)
            query_tokens.update(info.get("tokens", []))

        # 当前角色：证据页里名字/别名与问题扩展词重叠的具名角色（找不到则保留旧值）。
        # 匹配要求“显著 token”（≥2 字符：词/bigram），避免“小”这类单字造成误判；别名优先于占位名。
        found_char = None
        found_topic = None
        for n in pages:
            page = retriever._page_by_no(n)
            if not page:
                continue
            for char in page.get("characters", []) or []:
                named = is_named_character(char.get("name", ""), char.get("aliases") or [])
                cands = list(char.get("aliases") or []) + [char.get("name", "")]
                for cand in cands:
                    sig = {t for t in tokenize(str(cand)) if len(t) >= 2}
                    if sig & query_tokens:
                        if named and not found_char:
                            found_char = str(cand)
                        if not found_topic:
                            found_topic = str(cand)
            if not found_topic:
                visual = page.get("visual_content", {}) or {}
                for obj in visual.get("objects") or []:
                    obj_name = obj.get("name") if isinstance(obj, dict) else str(obj)
                    # 只把“干净的名词”（≤4 字）当话题，长描述串（“T恤上的爆米花盒图案”）不参与指代
                    if obj_name and len(str(obj_name)) <= 4 and set(tokenize(str(obj_name))) & query_tokens:
                        found_topic = str(obj_name)
                        break
        if found_char:
            self.current_character = found_char
        # 话题实体只保留“上一轮”的（找不到就清空，避免过期实体干扰）
        self.topic = found_topic
        self.turns.append({"query": query, "answer": answer.get("answer")})
