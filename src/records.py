"""生成记录的读取与检索。

落盘的每篇 markdown 头部就是一份结构化摘要（日期、词表、覆盖率、缺失词、水平），
这里把它解析出来，供界面按日期分组、按单词找回。只读不写，不 import streamlit，
方便离线单测（`tests/step16_records.py`）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# 文件名是 `YYYYMMDD-HHMMSS.md`，标题是 `# YYYY-MM-DD · N 词 · AUTO`
_NAME = re.compile(r"^(\d{8})-(\d{6})$")
_TITLE = re.compile(r"^#\s*(\d{4}-\d{2}-\d{2})\s*·\s*(\d+)\s*词\s*·\s*(\S+)\s*$", re.M)
_FIELD = re.compile(r"^-\s*([^：:\n]+)[：:]\s*(.*)$", re.M)
_COVER = re.compile(r"(\d+(?:\.\d+)?)\s*%")


@dataclass(slots=True)
class RecordMeta:
    """一篇记录的摘要。`text` 留着是为了搜索正文，界面渲染直接用。"""

    path: Path
    date: str
    time: str
    words: list[str] = field(default_factory=list)
    coverage: float = 0.0
    missed: list[str] = field(default_factory=list)
    level: str = ""
    text: str = ""

    @property
    def stem(self) -> str:
        return self.path.stem

    @property
    def day_label(self) -> str:
        return self.date

    def when(self) -> str:
        return f"{self.date} {self.time[:2]}:{self.time[2:4]}"

    def has_word(self, query: str) -> bool:
        q = query.strip().lower()
        return any(q in w.lower() for w in self.words) if q else False

    def has_text(self, query: str) -> bool:
        q = query.strip().lower()
        return bool(q) and q in self.text.lower()


def _split_words(raw: str) -> list[str]:
    return [w.strip() for w in re.split(r"[,，、]", raw) if w.strip()]


def parse(path: Path) -> RecordMeta | None:
    """解析一篇记录；结构不对（没标题、名字不合规）就返回 None，不让界面崩。"""
    m = _NAME.match(path.stem)
    if not m:
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    title = _TITLE.search(text)
    if not title:
        return None

    words: list[str] = []
    missed: list[str] = []
    coverage = 0.0
    for key, value in _FIELD.findall(text):
        key = key.strip()
        if key == "词表":
            words = _split_words(value)
        elif key == "缺失词":
            missed = [] if value.strip() in ("无", "") else _split_words(value)
        elif key == "覆盖率":
            hit = _COVER.search(value)
            if hit:
                coverage = float(hit.group(1)) / 100

    day = m.group(1)
    return RecordMeta(
        path=path,
        date=title.group(1),
        time=m.group(2),
        words=words,
        coverage=coverage,
        missed=missed,
        level=title.group(3).strip(),
        text=text,
    )


def scan(folder: Path) -> list[RecordMeta]:
    """目录下所有记录，新→旧。读不出来的静默跳过。"""
    if not folder.exists():
        return []
    out: list[RecordMeta] = []
    for path in folder.glob("*.md"):
        meta = parse(path)
        if meta is not None:
            out.append(meta)
    out.sort(key=lambda r: (r.date, r.time), reverse=True)
    return out


def search(metas: list[RecordMeta], query: str) -> list[RecordMeta]:
    """按一个词找回：先看词表里有没有，再看正文里出现过（前者优先，结果内保持时间倒序）。"""
    q = query.strip()
    if not q:
        return metas
    in_words = [m for m in metas if m.has_word(q)]
    in_text = [m for m in metas if not m.has_word(q) and m.has_text(q)]
    return in_words + in_text


def group_by_date(metas: list[RecordMeta]) -> list[tuple[str, list[RecordMeta]]]:
    """按日期分组，保持传进来的顺序（scan 已经是新→旧）。"""
    out: list[tuple[str, list[RecordMeta]]] = []
    for meta in metas:
        if out and out[-1][0] == meta.date:
            out[-1][1].append(meta)
        else:
            out.append((meta.date, [meta]))
    return out


def body(text: str) -> str:
    """去掉第一行的 `# 日期 · N 词 · 水平` 标题。

    界面把同样的信息写在折叠标题上了，正文里再来一个一级标题，
    手机上光那行就占半屏。其余（来源/覆盖率/缺失词/正文）原样保留。
    """
    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return "\n".join(lines).strip()


def article(text: str) -> str:
    """只取 `## 正文` 下面那段英文，用来算难度。

    `body()` 会连「词表：abandon, ambiguous, ...」一起留下——那 17 个目标词本身就是
    难度指标的分子（它们多半在 5000 词外），混进分母会让历史页的数字比结果页高，
    同一篇文章在两个地方显示两套数。所以这里切到 `## 正文` 之后再算。
    没有这个标记的旧记录退回 `body()`：宁可数偏，也不要整行不显示。
    """
    mark = re.search(r"^##+ *正文 *$", text, re.MULTILINE)
    if not mark:
        return body(text)
    return text[mark.end():].strip()
