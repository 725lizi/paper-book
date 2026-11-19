"""双语语义词表加载与查询扩展（纯标准库，离线可复现）。

职责：
- 加载 semantic_lexicon.json（通用组 + 按书名加载的组，alias_of 双向合并）；
- 查询侧扩展：把问题里的词展开成“同义词/中英对照/概念”词条集合，每个词条带
  权重与“索引侧表面形式”（英文词形变体、中文字+bigram）；
- 英文粘连词分解（OCR 丢空格）：词典贪心最长匹配，把
  ``kuanhasbeenafraidtoseefilms`` 还原成 kuan/has/been/afraid/to/see/films；
- 问题类型判定（who/where/why/what/emotion/meaning/list）。

设计原则：原词权重恒为 1.0；词形变体与原词同权（同一个词，只是变形）；
同义词 0.7、中英对照 0.6、弱概念 0.45~0.5，扩展词命中始终比原词命中“更轻”。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Optional

from .retrieval import NOISE_TERMS, STOP_WORDS, tokenize

_LEXICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "semantic_lexicon.json")

_EN_WORD_RE = re.compile(r"[a-z0-9]{2,}")
_HAN_CHAR_RE = re.compile(r"[一-鿿]")

# 英文轻量词形：加后缀/去后缀双向变体（不追求语言学完备，只解决绘本常见变形）
_NO_STRIP_S = {"has", "was", "is", "as", "yes", "bus", "gas", "his", "this", "its",
               "ours", "yours", "us", "class", "grass", "news", "series"}

# 通用未命名角色模式：命中这些名字的角色不算“有名有姓”
_UNNAMED_RE = re.compile(
    r"未命名|小女孩|小男孩|角色\d|成年|女士|先生|男人|女人|男孩|女孩|第一人称|人物|小狗|小矮人|精灵|剪影"
)

# 动作/证据线索：问题里出现这些词时，情绪词（害怕/braver…）只是背景，真正在问
# “做了什么/为什么/怎么知道”，不能判成情绪极性题——否则只会回“看起来开心”，
# 丢掉证据页里的具体内容（如闭眼、埋进爸爸胸口）。
_EMOTION_EVIDENCE_CUES = (
    "怎么做", "做什么", "怎么办", "怎么知道", "为什么", "咋办", "什么", "啥",
    "what", "how", "why",
)


def en_variants(word: str) -> set[str]:
    """英文词的形态变体集合（含原词）。双向：去后缀 + 生成后缀。"""
    out = {word}
    w = word
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss") and not w.endswith("us") \
            and w not in _NO_STRIP_S:
        out.add(w[:-1])
    if len(w) > 4 and w.endswith("ies"):
        out.add(w[:-3] + "y")
    if len(w) > 4 and w.endswith("es"):
        out.add(w[:-2])
    if len(w) > 5 and w.endswith("ing"):
        s = w[:-3]
        out.add(s)
        out.add(s + "e")
        if len(s) > 2 and s[-1] == s[-2]:
            out.add(s[:-1])
    if len(w) > 4 and w.endswith("ed"):
        s = w[:-2]
        out.add(s)
        out.add(s + "e")
        if len(s) > 2 and s[-1] == s[-2]:
            out.add(s[:-1])
    # 正向生成：snore -> snoring、make -> making、carry -> carries
    if len(w) > 2:
        if w.endswith("e"):
            out.add(w[:-1] + "ing")
            out.add(w + "d")
            out.add(w + "s")
        elif w.endswith("y"):
            out.add(w[:-1] + "ies")
            out.add(w + "ing")
            out.add(w + "s")
        else:
            out.add(w + "s")
            out.add(w + "es")
            out.add(w + "ing")
            out.add(w + "ed")
    return {v for v in out if len(v) >= 2}


def _tokenize_zh_term(term: str) -> list[str]:
    """中文词条按检索器同一口径切词：多字词只保留词/bigram 级 token（单字太歧义），
    单字词保留单字（如“倒/叼/说”，它们本身就是可用的检索证据）。

    注意：词表里的词是人工挑选的实词，不再套用查询侧的“停用字 bigram”过滤
    （否则“和好”会因“和”是停用字而被整词误杀）。
    """
    toks = [t for t in tokenize(term) if t not in STOP_WORDS and t not in NOISE_TERMS]
    if len(term) >= 2:
        return [t for t in toks if len(t) >= 2]
    return toks


def is_named_character(name: str, aliases: list[str]) -> bool:
    """角色是否有“真正的名字”（剔除“未命名角色7/小女孩1”这类生成占位）。"""
    if aliases:
        for a in aliases:
            if not _UNNAMED_RE.search(str(a)):
                return True
    return bool(name) and not _UNNAMED_RE.search(str(name))


class _Group:
    __slots__ = ("gid", "weight", "kind", "singles", "phrases", "tokens")

    def __init__(self, gid: str, weight: float, kind: str) -> None:
        self.gid = gid
        self.weight = weight
        self.kind = kind
        self.singles: list[str] = []      # 成员词（EN 小写 / ZH 原文）
        self.phrases: list[frozenset[str]] = []  # 多词短语组件
        self.tokens: set[str] = set()     # 索引侧表面 token（含词形变体、中文切词）


class Lexicon:
    def __init__(self, book_name: Optional[str] = None) -> None:
        with open(_LEXICON_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        self.en_common: set[str] = {str(w).lower() for w in raw.get("en_common", [])}
        self.irregulars: dict[str, str] = {k.lower(): v for k, v in raw.get("irregulars", {}).items()}
        self.pronouns: dict[str, list[str]] = raw.get("pronouns", {})
        self.question_types: dict[str, list[str]] = raw.get("question_types", {})
        self.patterns: list[dict[str, Any]] = raw.get("patterns", [])

        groups: dict[str, _Group] = {}
        for g in raw.get("groups", []):
            if g.get("book") and g.get("book") != book_name:
                continue
            grp = _Group(g["id"], float(g.get("weight", 0.6)), g.get("kind", "synonym"))
            for t in g.get("terms", []):
                t = str(t).strip()
                if " " in t:
                    comps = frozenset(x for x in (self._norm_en(c) for c in t.split()) if x)
                    grp.phrases.append(comps)
                    grp.tokens.update(comps)
                else:
                    grp.singles.append(t)
                    if _EN_WORD_RE.fullmatch(t):
                        base = self.irregulars.get(self._norm_en(t), self._norm_en(t))
                        grp.tokens.update(en_variants(base))
                    else:
                        grp.tokens.update(_tokenize_zh_term(t))
            groups[grp.gid] = grp

        # alias_of 双向合并：name 组与概念组互为扩展（黄米团 <-> dog 组）
        alias_links: list[tuple[str, str]] = [
            (g["id"], g["alias_of"]) for g in raw.get("groups", [])
            if g.get("alias_of") and g["id"] in groups and g["alias_of"] in groups
        ]
        adjacency: dict[str, set[str]] = {gid: set() for gid in groups}
        for a, b in alias_links:
            adjacency[a].add(b)
            adjacency[b].add(a)
        # 传递闭包（小规模，直接迭代）
        for k in adjacency:
            for m in list(adjacency[k]):
                adjacency[k].update(adjacency[m])

        self._term_index: dict[str, list[_Group]] = {}
        for gid, grp in groups.items():
            for tok in grp.tokens:
                self._term_index.setdefault(tok, []).append(grp)
        self._groups = groups
        self._adjacency = adjacency

        self._phrase_index: dict[frozenset[str], float] = {}
        for grp in groups.values():
            for comp in grp.phrases:
                self._phrase_index[comp] = max(self._phrase_index.get(comp, 0.0), grp.weight)

        self.emotion_terms: set[str] = set()
        for grp in groups.values():
            if grp.kind == "emotion":
                self.emotion_terms.update(grp.tokens)
                for comp in grp.phrases:
                    self.emotion_terms.update(comp)

    @staticmethod
    def _norm_en(t: str) -> str:
        return str(t).strip().lower()

    # ---------- 英文粘连词分解 ----------
    def decompose_en(self, token: str) -> list[str]:
        """把被 OCR 粘连的英文 token 用词典贪心最长匹配切回单词。

        无法识别的字符按单字符残留（避免把后半段整段吞掉）。
        """
        t = token.lower()
        if len(t) < 7:
            return [t]
        parts: list[str] = []
        i, n = 0, len(t)
        while i < n:
            best = ""
            for j in range(min(n, i + 14), i + 1, -1):
                cand = t[i:j]
                if cand in self.en_common or cand in self._term_index:
                    best = cand
                    break
            if best:
                parts.append(best)
                i += len(best)
            else:
                parts.append(t[i])
                i += 1
        return parts or [t]

    def has_pattern(self, query: str) -> bool:
        """查询是否命中“问题模式”（如 can+do → 能力问句）。"""
        q = query.lower()
        return any(all(str(t).lower() in q for t in p.get("trigger", [])) for p in self.patterns)

    # ---------- 问题类型 ----------
    def detect_question_type(self, query: str) -> str:
        q = query.lower()
        for qtype, markers in self.question_types.items():
            if any(m in q for m in markers):
                # 情绪词只是背景、真正在问动作/原因/证据时，跳过情绪极性判定，
                # 落到 what/why/other 走具体内容分支
                if qtype == "emotion" and any(c in q for c in _EMOTION_EVIDENCE_CUES):
                    continue
                return qtype
        return "other"

    # ---------- 查询扩展 ----------
    def expand(self, query: str) -> dict[str, dict[str, Any]]:
        """问题 → {词条key: {weight, tokens, phrase}}。

        tokens 是索引侧表面形式；原词/其变体 weight=1.0，扩展词按组权重降权。
        多词短语词条 key 为 ``P:a|b``，phrase 为组件集合。
        """
        q_lower = query.lower()
        out: dict[str, dict[str, Any]] = {}

        def add_term(key: str, weight: float, tokens: list[str], phrase: tuple[str, ...] = ()) -> None:
            cur = out.get(key)
            if cur is None:
                out[key] = {"weight": weight, "tokens": sorted(set(tokens)),
                            "phrase": tuple(phrase)}
            else:
                if weight > cur["weight"]:
                    cur["weight"] = weight
                cur["tokens"] = sorted(set(cur["tokens"]) | set(tokens))
                if phrase and not cur["phrase"]:
                    cur["phrase"] = tuple(phrase)

        def add_member(member: str, weight: float) -> None:
            if _EN_WORD_RE.fullmatch(member):
                base = self.irregulars.get(self._norm_en(member), self._norm_en(member))
                add_term(self._norm_en(member), weight, sorted(en_variants(base)))
            else:
                add_term(member, weight, _tokenize_zh_term(member))

        # 1) 查询里的多词短语命中（make up / talk about）：短语整体算一个词条，
        #    组件词不再单独展开（避免 make 的“制作/画”同义词污染 make up 的语义），
        #    同时把短语同组的单词成员（和好/和解…）一并加入
        compact = re.sub(r"\s+", "", q_lower)
        consumed: set[str] = set()
        for comp, weight in self._phrase_index.items():
            if "".join(sorted(comp)) in compact:
                key = "P:" + "|".join(sorted(comp))
                add_term(key, weight, [], tuple(sorted(comp)))
                consumed.update(comp)
                for grp in self._groups.values():
                    if comp in grp.phrases:
                        for m in grp.singles:
                            add_member(m, grp.weight)

        # 2) 逐词：原词 1.0 + 同组扩展词降权（中文 bigram 含停用字的一并剔除，
        #    但词表收录的实词豁免，如“和好”）
        def _is_garbage_bigram(t: str) -> bool:
            return (len(t) == 2 and _HAN_CHAR_RE.fullmatch(t[0]) and _HAN_CHAR_RE.fullmatch(t[1])
                    and (t[0] in STOP_WORDS or t[1] in STOP_WORDS)
                    and t not in self._term_index)

        tokens = [t for t in tokenize(q_lower)
                  if t not in STOP_WORDS and t not in NOISE_TERMS and not _is_garbage_bigram(t)]
        for tok in tokens:
            if tok in consumed:
                continue
        for tok in tokens:
            if _EN_WORD_RE.fullmatch(tok):
                base = self.irregulars.get(tok, tok)
                add_term(tok, 1.0, sorted(en_variants(base)))
                for v in en_variants(base):
                    for grp in self._term_index.get(v, []):
                        self._add_group_members(grp, v, add_member, add_term)
            else:
                add_term(tok, 1.0, [tok])
                for grp in self._term_index.get(tok, []):
                    self._add_group_members(grp, tok, add_member, add_term)

        # 3) 模式扩展：can+do -> 能力词；what happened -> 事件词
        for pat in self.patterns:
            triggers = [str(t).strip().lower() for t in pat.get("trigger", [])]
            if all(t in q_lower for t in triggers):
                for e in pat.get("expand", []):
                    add_member(str(e), float(pat.get("weight", 0.5)))
        return out

    def _add_group_members(self, grp: _Group, hit_tok: str, add_member, add_term) -> None:
        """把命中组（含 alias 双向合并后的邻组）的全部成员加入扩展。"""
        for gid in self._adjacency.get(grp.gid, set()) | {grp.gid}:
            g = self._groups.get(gid)
            if not g:
                continue
            for m in g.singles:
                if _EN_WORD_RE.fullmatch(m):
                    base = self.irregulars.get(self._norm_en(m), self._norm_en(m))
                    if m != hit_tok:
                        add_member(m, g.weight)
                elif m != hit_tok:
                    add_member(m, g.weight)
            for comp in g.phrases:
                key = "P:" + "|".join(sorted(comp))
                add_term(key, g.weight, [], tuple(sorted(comp)))

    def is_emotion_term(self, term: str) -> bool:
        return term in self.emotion_terms

    def emotion_words_zh(self) -> set[str]:
        """需要做否定识别的中文情绪词（2字词）。"""
        return {t for t in self.emotion_terms if len(t) == 2 and not _EN_WORD_RE.fullmatch(t)}

    def scaffolding_tokens(self, qtype: str) -> set[str]:
        """问题“脚手架词”（只标识问题类型、不是内容）：meaning 类剔除 单词/意思 等。"""
        out: set[str] = set()
        if qtype == "meaning":
            for gid, grp in self._groups.items():
                if gid == "word_meaning":
                    out.update(grp.tokens)
        return out
