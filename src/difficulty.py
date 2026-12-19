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
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import checker
from . import lexicon as _lexicon

LEVELS = ("cet4", "cet6", "untagged", "unknown")
LEVEL_LABELS = {
    "cet4": "四级",
    "cet6": "六级（不含四级）",
    "untagged": "在词库但无考试标签",
    "unknown": "词库未收录（专名/错拼/超纲）",
}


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
        }

    def one_line(self) -> str:
        """一行摘要，给日志和 `06` 的表格用。"""
        if not self.tokens:
            return "空文本"
        parts = [
            f"{LEVEL_LABELS[key].split('（')[0]} {self.ratios[key]:.1%}"
            for key in ("cet4", "cet6", "untagged", "unknown")
        ]
        return f"{self.tokens} 词 / {self.sentences} 句 · " + " · ".join(parts)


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


def profile(
    text: str,
    *,
    lex: _lexicon.Lexicon | None = None,
    tags: dict[str, frozenset[str]] | None = None,
    unknown_sample: int = 8,
) -> Difficulty:
    """算一篇的难度画像。

    `tags=None` 时按需加载 `data/lexicon/tags.json`；文件不存在就退化成
    「只有 `untagged` / `unknown` 两桶」，并在 `note` 里说明——不抛异常，
    也不假装算出了四六级占比。
    """
    if tags is None:
        tags = _lexicon.exam_tags()
    # 空 dict 与「没有索引」等价：有对象没数据 ≠ 算出了 0%
    available = bool(tags)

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
    )
