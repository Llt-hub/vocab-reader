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
import os
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from . import paths
from .lexicon import freq_ranks, normalize_token

WORD_BOOKS = {"cet4": "四级词集", "cet6": "六级词集"}
# 四档评分（V0.7.46）。FSRS 需要区分「完全想不起来」和「想起来了但很吃力」，
# 否则同一个词永远只能拿 Again / Good 两个极端，间隔会被拉得过长。
# `known` / `unknown` 沿用 V0.7.40 的原名，旧流水不用迁移。
RESULTS = ("unknown", "hard", "known", "easy")

# 想起来了就算「过了」（出待学池），只是记得牢不牢不同：
# 只有 Again（`unknown`）留在池里等下一批再问。
MASTERED = ("hard", "known", "easy")

# 一批多久之内还能接着背（V0.7.42）。6 小时是按「一口气背完」的常识定的：
# 早上开始、中午临时关掉，回来还能接上；隔夜就不再续，免得第二天打开还停在昨天半批上。
# 不做「跨自然日就算新批次」：跨零点但只过了 20 分钟的情况更常见（睡前打开），按小时算更贴合实际。
BATCH_TTL_HOURS = 6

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
    只要没标过「想起来了」（V0.7.46 的四档里任意一档），这个词就一直留在待学里，漏不掉。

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
        (known if last in MASTERED else pending).append(word)

    rand.shuffle(pending)
    rand.shuffle(known)
    return (pending + known)[: min(n, len(pool))]


class EventLog:
    """一次「认识 / 不认识」一行 jsonl，绝大多数情况下只追加。

    唯一的例外是 `revise()`（V0.7.52）：同一批、同一个词、刚点下去的那一条，
    允许改档位——「点错了档位」这种错误如果不让改，用户只能背着一个错的间隔走到底。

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
        ts: datetime | str | None = None,
    ) -> dict:
        key = normalize_token(word)
        if not key:
            raise ValueError("空词不能记事件")
        if result not in RESULTS:
            raise ValueError(f"result 只能是 {'/'.join(RESULTS)}，收到 {result!r}")
        # ts 允许直接给 ISO 字符串：从浏览器备份回灌时，事件的时间戳本来就是原样存的
        # （V0.7.43），没必要先解析成 datetime 再格式化回去。
        if isinstance(ts, str) and ts.strip():
            stamp = ts.strip()
        else:
            stamp = (ts or datetime.now()).astimezone().isoformat(timespec="seconds")
        row = {
            "word_id": key,
            "batch_id": str(batch_id),
            "event_ts": stamp,
            "result": result,
            "context": context or DEFAULT_CONTEXT,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        return row

    def revise(
        self,
        word: str,
        batch_id: str,
        *,
        result: str,
        ts: datetime | str | None = None,
    ) -> dict | None:
        """改掉这个词在这一批里**最后一条**评分的档位（V0.7.52）。

        只服务一件事：点错了档位（本该「吃力」按成了「忘了」），回上一张重记一次。

        为什么不是追加一条「修正事件」：`schedule` 按事件顺序重放 FSRS，
        追加会让同一个词在一次复习里被算两次，间隔被错误拉长（稳定性二次增长）；
        `batch_stats` 也会把这批从 12 个算成 13 个。所以这里**真的改写那一行**——
        这是 `EventLog` 唯一的例外，而且被两个条件夹住：同一个 `batch_id`、同一个词。

        坏行原样留着（跟 `read_all` 一样不抛错）；写回走临时文件 + `os.replace`，
        中途出错不会留下半截文件。找不到对应行时返回 `None`，调用方改为追加。
        """
        if result not in RESULTS:
            raise ValueError(f"result 只能是 {'/'.join(RESULTS)}，收到 {result!r}")
        key = normalize_token(word)
        if not key or not self.path.exists():
            return None
        lines = self.path.read_text(encoding="utf-8").splitlines()
        target = -1
        for i, line in enumerate(lines):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("word_id") == key and row.get("batch_id") == str(batch_id):
                target = i
        if target < 0:
            return None
        row = json.loads(lines[target].strip())
        row["result"] = result
        if isinstance(ts, str) and ts.strip():
            row["event_ts"] = ts.strip()
        elif ts is not None:
            row["event_ts"] = ts.astimezone().isoformat(timespec="seconds")
        else:
            row["event_ts"] = datetime.now().astimezone().isoformat(timespec="seconds")
        lines[target] = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)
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
        """每个词的已知状态：每档评分各几次、最后一次是什么、什么时候。"""
        stats: dict[str, dict] = {}
        for row in self.read_all():
            word = row["word_id"]
            slot = stats.setdefault(
                word, {**{result: 0 for result in RESULTS}, "last": "", "last_ts": ""}
            )
            slot[row["result"]] = slot.get(row["result"], 0) + 1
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

    def batch_words(self, batch_id: str) -> list[str]:
        """这一批里已经标过结果的词，按标的先后去重（续传时数「已经过到第几个」）。"""
        seen: set[str] = set()
        out: list[str] = []
        for row in self.read_all():
            if row.get("batch_id") != batch_id:
                continue
            word = row["word_id"]
            if word not in seen:
                seen.add(word)
                out.append(word)
        return out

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

    def words_by_day(self, results: tuple[str, ...] = ("unknown",)) -> dict[str, list[str]]:
        """生词本：按「最后一次标成哪种结果」的那一天分组（V0.7.48 / V0.7.49）。

        `results` 是「哪些结果算进这本册子」。默认只有 `unknown`（没想起来）；
        owner 提了「不认识的词不该止于『忘了』——吃力、想起、甚至秒答也可以被当成
        要再过一遍的基准，这个该让用户选」，所以做成参数，由界面上的四档递增单选决定。

        为什么不按「每次标了都列一遍」：同一个词连背三天就在三个日期下各出现一次，
        页面上看着是三个词、勾选时会撞车、「全选当天」也说不清到底选了几遍。
        **一个词只归到最后一次那天**，就只有一个位置，标成掌握也就从清单里消失。

        日期取事件时间戳前 10 位——流水按 +08:00 写（见 `_mark` 与 `schedule`），
        前缀就是本地日期；只看每个词的最后一条，跟 `pending()` 同一个口径。

        返回的日期不排序，词按字母序：调用方要「最近的在前」自己倒着走。
        """
        keep = set(results)
        last: dict[str, dict] = {}
        for row in self.read_all():
            last[row["word_id"]] = row
        out: dict[str, list[str]] = {}
        for word, row in last.items():
            if row["result"] not in keep:
                continue
            day = str(row.get("event_ts", ""))[:10]
            if len(day) != 10:
                continue
            out.setdefault(day, []).append(word)
        return {day: sorted(words) for day, words in out.items()}


class BatchLog:
    """每一批「计划背哪几个词」一行 jsonl（V0.7.42）。

    为什么事件流水不够：事件只记「谁标了什么结果」，不知道「这一批还有哪几个词没轮到」。
    刷新之后要接上原来那一张卡，就必须知道当初的完整词表与顺序，所以批次单独落一份。
    两份日志的职责不重叠：batches 记计划，events 记结果；派生出来的是「第几个」。

    同样只追加、不改写、坏行跳过——运行期日志不该让页面打不开。
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else paths.STUDY_BATCHES_FILE

    def start(
        self,
        batch_id: str,
        words: list[str] | tuple[str, ...],
        *,
        book: str = "",
        ts: datetime | str | None = None,
    ) -> dict:
        cleaned = [normalize_token(w) for w in words]
        cleaned = [w for w in cleaned if w]
        if not cleaned:
            raise ValueError("空批次不能落盘")
        if isinstance(ts, str) and ts.strip():
            started = ts.strip()
        else:
            started = (ts or datetime.now()).astimezone().isoformat(timespec="seconds")
        row = {
            "batch_id": str(batch_id),
            "started_at": started,
            "book": book,
            "words": cleaned,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        return row

    def attach(
        self,
        batch_id: str,
        *,
        record: str | None = None,
        record_words: list[str] | tuple[str, ...] | None = None,
        ts: datetime | str | None = None,
    ) -> dict | None:
        """给某一批补上「生成的是哪一篇」（V0.7.44）。

        为什么要有这一步：批次只把「这一批生成过文章」记在内存里时，刷新或换个会话
        恢复回来就不知道了——结束页的生成按钮还能再点一次，等于悄悄再花一次钱。
        把记录文件名写进批次行，恢复出来的批次就知道自己已经生成过。

        **不另起一行**：一批本来就只有一行，补字段直接重写那一行。一天也就几行，
        重写比「补丁行 + 读时归并」便宜，也不会让 `latest()` 多一套合并逻辑。
        写临时文件再 `os.replace`：中途崩掉也不会留下写了一半的 jsonl。

        找不到这一批（文件被清空、batch_id 对不上）返回 None，不写。
        """
        rows = self.read_all()
        target = None
        for row in rows:
            if str(row.get("batch_id")) == str(batch_id):
                target = row  # 同 id 多行时取最后一行
        if target is None:
            return None
        if record is not None:
            target["record"] = Path(str(record)).name
        if record_words is not None:
            cleaned = [normalize_token(w) for w in record_words]
            target["record_words"] = [w for w in cleaned if w]
        if isinstance(ts, str) and ts.strip():
            target["generated_at"] = ts.strip()
        else:
            target["generated_at"] = (ts or datetime.now()).astimezone().isoformat(
                timespec="seconds"
            )
        self._write_all(rows)
        return target

    def _write_all(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        text = "".join(
            json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows
        )
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.path)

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
            if isinstance(row, dict) and row.get("batch_id") and isinstance(row.get("words"), list):
                rows.append(row)
        return rows

    def latest(self, *, ttl_hours: float = BATCH_TTL_HOURS, now: datetime | None = None) -> dict | None:
        """最近一批；超过 ttl_hours 就当作没有（返回 None，让页面从头开始）。

        解析不了的时间戳一律当作过期：宁可从新开始，也不要让人打开页面看到一批
        来路不明的半截词。
        """
        rows = self.read_all()
        if not rows:
            return None
        row = rows[-1]
        try:
            started = datetime.fromisoformat(str(row.get("started_at")))
        except ValueError:
            return None
        if started.tzinfo is None:
            started = started.astimezone()
        age = (now or datetime.now().astimezone()) - started
        if age.total_seconds() > ttl_hours * 3600:
            return None
        return row
