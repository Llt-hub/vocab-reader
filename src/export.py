"""把 Markdown 摊成纯文本（V0.7.57）。

为什么需要它：手机上普遍没有 Markdown 阅读器，`.md` 点开是一屏 `#` 和 `**`，用户会以为
文件坏了；而 `st.download_button` 只能给字节，给不出「用别的 App 打开」这件事。txt 是
唯一一个「微信、备忘录、WPS 都能直接看」的格式，所以导出多给一份。

只做去标记，不改内容——加粗、行内代码、链接都只留文字，HTML 标签与注释删掉。
不 import streamlit，可离线单测（`tests/step25_export.py`）。
"""

from __future__ import annotations

import csv
import io
import re

_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_RULE = re.compile(r"^-{3,}$|^\*{3,}$")
_BULLET = re.compile(r"^\s*[-*+]\s+")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")
_CODE = re.compile(r"`([^`]*)`")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_TAG = re.compile(r"<[^>]+>")
_MANY_BLANK = re.compile(r"\n{3,}")


def plain_text(markdown: str) -> str:
    """Markdown → 纯文本，段落结构保留，标记去掉。

    标题独立成行并前后留空行：txt 里没有字体层级，靠空行分段是唯一不会出错的做法。
    """
    text = _HTML_COMMENT.sub("", markdown)
    out: list[str] = []
    for line in text.splitlines():
        s = line.rstrip()
        if not s.strip():
            out.append("")
            continue
        if _RULE.match(s.strip()):
            out.append("")
            continue
        head = _HEADING.match(s)
        if head:
            out += ["", head.group(2), ""]
            continue
        s = _BULLET.sub("", s)
        s = _BOLD.sub(r"\1", s)
        s = _ITALIC.sub(r"\1", s)
        s = _CODE.sub(r"\1", s)
        s = _LINK.sub(r"\1", s)
        s = _TAG.sub("", s)
        out.append(s)
    joined = _MANY_BLANK.sub("\n\n", "\n".join(out))
    return joined.strip() + "\n"


def with_translation(plain: str, translation: str, gap: int = 6) -> str:
    """正文 + 中间 `gap` 个空行 + 译文（V0.7.60）。

    为什么要在**导出时**拼、而不是生成文章时写进文件：译文是用户后来点出来的，
    一篇没翻译过的文章不该留一块空白；会话里翻好的段落才是「这篇文章现在有的译文」。

    为什么是 6 个空行：这是 owner 定的——手机上一屏大约能显示 15 行中文，
    6 行足够把「正文结束」和「译文开始」分成两个明显不同的屏段，滑一下就知道换语言了，
    又不至于空到以为文件中途断了。

    注意 `gap` 个空行需要 `gap + 1` 个换行符（末尾那个换行结束正文最后一行）。
    没有译文就原样返回正文（只保证结尾一个换行），不会多出 6 行空白。
    """
    body = plain.rstrip("\n")
    piece = (translation or "").strip()
    if not piece:
        return body + "\n"
    return body + "\n" * (gap + 1) + piece + "\n"


def words_csv(words: list[str], rows: list[dict[str, str]]) -> str:
    """词表 → CSV 四列（单词 / 音标 / 词性 / 释义）。

    `rows` 由调用方用 `lexicon.display_rows()` 查好传进来：这个模块不碰词库，
    才能在没有 `data/lexicon` 的环境里单测。

    表头用中文——文件是要发给别人、或者在手机上用 WPS 打开的，
    `phonetic` 这种词看不懂的人比看得懂的多。换行固定 `\\n`：Excel 与 WPS 都认。
    """
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["单词", "音标", "词性", "释义"])
    for word, row in zip(words, rows):
        writer.writerow([
            row.get("词形") or word,
            row.get("音标") or "",
            row.get("词性") or "",
            row.get("中文释义") or "",
        ])
    return buf.getvalue()
