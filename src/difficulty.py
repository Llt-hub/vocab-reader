"""难度画像：一篇文章的词落在哪一档（`04` §14.2 的词汇层）。

纯本地、零 token、可单测：分词复用 `checker.tokenize`，词形归一复用 `checker.forms_of`，
考试标签来自 `lexicon.exam_tags()`（`data/lexicon/tags.json`）。

**四个桶，一个都不能合并**（这是本模块最重要的一句话）：

| 桶 | 含义 |
|---|---|
| `cet4` | 任一形态落在四级词表里（**四级优先**：四级词就是最容易那一档） |
| `cet6` | 不在四级、但在六级词表里 |
| `untagged` | 在词库里，但 ECDICT 没给考试标签 |
| `unknown` | 词库里根本没有（专名、错拼、超纲词都落这里） |

为什么 `untagged` 必须单列：词库 58,185 词里只有 5,802 个带四六级标签（10%），
43,255 个（74.3%）ECDICT 本来就没标。把 `untagged` 并进「超纲」会让每篇文章的超纲率虚高到六七成，
并进「四级」又会把生僻词算成简单词——两头都是错话。

口径约定：

- **分母是全部 token**（含 `the` / `of` 这类功能词），不做停用词过滤。
  换一份停用词表就换一个数，这种指标不该有这种自由度。
- 比率只做**同口径比较**（同一套词库、同一套标签），不与其他产品/真题的分数直接对齐；
  `unknown_ratio` 是唯一可以跨文本看绝对量的那个（它问的是「这个词库里没有」）。
- 平均句长只是把文本自带的信息写出来，**不作判据、不回流生成**（`04` §14.3）。
- **词频是绝对刻度，考试标签只是解释层**（2026-12-19 加）。四六级标签只覆盖 25.7% 的词，
  而词频排名覆盖 97.9%，所以「这篇有多难」用词频说；四六级占比用来解释「对备考的人意味着什么」。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

from . import checker
from . import lexicon as _lexicon

LEVELS = ("cet4", "cet6", "untagged", "unknown")
LEVEL_LABELS = {
    "cet4": "四级",
    "cet6": "六级（不含四级）",
    "untagged": "在词库但无考试标签",
    "unknown": "词库未收录（专名/错拼/超纲）",
}

# 词频分档用 COCA 排名（`data/lexicon/freq.json`，ECDICT 的 frq 列）。
# 5000 这条线不是拍的：COCA 前 5000 词大致覆盖日常/报刊文本的九成以上词次，
# 而四六级阅读的生词基本从 5000 往后开始。
BANDS = ("top2000", "top5000", "top10000", "rare", "norank")
BAND_LABELS = {
    "top2000": "最常用 2000 词",
    "top5000": "2001–5000",
    "top10000": "5001–10000",
    "rare": ">10000",
    "norank": "无词频（词库未收录或没有排名）",
}
BAND_EDGES = (("top2000", 2000), ("top5000", 5000), ("top10000", 10000))


def band_of(rank: int | None) -> str:
    if not rank:
        return "norank"
    for name, edge in BAND_EDGES:
        if rank <= edge:
            return name
    return "rare"



@dataclass
class Difficulty:
    tokens: int
    unique_tokens: int
    sentences: int
    counts: dict[str, int]
    ratios: dict[str, float]
    avg_sentence_len: float
    avg_token_len: float
    unknown_sample: list[str] = field(default_factory=list)
    tagged_words: int = 0
    lexicon_available: bool = True
    tags_available: bool = True
    note: str = ""
    # 词频维度（绝对刻度）：按 token 计数的分档、以及有排名的 token 的排名中位数
    freq_counts: dict[str, int] = field(default_factory=lambda: {band: 0 for band in BANDS})
    freq_ratios: dict[str, float] = field(default_factory=lambda: {band: 0.0 for band in BANDS})
    freq_median_rank: float | None = None
    freq_available: bool = False

    @property
    def easy_ratio(self) -> float:
        """最常用 5000 词以内的 token 占比。没有词频索引时返回 0（不是「都不简单」）。"""
        if not self.tokens or not self.freq_available:
            return 0.0
        return (self.freq_counts.get("top2000", 0) + self.freq_counts.get("top5000", 0)) / self.tokens

    @property
    def hard_ratio(self) -> float:
        """5000 词以外的 token 占比——界面上报的就是这个（「读这篇，平均每 8 个词遇到 1 个 5000 词以外的词」）。

        为什么报「外」不报「内」：真跑的文章在 7.9%–15.9% 之间（11 篇），示例 3.0%–4.7%；
        报「内」是 84%–97%，区间被挤在右上角，看不出差别。报「外」这一条才横向可比。
        """
        if not self.tokens or not self.freq_available:
            return 0.0
        return 1.0 - self.easy_ratio

    def to_dict(self) -> dict:
        return {
            "tokens": self.tokens,
            "unique_tokens": self.unique_tokens,
            "sentences": self.sentences,
            "counts": dict(self.counts),
            "ratios": dict(self.ratios),
            "avg_sentence_len": round(self.avg_sentence_len, 2),
            "avg_token_len": round(self.avg_token_len, 2),
            "unknown_sample": list(self.unknown_sample),
            "tagged_words": self.tagged_words,
            "lexicon_available": self.lexicon_available,
            "tags_available": self.tags_available,
            "note": self.note,
            "freq_counts": dict(self.freq_counts),
            "freq_ratios": {k: round(v, 4) for k, v in self.freq_ratios.items()},
            "freq_median_rank": (round(self.freq_median_rank, 1) if self.freq_median_rank else None),
            "freq_available": self.freq_available,
        }

    def one_line(self) -> str:
        """一行摘要，给日志和 `06` 的表格用。"""
        if not self.tokens:
            return "空文本"
        parts = [
            f"{LEVEL_LABELS[key].split('（')[0]} {self.ratios[key]:.1%}"
            for key in ("cet4", "cet6", "untagged", "unknown")
        ]
        line = f"{self.tokens} 词 / {self.sentences} 句 · " + " · ".join(parts)
        if self.freq_available:
            line += f" · 5000词外 {self.hard_ratio:.1%}"
        return line


def classify_token(token: str, lex: _lexicon.Lexicon | None, tags: dict[str, frozenset[str]]) -> str:
    """一个 token 归到哪个桶。顺序即优先级：cet4 → cet6 → 在词库 → 未收录。"""
    forms = checker.forms_of(token, lex)
    if not forms:
        return "unknown"
    lowered = {form.lower() for form in forms}
    if lowered & tags.get("cet4", frozenset()):
        return "cet4"
    if lowered & tags.get("cet6", frozenset()):
        return "cet6"
    if lex is not None and lex.available and any(lex.get(form) for form in forms):
        return "untagged"
    return "unknown"


def token_rank(token: str, lex: _lexicon.Lexicon | None, ranks: dict[str, int] | None) -> int | None:
    """一个 token 的词频排名。多形态取最常用那个（`abandoned` → `abandon`）。"""
    if not ranks:
        return None
    best: int | None = None
    for form in checker.forms_of(token, lex):
        rank = ranks.get(form.lower())
        if rank and (best is None or rank < best):
            best = rank
    return best


def profile(
    text: str,
    *,
    lex: _lexicon.Lexicon | None = None,
    tags: dict[str, frozenset[str]] | None = None,
    ranks: dict[str, int] | None = None,
    unknown_sample: int = 8,
) -> Difficulty:
    """算一篇的难度画像。

    `tags=None` 时按需加载 `data/lexicon/tags.json`；文件不存在就退化成
    「只有 `untagged` / `unknown` 两桶」，并在 `note` 里说明——不抛异常，
    也不假装算出了四六级占比。`ranks` 同理（`freq.json`），缺了就只少一维，
    词频维度标成 `freq_available=False`。
    """
    if tags is None:
        tags = _lexicon.exam_tags()
    if ranks is None:
        ranks = _lexicon.freq_ranks()
    # 空 dict 与「没有索引」等价：有对象没数据 ≠ 算出了 0%
    available = bool(tags)
    freq_available = bool(ranks)

    tokens = checker.tokenize(text)
    sentences = checker.count_sentences(text)

    if not available:
        counts = {"cet4": 0, "cet6": 0, "untagged": 0, "unknown": 0}
        for token in tokens:
            forms = checker.forms_of(token, lex)
            known = lex is not None and lex.available and any(lex.get(form) for form in forms)
            counts["untagged" if known else "unknown"] += 1
        note = "没有 tags.json，只有「在词库/未收录」两桶，四六级占比算不出"
        tagged_words = 0
    else:
        counts = {key: 0 for key in LEVELS}
        for token in tokens:
            counts[classify_token(token, lex, tags)] += 1
        note = ""
        tagged_words = len(tags.get("cet4", ())) + len(tags.get("cet6", ()))

    total = len(tokens)
    ratios = {key: (counts[key] / total if total else 0.0) for key in LEVELS}

    freq: dict[str, int] = {}
    if tokens and counts["unknown"]:
        for token in tokens:
            if classify_token(token, lex, tags if available else {}) == "unknown":
                key = token.lower()
                freq[key] = freq.get(key, 0) + 1
    sample = [word for word, _ in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:unknown_sample]]

    # 词频维度：分母同样是全部 token，没有排名的进 norank（不塞进 rare，否则等于把「不认识」当「很难」）
    band_counts = {band: 0 for band in BANDS}
    ranked: list[int] = []
    for token in tokens:
        rank = token_rank(token, lex, ranks)
        band_counts[band_of(rank)] += 1
        if rank:
            ranked.append(rank)
    band_ratios = {band: (band_counts[band] / total if total else 0.0) for band in BANDS}

    return Difficulty(
        tokens=total,
        unique_tokens=len({token.lower() for token in tokens}),
        sentences=sentences,
        counts=counts,
        ratios=ratios,
        avg_sentence_len=(total / sentences if sentences else 0.0),
        avg_token_len=(sum(len(token) for token in tokens) / total if total else 0.0),
        unknown_sample=sample,
        tagged_words=tagged_words,
        lexicon_available=bool(lex is not None and lex.available),
        tags_available=available,
        note=note,
        freq_counts=band_counts,
        freq_ratios=band_ratios,
        freq_median_rank=(float(median(ranked)) if ranked else None),
        freq_available=freq_available,
    )
