"""把用户粘进来的一段笔记，解析成词表（03 §4.2、04 §5）。

真实的输入长得像这样：

    1. abandon 放弃
    2) ABANDON
    abandon（放弃）
    abandon - v. 放弃
    give up 放弃
    naive、lasting; genuine

规则很简单，但**丢掉的东西必须能被说出来**：每条被丢的行/词都带原因和行号，
不做静默过滤。宁可让用户看到"这一行我当成词组放弃了"，也不要悄悄少给几个词——
少给的词不会进 prompt，最后只会表现为"覆盖率挺好，但我要的词没出现"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .lexicon import normalize_token

# 英文词形：以字母开头，可含撇号与连字符（don't / well-known）
_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019\-]*")
# 行号前缀：1. / 1) / 1、/ (1) / （1） / [1]
_INDEX = re.compile(r"^\s*(?:[\(（\[]\s*\d+\s*[\)）\]]|\d+\s*[\.\)、．:])\s*")
_INLINE_INDEX = re.compile(r"\d+\s*[\.\)、．]\s*")
_SEPARATORS = re.compile(r"[,，、;；\t]+")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_MAX_LEN = 45

# 词性标注，出现在释义里不该被当成目标词（v. n. adj. ...）
_POS = {
    "v", "vt", "vi", "n", "adj", "adv", "prep", "conj", "pron", "num",
    "art", "aux", "phr", "abbr", "pl", "sing", "abbr.",
}


@dataclass(slots=True)
class Dropped:
    raw: str
    reason: str
    line: int

    def describe(self) -> str:
        return f"第 {self.line} 行「{self.raw}」：{self.reason}"


def _is_word(token: str) -> tuple[bool, str]:
    """返回 (能不能当目标词, 不能的原因)。"""
    if len(token) > _MAX_LEN:
        return False, f"太长（超过 {_MAX_LEN} 个字符），像句子不像单词"
    if not _WORD.fullmatch(token):
        return False, "不是英文单词"
    if not re.search(r"[A-Za-z]", token):
        return False, "不是英文单词"
    return True, ""


def parse_pasted(text: str) -> tuple[list[str], list[Dropped]]:
    """解析粘贴文本，返回 (词表, 被丢掉的条目)。词表保序去重。"""
    words: list[str] = []
    dropped: list[Dropped] = []
    seen: set[str] = set()

    for lineno, raw_line in enumerate((text or "").splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        body = _INDEX.sub("", line)
        # 行内的序号（"abandon 2. lasting"）也去掉，只是排版噪音
        body = _INLINE_INDEX.sub(" ", body)

        # 逗号/顿号/分号分隔，通常一行里塞好几个词
        for segment in (s.strip() for s in _SEPARATORS.split(body)):
            if not segment:
                continue
            tokens = _WORD.findall(segment)
            # 去掉词性标记：它们是释义的一部分，不是用户要背的词
            candidates = [t for t in tokens if normalize_token(t) not in _POS]

            if not candidates:
                if _CJK.search(segment):
                    dropped.append(Dropped(segment, "只有中文，没有英文单词", lineno))
                else:
                    dropped.append(Dropped(segment, "没解析出英文单词", lineno))
                continue

            if len(candidates) > 1:
                # 同一段里出现两个以上英文词，多半是词组（give up / take off）。
                # 词组暂不支持：checker 与 prompt 都按单词工作，硬塞会变成永远命中不了的词。
                dropped.append(
                    Dropped(segment, f"像词组（{' '.join(candidates)}），暂只支持单个单词", lineno)
                )
                continue

            ok, why = _is_word(candidates[0])
            if not ok:
                dropped.append(Dropped(segment, why, lineno))
                continue

            word = normalize_token(candidates[0])
            if not word:
                dropped.append(Dropped(segment, "清洗后为空", lineno))
                continue
            if word in seen:
                dropped.append(Dropped(segment, f"重复（前面已收过 {word}）", lineno))
                continue
            seen.add(word)
            words.append(word)

    return words, dropped


def describe_dropped(dropped: list[Dropped], limit: int = 8) -> str:
    """把丢弃清单压成一段能直接打印的话；太多时只列前 limit 条。"""
    if not dropped:
        return ""
    head = [d.describe() for d in dropped[:limit]]
    more = f"（另有 {len(dropped) - limit} 条未列出）" if len(dropped) > limit else ""
    return "；".join(head) + more
