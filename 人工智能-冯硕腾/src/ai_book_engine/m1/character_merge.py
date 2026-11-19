"""纯标准库角色归并模块（离线、确定、可回滚）。

替换旧实现“外观单字 Jaccard ≥ 0.72”：
- 旧实现把 appearance 拆成单字集合比 Jaccard，“黑色头发”和“白色头发”共享“色头发”
  三个字，容易把不同角色合并；且完全没有物种、特征件、颜色等结构化信号。
- 新实现把每个角色实例结构化为 species / main_colors / signature_marks /
  gender_or_age / name(aliases)，按权重做相似度；appearance 自由文本只作低权重
  参考，且用 ≥2 字的 token 集合（词元）而非单字集合。

设计要点：
1. species 是硬门槛：双方已知且不同 → 相似度 0，永不合并（狗永远合不成人）。
2. 权重（总和 1.00）：
   name/aliases     0.45 —— 实名精确命中直接判 1.0，≥2 字子串包含判 0.6
   signature_marks  0.25 —— token 集合 Jaccard（红项圈/眼镜/黄色领结）
   main_colors      0.15 —— 归一化基础色（酒红→红、浅黄→黄）重叠比
   gender_or_age    0.08 —— 相同 1.0，已知且不同 0.0，未知剔除分母
   appearance 文本  0.07 —— token 集合 Jaccard，只作低权重参考
3. 两阶段：observe() 在线粗绑定（provisional id）→ finalize() 用并查集做全局
   聚类，把高置信度同角色合并并纠正早期错误；按“首见页、页内序号”重排稳定
   character_id（char_001…）并回填所有引用（pages[].characters 与
   character_image_links）。
4. 模糊区间 [0.55, 0.75)：不自动合并、也不静默当新角色定案，两簇都标记
   review_status=needs_human_review 并记录候选，交给人工裁决。
5. 每次合并/标记/排除都写 merge_log（merged_ids/into/basis/score/reason），
   支持人工检查与回滚（回滚 = 剔除该对观察后重跑，全程确定性）。
6. kind='poster'/'prop'/'background_character' 的对象不当角色：保留在页面
   characters[] 里（契约要求），但 id 用 nonchar_XXX、review_status=
   excluded_not_character，且不进角色册（records）。

输出契约与旧 CharacterRegistry.bind() 一致并向后兼容：页面角色条目仍为
{character_id, name, aliases, visual_instance_id, appearance, action, emotion,
bbox, confidence}，另加 review_status / candidates / 结构化字段（可加性字段，
不影响 contracts.validate_book_state）。
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

# ---------------- 权重常量（口径见模块 docstring） ----------------
NAME_WEIGHT = 0.45
MARKS_WEIGHT = 0.25
COLORS_WEIGHT = 0.15
GENDER_WEIGHT = 0.08
APPEARANCE_WEIGHT = 0.07

AUTO_MERGE_THRESHOLD = 0.75   # ≥ 此值自动合并
REVIEW_BAND_LOW = 0.55        # [0.55, 0.75) 模糊区间：标记人工复核，不自动合并
NAME_EXACT_HIT_SCORE = 1.0    # 实名精确命中直接判同角色
NAME_SUBSTRING_SCORE = 0.6    # ≥2 字实名互相包含

# 占位名：VLM 生成的编号/泛称，不能当“名字证据”。
# 前缀式占位（未命名角色14/角色7/小女孩1/部分露出…）与整词泛称（女孩/小狗/机器人…）分开处理。
PLACEHOLDER_PREFIX_RE = re.compile(
    r"^(未命名|角色\d+|小女孩\d*|小男孩\d*|部分露出|第一人称|剪影|观众|人群|若干|某人)"
)
PLACEHOLDER_EXACT_RE = re.compile(
    r"^(女孩|男孩|男人|女人|女士|先生|人物|小狗|狗|机器人|猫|鸟|儿童|小孩)$"
)
NON_CHARACTER_KINDS = {"poster", "prop", "background_character", "screen_character"}

# 名册 id：VLM 按人工核对名册输出的强约束编号（C01/C02…）。同号必为同一角色，
# 不同号不应自动合并；NEW 或旧的 char_xxx 不匹配，走外观相似度兜底
ROSTER_ID_RE = re.compile(r"^C\d{2,}$")

# 颜色归一化：修饰词剥掉，取基础色（酒红→红、浅黄→黄、红棕→红/棕）
_COLOR_RE = re.compile(r"(深|浅|暗|亮|大|酒|墨|米|天|湖|奶|玫|橘|橙|黄|绿|青|蓝|紫|粉|棕|褐|黑|白|灰|红|金|银|彩)")
_BASE_COLORS = "红橙黄绿青蓝紫粉棕褐黑白灰金银彩"

# 物种推导关键词（结构化字段缺失时从文本猜，猜不到留 None）
SPECIES_HINTS: list[tuple[str, str]] = [
    ("机器人", "机器人"), ("robot", "机器人"),
    ("小狗", "狗"), ("黄狗", "狗"), ("宠物狗", "狗"), ("犬", "狗"), ("dog", "狗"), ("puppy", "狗"),
    ("蝴蝶", "蝴蝶"), ("小鸟", "鸟"), ("猫", "猫"),
    ("带翼人形", "带翼人形角色"), ("羽翼", "带翼人形角色"),
]
PERSON_HINTS = ["女孩", "男孩", "男童", "女童", "男人", "女人", "女士", "先生", "爸爸",
                "妈妈", "儿童", "小孩", "人类", "男孩", "女孩", "小男孩", "小女孩"]

_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[\s，。！？；：、“”‘’（）()《》【】,.!?;:'\"\[\]{}<>/\\|_+=*#@%&$^\-]+")


def _normalize_name(value: Any) -> str:
    return _SPACE_RE.sub("", str(value or "")).lower()


def _zh_tokens(text: str) -> set[str]:
    """自由文本 → ≥2 字 token 集合（bigram + trigram），不用单字集合。"""
    compact = _PUNCT_RE.sub("", str(text or ""))
    tokens: set[str] = set()
    for width in (2, 3):
        for i in range(len(compact) - width + 1):
            tokens.add(compact[i:i + width])
    tokens.discard("")
    return tokens


def _mark_tokens(mark: str) -> set[str]:
    return _zh_tokens(mark)


def _base_colors_from_text(text: str) -> set[str]:
    out: set[str] = set()
    for m in _COLOR_RE.finditer(str(text or "")):
        word = m.group(0)
        bases = [ch for ch in word if ch in _BASE_COLORS]
        out.update(bases)
    return out


def _base_colors(items: list[str] | None) -> set[str]:
    out: set[str] = set()
    for item in items or []:
        out.update(_base_colors_from_text(str(item)))
    return out


def _derive_species(appearance: str, name: str, aliases: list[str]) -> Optional[str]:
    text = " ".join([appearance, name, *aliases]).lower()
    for hint, species in SPECIES_HINTS:
        if hint in text:
            return species
    if any(hint in text for hint in PERSON_HINTS):
        return "人类"
    return None


def _is_placeholder(name: str) -> bool:
    return bool(PLACEHOLDER_PREFIX_RE.match(name) or PLACEHOLDER_EXACT_RE.match(name))


def _real_names(name: Any, aliases: list[Any]) -> list[str]:
    """实名列表：剔除占位名，按“别名优先、去重保序”。"""
    out: list[str] = []
    for value in [*(aliases or []), name]:
        n = _normalize_name(value)
        if n and not _is_placeholder(n) and n not in out:
            out.append(n)
    return out


def name_similarity(names_a: list[str], names_b: list[str]) -> tuple[float, bool]:
    """实名相似度：精确命中 1.0（决定性），≥2 字子串包含 0.6，否则 0。"""
    if not names_a or not names_b:
        return 0.0, False
    if set(names_a) & set(names_b):
        return 1.0, True
    for a in names_a:
        for b in names_b:
            if len(a) >= 2 and len(b) >= 2 and (a in b or b in a):
                return NAME_SUBSTRING_SCORE, False
    return 0.0, False


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _color_ratio(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / max(1, min(len(a), len(b)))


@dataclass
class _Feature:
    """一次观察（一页里一个视觉实例）的结构化特征。"""
    observation_id: str
    page_no: int
    visual_index: int
    kind: str
    name: str
    aliases: list[str]
    real_names: list[str]
    species: Optional[str]
    colors: set[str]
    marks: set[str]
    gender_age: Optional[str]
    app_tokens: set[str]
    appearance: str
    action: str = ""
    emotion: str = ""
    bbox: Any = None
    confidence: float = 0.0
    bound_char: Optional[dict[str, Any]] = None
    roster_id: Optional[str] = None

    @classmethod
    def from_observation(cls, observation: dict[str, Any], page_no: int, visual_index: int) -> "_Feature":
        name = str(observation.get("name") or observation.get("local_name") or "").strip()
        aliases = [str(v).strip() for v in observation.get("aliases") or [] if str(v).strip()]
        appearance = str(observation.get("appearance") or "")
        kind = str(observation.get("kind") or observation.get("context") or "character")
        species = observation.get("species") or _derive_species(appearance, name, aliases)
        raw_colors = observation.get("main_colors")
        colors = _base_colors(raw_colors) if raw_colors else _base_colors_from_text(
            appearance + " " + " ".join(observation.get("signature_marks") or []))
        marks: set[str] = set()
        for mark in observation.get("signature_marks") or []:
            marks.update(_mark_tokens(str(mark)))
        gender_age = observation.get("gender_or_age") or None
        raw_cid = str(observation.get("character_id") or "").strip()
        roster_id = raw_cid if ROSTER_ID_RE.match(raw_cid) else None
        return cls(
            observation_id=f"P{int(page_no):03d}_C{visual_index:02d}",
            page_no=int(page_no),
            visual_index=int(visual_index),
            kind=kind,
            name=name,
            aliases=aliases,
            real_names=_real_names(name, aliases),
            species=species,
            colors=colors,
            marks=marks,
            gender_age=gender_age,
            app_tokens=_zh_tokens(appearance),
            appearance=appearance,
            action=str(observation.get("action") or ""),
            emotion=str(observation.get("emotion") or ""),
            bbox=observation.get("bbox"),
            confidence=float(observation.get("confidence") or 0.0),
            roster_id=roster_id,
        )


@dataclass
class _Cluster:
    cluster_id: str
    first_seen: tuple[int, int]
    members: list[_Feature] = field(default_factory=list)
    names: set[str] = field(default_factory=set)
    aliases: set[str] = field(default_factory=set)
    species: Optional[str] = None
    colors: set[str] = field(default_factory=set)
    marks: set[str] = field(default_factory=set)
    gender: Optional[str] = None
    app_tokens: set[str] = field(default_factory=set)
    review: bool = False
    candidates: list[dict[str, Any]] = field(default_factory=list)
    roster_id: Optional[str] = None

    def add(self, feature: "_Feature") -> None:
        self.members.append(feature)
        self.names.update(feature.real_names)
        self.aliases.update(a for a in feature.aliases if not _is_placeholder(a))
        if not self.species:
            self.species = feature.species
        self.colors.update(feature.colors)
        self.marks.update(feature.marks)
        if not self.gender:
            self.gender = feature.gender_age
        self.app_tokens.update(feature.app_tokens)
        if feature.roster_id:
            self.roster_id = feature.roster_id

    @property
    def real_names(self) -> list[str]:
        return sorted(self.names)


def feature_pair_similarity(a: _Feature, b: _Feature) -> dict[str, Any]:
    """两个特征（观察或簇聚合伪特征）的加权相似度。

    返回 {'score', 'basis', 'components', 'blocked'}。species 双方已知且不同 →
    blocked（score=0）；实名精确命中 → 直接 1.0。
    """
    if a.species and b.species and a.species != b.species:
        return {"score": 0.0, "basis": [], "components": {}, "blocked": "species_mismatch"}

    name_score, name_exact = name_similarity(a.real_names, b.real_names)
    if name_exact:
        return {"score": NAME_EXACT_HIT_SCORE, "basis": ["name_alias"],
                "components": {"name_alias": NAME_EXACT_HIT_SCORE}, "blocked": None}

    comps: dict[str, tuple[float, float]] = {}
    if a.real_names or b.real_names:
        comps["name_alias"] = (NAME_WEIGHT, name_score)
    if a.marks and b.marks:
        comps["signature_marks"] = (MARKS_WEIGHT, _jaccard(a.marks, b.marks))
    elif a.marks or b.marks:
        comps["signature_marks"] = (MARKS_WEIGHT, 0.0)   # 一侧缺特征 → 计 0，防过合并
    if a.colors and b.colors:
        comps["main_colors"] = (COLORS_WEIGHT, _color_ratio(a.colors, b.colors))
    elif a.colors or b.colors:
        comps["main_colors"] = (COLORS_WEIGHT, 0.0)
    if a.gender_age and b.gender_age:
        comps["gender_or_age"] = (GENDER_WEIGHT, 1.0 if a.gender_age == b.gender_age else 0.0)
    if a.app_tokens and b.app_tokens:
        comps["appearance"] = (APPEARANCE_WEIGHT, _jaccard(a.app_tokens, b.app_tokens))

    if not comps:
        return {"score": 0.0, "basis": [], "components": {}, "blocked": None}
    total_w = sum(w for w, _ in comps.values())
    score = sum(w * s for w, s in comps.values()) / total_w
    basis = [k for k, (_, s) in comps.items() if s > 0]
    return {"score": round(score, 4), "basis": basis,
            "components": {k: round(s, 4) for k, (_, s) in comps.items()}, "blocked": None}


def _cluster_feature(cluster: _Cluster) -> _Feature:
    """簇聚合 → 伪特征，复用同一套相似度计算。"""
    return _Feature(
        observation_id="", page_no=0, visual_index=0, kind="character",
        name="", aliases=[], real_names=sorted(cluster.names),
        species=cluster.species, colors=cluster.colors, marks=cluster.marks,
        gender_age=cluster.gender, app_tokens=cluster.app_tokens, appearance="",
    )


def cluster_similarity(cluster: _Cluster, feature: _Feature) -> dict[str, Any]:
    return feature_pair_similarity(_cluster_feature(cluster), feature)


def cluster_pair_similarity(a: _Cluster, b: _Cluster) -> dict[str, Any]:
    return feature_pair_similarity(_cluster_feature(a), _cluster_feature(b))


class CharacterMergeEngine:
    """两阶段角色归并引擎（纯标准库、离线、确定性）。"""

    def __init__(
        self,
        auto_merge_threshold: float = AUTO_MERGE_THRESHOLD,
        review_band_low: float = REVIEW_BAND_LOW,
    ) -> None:
        self.auto_merge = auto_merge_threshold
        self.review_low = review_band_low
        self._clusters: list[_Cluster] = []
        self._nonchar_seq = 0
        self.merge_log: list[dict[str, Any]] = []
        self._excluded: list[dict[str, Any]] = []
        self._fuzzy_pairs: list[tuple[str, str, float, list[str]]] = []

    # ---------------- 阶段一：在线粗绑定 ----------------
    def observe(self, observation: dict[str, Any], page_no: int, visual_index: int) -> dict[str, Any]:
        feature = _Feature.from_observation(observation, page_no, visual_index)

        if feature.kind in NON_CHARACTER_KINDS:
            self._nonchar_seq += 1
            char_id = f"nonchar_{self._nonchar_seq:03d}"
            bound = self._make_bound(feature, char_id, "excluded_not_character")
            self._excluded.append({"character_id": char_id, "observation_id": feature.observation_id,
                                   "kind": feature.kind, "page_no": page_no})
            self.merge_log.append({
                "action": "exclude", "merged_ids": [], "into": None,
                "basis": ["kind"], "score": 0.0, "page_no": page_no,
                "reason": f"kind={feature.kind}，海报/道具/背景元素不当角色",
            })
            return bound

        # 名册强约束：VLM 已按人工核对名册给出 C 编号，同号直接入对应簇，
        # 不依赖外观相似度门槛（特写/部分露出也不会被拆）
        if feature.roster_id:
            target = next((c for c in self._clusters if c.roster_id == feature.roster_id), None)
            if target is not None:
                target.add(feature)
                bound = self._make_bound(feature, target.cluster_id, "auto_pass")
                self.merge_log.append({
                    "action": "merge", "merged_ids": [feature.observation_id],
                    "into": target.cluster_id, "basis": ["roster_id"],
                    "score": NAME_EXACT_HIT_SCORE, "page_no": page_no,
                    "reason": "名册 id 一致，强制归入同一角色",
                })
                return bound
            new_id = f"char_{len(self._clusters) + 1:03d}"
            roster_cluster = _Cluster(new_id, (feature.page_no, feature.visual_index))
            roster_cluster.add(feature)
            self._clusters.append(roster_cluster)
            return self._make_bound(feature, new_id, "auto_pass")

        best: Optional[_Cluster] = None
        best_sim: dict[str, Any] = {"score": 0.0}
        for cluster in self._clusters:
            sim = cluster_similarity(cluster, feature)
            if sim["score"] > best_sim["score"]:
                best, best_sim = cluster, sim
            if sim["score"] >= NAME_EXACT_HIT_SCORE:
                break  # 实名精确命中即定论，无需再比

        if best is not None and best_sim["score"] >= self.auto_merge:
            best.add(feature)
            bound = self._make_bound(feature, best.cluster_id, "auto_pass")
            self.merge_log.append({
                "action": "merge", "merged_ids": [feature.observation_id],
                "into": best.cluster_id, "basis": best_sim["basis"],
                "score": best_sim["score"], "page_no": page_no,
                "reason": "在线粗绑定：与既有角色加权相似度达标",
                "components": best_sim["components"],
            })
            return bound

        if best is not None and self.review_low <= best_sim["score"] < self.auto_merge:
            new_id = f"char_{len(self._clusters) + 1:03d}"
            cluster = _Cluster(new_id, (feature.page_no, feature.visual_index))
            cluster.add(feature)
            cluster.review = True
            cluster.candidates.append({"character_id": best.cluster_id, "score": best_sim["score"]})
            best.review = True
            best.candidates.append({"character_id": new_id, "score": best_sim["score"]})
            self._clusters.append(cluster)
            self._fuzzy_pairs.append((best.cluster_id, new_id, best_sim["score"], best_sim["basis"]))
            bound = self._make_bound(feature, new_id, "needs_human_review",
                                     candidates=[{"character_id": best.cluster_id,
                                                  "score": best_sim["score"]}])
            self.merge_log.append({
                "action": "flag_review", "merged_ids": [], "into": None,
                "basis": best_sim["basis"], "score": best_sim["score"],
                "page_no": page_no,
                "reason": "相似度落在模糊区间，不自动合并，标记人工复核",
                "components": best_sim["components"],
            })
            return bound

        new_id = f"char_{len(self._clusters) + 1:03d}"
        cluster = _Cluster(new_id, (feature.page_no, feature.visual_index))
        cluster.add(feature)
        self._clusters.append(cluster)
        return self._make_bound(feature, new_id, "auto_pass")

    # ---------------- 阶段二：全局聚类 + 稳定 id 回填 ----------------
    def finalize(self) -> dict[str, Any]:
        # 1) 高置信度全局合并（并查集，按分数降序贪心）
        parent = {c.cluster_id: c.cluster_id for c in self._clusters}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> bool:
            ra, rb = find(a), find(b)
            if ra == rb:
                return False
            parent[rb] = ra
            return True

        edges: list[dict[str, Any]] = []
        # 名册强约束兜底：先把同 roster_id 的簇强制并到一起（observe 已基本保证）
        roster_groups: dict[str, list[_Cluster]] = {}
        for c in self._clusters:
            if c.roster_id:
                roster_groups.setdefault(c.roster_id, []).append(c)
        for rid, group in roster_groups.items():
            lead = group[0]
            for other in group[1:]:
                if find(lead.cluster_id) != find(other.cluster_id):
                    union(lead.cluster_id, other.cluster_id)
                    self.merge_log.append({
                        "action": "merge_global", "merged_ids": [other.cluster_id],
                        "into": lead.cluster_id, "basis": ["roster_id"],
                        "score": NAME_EXACT_HIT_SCORE, "page_no": None,
                        "member_observations": [m.observation_id for m in other.members],
                        "reason": "名册 id 一致，全局强制合并",
                    })

        for i in range(len(self._clusters)):
            for j in range(i + 1, len(self._clusters)):
                a, b = self._clusters[i], self._clusters[j]
                # 不同名册 id 不自动合并（即使外观相似），避免误并
                if a.roster_id and b.roster_id and a.roster_id != b.roster_id:
                    continue
                sim = cluster_pair_similarity(a, b)
                if sim["score"] >= self.auto_merge:
                    edges.append((sim["score"], a, b, sim))
        edges.sort(key=lambda e: (-e[0], e[1].first_seen, e[2].first_seen))

        for score, a, b, sim in edges:
            if find(a.cluster_id) != find(b.cluster_id):
                union(a.cluster_id, b.cluster_id)
                self.merge_log.append({
                    "action": "merge_global", "merged_ids": [b.cluster_id], "into": a.cluster_id,
                    "basis": sim["basis"], "score": score,
                    "page_no": None,
                    "member_observations": [m.observation_id for m in b.members],
                    "reason": "全局聚类：全部页处理完后的高置信度合并（纠正早期错误）",
                    "components": sim["components"],
                })

        # 2) 合并后复查模糊区间：未合并的簇对落在 [low, auto) 的互相挂候选
        for i in range(len(self._clusters)):
            for j in range(i + 1, len(self._clusters)):
                a, b = self._clusters[i], self._clusters[j]
                if find(a.cluster_id) == find(b.cluster_id):
                    continue
                # 不同名册 id 不挂候选，避免人工复核噪音
                if a.roster_id and b.roster_id and a.roster_id != b.roster_id:
                    continue
                sim = cluster_pair_similarity(a, b)
                if self.review_low <= sim["score"] < self.auto_merge:
                    a.review = b.review = True
                    a.candidates.append({"character_id": b.cluster_id, "score": sim["score"]})
                    b.candidates.append({"character_id": a.cluster_id, "score": sim["score"]})
                    self.merge_log.append({
                        "action": "flag_review", "merged_ids": [], "into": None,
                        "basis": sim["basis"], "score": sim["score"], "page_no": None,
                        "reason": "全局复查：簇对相似度落在模糊区间，标记人工复核",
                        "components": sim["components"],
                    })

        # 3) 每个并查集根聚成最终簇，按首见顺序重排稳定 id
        groups: dict[str, list[_Cluster]] = {}
        for cluster in self._clusters:
            groups.setdefault(find(cluster.cluster_id), []).append(cluster)
        final_clusters = sorted(groups.values(),
                                key=lambda g: min(c.first_seen for c in g))

        remap: dict[str, str] = {}
        records: list[dict[str, Any]] = []
        for index, group in enumerate(final_clusters, start=1):
            final_id = f"char_{index:03d}"
            for cluster in group:
                remap[cluster.cluster_id] = final_id
            records.append(self._build_record(group, final_id, remap))

        # 4) 回填所有引用（页面角色条目在 observe 时已持引用，直接改 dict）
        for cluster in self._clusters:
            new_id = remap[cluster.cluster_id]
            for member in cluster.members:
                if member.bound_char is not None:
                    member.bound_char["character_id"] = new_id
        for record in records:
            for cand in record.get("candidates", []):
                cand["character_id"] = remap.get(cand["character_id"], cand["character_id"])

        review_items = [
            {"character_id": r["character_id"], "candidates": r["candidates"],
             "canonical_name": r["canonical_name"]}
            for r in records if r["review_status"] == "needs_human_review"
        ]
        return {
            "records": records,
            "remap": remap,
            "merge_log": self.merge_log,
            "review_items": review_items,
            "excluded": self._excluded,
        }

    # ---------------- 工具 ----------------
    def _make_bound(
        self,
        feature: _Feature,
        character_id: str,
        review_status: str,
        candidates: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        bound: dict[str, Any] = {
            "character_id": character_id,
            "name": feature.name or f"未命名角色{len(self._clusters) + 1}",
            "aliases": list(dict.fromkeys(feature.aliases)),
            "visual_instance_id": feature.observation_id,
            "appearance": feature.appearance,
            "action": feature.action,
            "emotion": feature.emotion,
            "bbox": feature.bbox,
            "confidence": feature.confidence,
            "review_status": review_status,
            "species": feature.species,
            "main_colors": sorted(feature.colors),
            "signature_marks": list(feature.marks),
            "gender_or_age": feature.gender_age,
        }
        if candidates:
            bound["candidates"] = candidates
        feature.bound_char = bound
        return bound

    def _build_record(self, group: list[_Cluster], final_id: str, remap: dict[str, str]) -> dict[str, Any]:
        members = [m for c in group for m in c.members]
        first = min(members, key=lambda m: (m.page_no, m.visual_index))
        name_counter = Counter(n for c in group for m in c.members for n in m.real_names)
        canonical = ""
        for name, _ in name_counter.most_common():
            canonical = name
            break
        if not canonical:
            canonical = first.name or f"未命名角色{final_id}"
        pages = sorted({m.page_no for m in members})
        review = any(c.review for c in group)
        candidates: list[dict[str, Any]] = []
        for c in group:
            for cand in c.candidates:
                candidates.append({**cand})
        seen: set[str] = set()
        dedup: list[dict[str, Any]] = []
        for cand in candidates:
            key = cand.get("character_id")
            if key and key not in seen and key != final_id:
                seen.add(key)
                dedup.append({"character_id": remap.get(key, key), "score": cand.get("score")})
        species = next((c.species for c in group if c.species), None)
        gender = next((c.gender for c in group if c.gender), None)
        colors: list[str] = []
        marks: list[str] = []
        for m in members:
            for col in m.colors:
                if col not in colors:
                    colors.append(col)
            for mark in m.marks:
                if mark not in marks:
                    marks.append(mark)
        return {
            "character_id": final_id,
            "canonical_name": canonical,
            "aliases": sorted({a for c in group for a in c.aliases}),
            "appearance": first.appearance,
            "pages": pages,
            "species": species,
            "main_colors": colors,
            "signature_marks": marks,
            "gender_or_age": gender,
            "first_seen": {"page_no": first.page_no, "visual_index": first.visual_index},
            "review_status": "needs_human_review" if review else "auto_pass",
            "candidates": dedup,
        }


def apply_to_book_state(
    book_state: dict[str, Any],
    auto_merge_threshold: float = AUTO_MERGE_THRESHOLD,
    review_band_low: float = REVIEW_BAND_LOW,
) -> dict[str, Any]:
    """对已产出的 m1_book_state 直接做归并回填（后处理入口）。

    不改动契约键，只做三件事：重算 character_id 并回填 pages[].characters 与
    character_image_links；story.characters 换成最终角色册；新增
    story.character_merge = {merge_log, review_items} 供审计。
    """
    engine = CharacterMergeEngine(auto_merge_threshold, review_band_low)
    for page in book_state.get("pages", []):
        page_no = int(page.get("page_no", 0))
        for index, row in enumerate(page.get("characters", []) or [], start=1):
            observation = dict(row) if isinstance(row, dict) else {"name": row}
            bound = engine.observe(observation, page_no, index)
            # 用归并结果整体覆盖页面条目（bound 已含全部契约字段 + 新增归并字段）
            if isinstance(row, dict):
                row.clear()
                row.update(bound)
            else:
                page["characters"][index - 1] = bound
        # 链接按 visual_instance_id 对齐到引擎临时 id（旧 id 可能不是引擎生成的）
        id_by_instance = {str(c["visual_instance_id"]): c["character_id"]
                          for c in page.get("characters", []) or [] if isinstance(c, dict)}
        for link in page.get("character_image_links", []) or []:
            if isinstance(link, dict):
                link["character_id"] = id_by_instance.get(
                    link.get("visual_instance_id"), link.get("character_id"))

    result = engine.finalize()
    remap = result["remap"]
    for page in book_state.get("pages", []):
        for row in page.get("characters", []) or []:
            if isinstance(row, dict):
                row["character_id"] = remap.get(row.get("character_id"), row.get("character_id"))
        for link in page.get("character_image_links", []) or []:
            if isinstance(link, dict):
                link["character_id"] = remap.get(link.get("character_id"), link.get("character_id"))

    story = book_state.setdefault("story", {})
    story["characters"] = result["records"]
    story["character_merge"] = {
        "merge_log": result["merge_log"],
        "review_items": result["review_items"],
    }
    return book_state
