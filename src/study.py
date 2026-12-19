"""背单词：词池、今日批次、学习事件流水（L1）。

只做三件事，且都只记事实、不做调度：
  1. 词池 —— 内置词书（data/study/cet4.json）+ 用户自己贴的词
  2. 批次 —— 从池里挑 N 个，今天该学的优先，学过的垫底
  3. 事件 —— 每个词一次「认识 / 不认识」，追加进 jsonl

为什么不做间隔调度：`docs/03` §6.3 把复习这件事分了梯度，L1 是「只记事件、
不排复习计划」，L3 的完整 SM-2 / FSRS 明确留到以后。当前这套接口在设计上当
L1 已经闭合：事件落盘之后，换成任何调度算法都只改 pick_batch 一个函数，
数据不用迁移——「谁在什么时候对哪个词按了什么」是调度算法唯一的输入。

为什么批次不按词频从高到低出：四级词集里 COCA 排名最靠前的是
state / might / part / against / system —— 这些词要背四级的人多半早就认识，
第一屏就给这些，等于告诉用户「这产品不认识我」。所以默认随机，
按词频排只作为可选项（order_by_frequency）。
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from . import paths
from .lexicon import freq_ranks, normalize_token

WORD_BOOKS = {"cet4": "四级词集", "cet6": "六级词集"}
RESULTS = ("known", "unknown")

DEFAULT_CONTEXT = "study"


@dataclass(frozen=True)
class Wordbook:
    """一本词书。只有词名，释义与排名都现查——避免两份真相。"""

    key: str
    label: str
    words: tuple[str, ...]
    tagged: int
    excluded: dict[str, int]
    note: str
    source: str

    def __len__(self) -> int:
        return len(self.words)

    @property
    def count(self) -> int:
        return len(self.words)


def load_wordbook(key: str = "cet4", path: Path | None = None) -> Wordbook | None:
    """读一本词书；文件缺失或读坏都返回 None（降级为「没有内置词书」而不是报错）。"""
    target = Path(path) if path is not None else paths.STUDY_DIR / f"{key}.json"
    if not target.exists():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    words = tuple(str(w).strip().lower() for w in raw.get("words", []) if str(w).strip())
    if not words:
        return None
    return Wordbook(
        key=str(raw.get("book") or key),
        label=str(raw.get("label") or WORD_BOOKS.get(key, key)),
        words=words,
        tagged=int(raw.get("tagged") or len(words)),
        excluded=dict(raw.get("excluded") or {}),
        note=str(raw.get("note") or ""),
        source=str(raw.get("source") or ""),
    )


def pool_from_sources(
    book_words: tuple[str, ...] | list[str],
    extra_words: tuple[str, ...] | list[str] = (),
    *,
    limit: int | None = None,
) -> list[str]:
    """内置词书 + 用户自己贴的词 → 一个去重保序的池子。

    用户贴的词排在词书后面：这些是「我这次要用的」，不该被词书挤到看不见。
    归一化只做小写与去首尾非字母，不动连字符（up-to-date 是一个词）。
    """
    seen: set[str] = set()
    out: list[str] = []
    for word in list(book_words) + list(extra_words):
        key = normalize_token(word)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
        if limit is not None and len(out) >= limit:
            break
    return out


def order_by_frequency(pool: list[str], ranks: dict[str, int] | None = None) -> list[str]:
    """按 COCA 排名从常用到冷门排（可选项，不是默认）。

    没有排名的词（连字符词、词典外的词）排在有排名的后面，且保持原有相对顺序。
    """
    table = ranks if ranks is not None else (freq_ranks() or {})
    return sorted(pool, key=lambda w: (table.get(w, 10 ** 9), pool.index(w)))


def new_batch_id(now: datetime | None = None) -> str:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid4().hex[:4]}"


def pick_batch(
    pool: list[str],
    n: int,
    *,
    summary: dict[str, dict] | None = None,
    rng: random.Random | None = None,
) -> list[str]:
    """从池里挑 n 个词：待学的优先，已认识的垫底。

    「待学」= 从没出现过 + 上次标了「不认识」。两者混在一起随机，
    不是把不认识的排前面——否则四个难词会连着几天占满整批，反而更烦。
    只要没标「认识」，这个词就一直留在待学里，漏不掉。

    summary 是 `EventLog.summarize()` 的结果；传 None 当作全部没学过。
    """
    if n <= 0 or not pool:
        return []
    rand = rng or random.Random()
    stats = summary or {}

    pending: list[str] = []
    known: list[str] = []
    for word in pool:
        last = (stats.get(word) or {}).get("last")
        (known if last == "known" else pending).append(word)

    rand.shuffle(pending)
    rand.shuffle(known)
    return (pending + known)[: min(n, len(pool))]


class EventLog:
    """一次「认识 / 不认识」一行 jsonl，只追加，不改写。

    字段照 `docs/03` §6.5：word_id / batch_id / event_ts / result / context。
    context 留给以后分来源（study / screenshot / paste），当前一律 study。
    坏行一律跳过而不是抛错：这是运行期日志，一行写坏了不该让历史整页打不开。
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else paths.STUDY_EVENTS_FILE

    def append(
        self,
        word: str,
        batch_id: str,
        *,
        result: str,
        context: str = DEFAULT_CONTEXT,
        ts: datetime | None = None,
    ) -> dict:
        key = normalize_token(word)
        if not key:
            raise ValueError("空词不能记事件")
        if result not in RESULTS:
            raise ValueError(f"result 只能是 {'/'.join(RESULTS)}，收到 {result!r}")
        row = {
            "word_id": key,
            "batch_id": str(batch_id),
            "event_ts": (ts or datetime.now()).astimezone().isoformat(timespec="seconds"),
            "result": result,
            "context": context or DEFAULT_CONTEXT,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        return row

    def read_all(self) -> list[dict]:
        if not self.path.exists():
            return []
        rows: list[dict] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("word_id") and row.get("result") in RESULTS:
                rows.append(row)
        return rows

    def summarize(self) -> dict[str, dict]:
        """每个词的已知状态：认识几次、不认识几次、最后一次是什么、什么时候。"""
        stats: dict[str, dict] = {}
        for row in self.read_all():
            word = row["word_id"]
            slot = stats.setdefault(word, {"known": 0, "unknown": 0, "last": "", "last_ts": ""})
            slot[row["result"]] += 1
            slot["last"] = row["result"]
            slot["last_ts"] = row.get("event_ts", "")
        return stats

    def batch_stats(self, batch_id: str) -> dict[str, int]:
        """一批的结果计数，给「这批 12 个，4 个还不认识」那行字用。"""
        counts = {result: 0 for result in RESULTS}
        for row in self.read_all():
            if row.get("batch_id") == batch_id:
                counts[row["result"]] = counts.get(row["result"], 0) + 1
        return {"total": sum(counts.values()), **counts}

    def pending(self, limit: int | None = None) -> list[str]:
        """还没掌握的词：最新一次是「不认识」，之后没再标「认识」。

        口径是**累计、跨批次**的（V0.7.41）：第一轮标 4 个、第二轮标 5 个，
        这里给的是两轮合起来去重后的那批词，而不是各自算各自的。
        理由很直白——「生词攒够一批再生成」这件事天然跨批次，
        每批只拿本批的 4 个，永远凑不到能撑起一篇文章的两三成覆盖率。

        排序按「最后一次碰到的时间」从早到晚：超过上限时先取最久没碰的，
        顺手做了一个最朴素的「先复习最老的」，不需要另存字段。
        """
        last: dict[str, tuple[str, str]] = {}
        for row in self.read_all():
            last[row["word_id"]] = (row["result"], str(row.get("event_ts", "")))
        stuck = sorted((ts, word) for word, (result, ts) in last.items() if result == "unknown")
        words = [word for _, word in stuck]
        return words[:limit] if limit else words
