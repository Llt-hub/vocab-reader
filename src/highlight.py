"""把目标词在正文里标出来（04 §14.4）。

**纯本地后处理**：不额外请求模型、不多花 token、不多花时间。
判定用的是 checker 同一套候选形式（calculated 也算 calculate），所以"标出来的"与
"覆盖率算命中的"永远是同一批词——不会出现正文里加了粗、统计却说漏了。

两种用法：
- 一次性：`mark(text, words, "ansi")`，用于 --no-stream 或落盘；
- 边生成边标：`StreamHighlighter`，喂增量、吐已经能确定边界的片段（末尾可能是半个单词
  时会留住不吐，等下一块到齐再一起处理）。
"""

from __future__ import annotations

import re

from . import checker, lexicon as _lexicon

# 字母、撇号、连字符构成"词内字符"；别的都算边界
_WORD_CHAR = re.compile(r"[A-Za-z'\u2019\-]")

STYLES = ("ansi", "markdown", "none")
ANSI_ON = "\033[1;33m"   # 粗体 + 黄色
ANSI_OFF = "\033[0m"


def _styled(token: str, style: str) -> str:
    if style == "ansi":
        return f"{ANSI_ON}{token}{ANSI_OFF}"
    if style == "markdown":
        return f"**{token}**"
    return token


def _target_forms(words: list[str], lex: _lexicon.Lexicon | None) -> set[str]:
    forms: set[str] = set()
    for word in words:
        forms |= checker.forms_of(word, lex)
    return forms


def mark(
    text: str,
    words: list[str],
    style: str = "ansi",
    *,
    lexicon: _lexicon.Lexicon | None = None,
) -> str:
    """把正文里出现的目标词（含屈折变化）按 style 标出来。style="none" 原样返回。"""
    if style not in STYLES:
        raise ValueError(f"不认识的 style：{style!r}，只能是 {'、'.join(STYLES)}")
    if style == "none" or not words or not text:
        return text

    targets = _target_forms(words, lexicon)
    if not targets:
        return text

    out: list[str] = []
    pos = 0
    for match in checker._TOKEN.finditer(text):
        token = match.group(0)
        if checker.forms_of(token, lexicon) & targets:
            out.append(text[pos:match.start()])
            out.append(_styled(token, style))
            pos = match.end()
    out.append(text[pos:])
    return "".join(out)


class StreamHighlighter:
    """流式场景下逐块上色。

    只有"完整词"才能判定，所以把末尾那个可能还没写完的词留在缓冲里；
    `finish()` 吐掉剩下的部分。
    """

    def __init__(
        self,
        words: list[str],
        style: str = "ansi",
        *,
        lexicon: _lexicon.Lexicon | None = None,
    ) -> None:
        if style not in STYLES:
            raise ValueError(f"不认识的 style：{style!r}，只能是 {'、'.join(STYLES)}")
        self.style = style
        self.targets = _target_forms(words, lexicon) if style != "none" else set()
        self._lexicon = lexicon
        self._buf = ""

    def feed(self, piece: str) -> str:
        if not piece:
            return ""
        if self.style == "none" or not self.targets:
            return piece
        self._buf += piece
        cut = self._safe_cut(self._buf)
        if cut <= 0:
            return ""
        ready, self._buf = self._buf[:cut], self._buf[cut:]
        return self._highlight(ready)

    def finish(self) -> str:
        if not self._buf:
            return ""
        rest, self._buf = self._buf, ""
        return self._highlight(rest)

    @staticmethod
    def _safe_cut(buf: str) -> int:
        """最后一个"词内字符"之后的位置：那之前的词都写完了。"""
        for i in range(len(buf) - 1, -1, -1):
            if not _WORD_CHAR.match(buf[i]):
                return i + 1
        return 0

    def _highlight(self, chunk: str) -> str:
        out: list[str] = []
        pos = 0
        for match in checker._TOKEN.finditer(chunk):
            token = match.group(0)
            if checker.forms_of(token, self._lexicon) & self.targets:
                out.append(chunk[pos:match.start()])
                out.append(_styled(token, self.style))
                pos = match.end()
        out.append(chunk[pos:])
        return "".join(out)
