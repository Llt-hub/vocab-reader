"""覆盖率校验：只能证明「某个词形出现过」，不能证明词义用对（04 §8.3）。

不 import llm，不读词库也能跑——匹配用规则法候选，词库可用时额外并入 lemma。
"""

from __future__ import annotations

import re

from . import lexicon as _lexicon
from .models import CoverageReport, VocabPack

_TOKEN = re.compile(r"[A-Za-z]+(?:['\u2019\-][A-Za-z]+)*")
_SENTENCE_BREAK = re.compile(r"[.!?]+")


def tokenize(text: str) -> list[str]:
    """保留连字符与撇号（well-known / don't），其余按非字母切开。"""
    return [m.group(0) for m in _TOKEN.finditer(text or "")]


def count_sentences(text: str) -> int:
    return len([seg for seg in _SENTENCE_BREAK.split(text or "") if seg.strip()])


def _forms(word: str, lexicon: _lexicon.Lexicon | None) -> set[str]:
    forms = _lexicon.candidate_forms(word)
    if lexicon is not None and lexicon.available:
        lemma = lexicon.lemma(word)
        if lemma:
            forms.add(lemma)
    return forms


def forms_of(word: str, lexicon: _lexicon.Lexicon | None = None) -> set[str]:
    """某个词的等价形式集合。highlight 要用同一套判定，避免"标出来的"与"算命中"不一致。"""
    return _forms(word, lexicon)


def coverage(article: str, pack: VocabPack, lexicon: _lexicon.Lexicon | None = None) -> CoverageReport:
    """按「目标词 ≥ 一个等价形式出现即算命中」统计覆盖率。

    lexicon 传 None 时只走规则法：精度略低，但不依赖任何词库数据与 nltk 下载。
    """
    tokens = tokenize(article)
    token_forms = [_forms(t, lexicon) for t in tokens]
    seen: set[str] = set()
    for forms in token_forms:
        seen |= forms

    hit: list[str] = []
    miss: list[str] = []
    forms_found: dict[str, list[str]] = {}

    for word in pack.words:
        want = _forms(word, lexicon)
        if not want:
            continue
        if want & seen:
            hit.append(word)
            forms_found[word] = sorted({
                tokens[i].lower()
                for i, forms in enumerate(token_forms)
                if forms & want
            })
        else:
            miss.append(word)

    total = len(hit) + len(miss)
    return CoverageReport(
        hit=hit,
        miss=miss,
        rate=(len(hit) / total) if total else 0.0,
        detail={
            "tokens": len(tokens),
            "sentences": count_sentences(article),
            "forms": forms_found,
        },
    )
