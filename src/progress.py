"""学习进度回看（V0.7.61）：把事件流水摊成「连续几天、本周几个、忘了多少」。

**不新增任何存储**：全部从 `data/study/events.jsonl` 现算。理由和「只复习今天到期的词」
一样——流水里已经有 `word_id / result / event_ts`，再存一份「每日汇总」只会多出一个
可以和时间对不上的真相来源。

口径三条，都是刻意的：

1. **日期取 `event_ts` 前 10 位**。流水按 `+08:00` 写（`EventLog.append` 用本地时区），
   前缀就是本地日期，和 `EventLog.words_by_day` 同一口径。用 `datetime.fromisoformat`
   再转时区也行，但没必要：多一次解析就多一处能出错的地方。
2. **「背了多少」给两个数**：`marks`（标了几次）与 `words`（几个不同的词）。
   只看次数，反复复习同一个词会显得很勤奋；只看词数，复习当天又会显示 0。
   界面上主数字用 `words`，后面跟一句「N 次标记」。
3. **连续天数**（`streak`）从今天往前数；今天还没开始就从昨天数起——早上刚打开
   不应该看到「连续 0 天」，那会让人以为纪录断了。

本模块不碰 FSRS：到期数是 `schedule.due_words()` 的事，调用方算好传进来。
这样 `progress` 保持纯函数、可离线测试。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable

FORGET = "unknown"
"""哪一档算「忘了」。只看这一档，其它三档（吃力/想起/秒答）都算「想起来了」。"""


@dataclass(frozen=True)
class Day:
    """一天的账。`words` 去重、`marks` 不去重。"""

    day: date
    marks: int
    words: int
    forgotten: int

    @property
    def forget_rate(self) -> float:
        return self.forgotten / self.marks if self.marks else 0.0


@dataclass(frozen=True)
class Progress:
    """一份只读快照，给界面直接摆。字段全是算好的，界面不再做二次推导。"""

    today: date
    days: tuple[Day, ...]  # 只有真标过的日子，从早到晚
    today_marks: int
    today_words: int
    week_marks: int
    week_words: int
    week_forgotten: int
    total_marks: int
    total_words: int
    total_forgotten: int
    streak: int

    @property
    def week_forget_rate(self) -> float:
        return self.week_forgotten / self.week_marks if self.week_marks else 0.0

    @property
    def total_forget_rate(self) -> float:
        return self.total_forgotten / self.total_marks if self.total_marks else 0.0

    @property
    def active_days(self) -> int:
        return len(self.days)

    def recent(self, n: int = 7) -> list[Day]:
        """最近 `n` 天，补齐没标的日子（`marks == 0`），从早到晚，末尾是今天。

        补零而不是「跳过空白天」：柱状图的高度差只有落在同一条时间轴上才读得出
        「断了三天」，跳过空白天会把一段空档压成相邻两根柱子，看起来像天天都在背。
        """
        by_day = {item.day: item for item in self.days}
        first = self.today - timedelta(days=n - 1)
        return [
            by_day.get(first + timedelta(days=i)) or Day(first + timedelta(days=i), 0, 0, 0)
            for i in range(n)
        ]


def _day_of(row: dict) -> date | None:
    """事件落在哪一天；坏时间戳返回 None（调用方跳过，绝不让一行脏数据搞崩页面）。"""
    stamp = str(row.get("event_ts") or "").strip()
    if len(stamp) < 10:
        return None
    try:
        return date.fromisoformat(stamp[:10])
    except ValueError:
        return None


def collect(
    events: Iterable[dict],
    *,
    today: date | None = None,
    week_starts_monday: bool = True,
) -> Progress:
    """把整条流水算成一份 `Progress`。

    `today` / `week_starts_monday` 只为测试而存在：线上永远传 `None`（用本地日期、
    周一为一周之始）。ISO 周的周一在中文语境里是「这周刚开始」，比周日的说法自然。
    """
    day = today or datetime.now().astimezone().date()
    week_start = day - timedelta(days=day.weekday()) if week_starts_monday else day - timedelta(days=(day.weekday() + 1) % 7)

    marks: dict[date, int] = {}
    forgotten: dict[date, int] = {}
    words_of: dict[date, set[str]] = {}
    all_words: set[str] = set()
    week_words: set[str] = set()
    total_marks = total_forgotten = week_marks = week_forgotten = 0

    for row in events:
        when = _day_of(row)
        word = str(row.get("word_id") or "")
        result = str(row.get("result") or "")
        if when is None or not word:
            continue
        marks[when] = marks.get(when, 0) + 1
        words_of.setdefault(when, set()).add(word)
        all_words.add(word)
        total_marks += 1
        if result == FORGET:
            forgotten[when] = forgotten.get(when, 0) + 1
            total_forgotten += 1
        if when >= week_start and when <= day:
            week_marks += 1
            week_words.add(word)
            if result == FORGET:
                week_forgotten += 1

    days = tuple(
        Day(d, marks[d], len(words_of.get(d, ())), forgotten.get(d, 0))
        for d in sorted(marks)
    )

    # 连续天数：今天没标就从昨天起算（早上刚打开不该看到 0）
    streak = 0
    cursor = day if day in marks else day - timedelta(days=1)
    while cursor in marks:
        streak += 1
        cursor -= timedelta(days=1)

    return Progress(
        today=day,
        days=days,
        today_marks=marks.get(day, 0),
        today_words=len(words_of.get(day, ())),
        week_marks=week_marks,
        week_words=len(week_words),
        week_forgotten=week_forgotten,
        total_marks=total_marks,
        total_words=len(all_words),
        total_forgotten=total_forgotten,
        streak=streak,
    )


def streak_text(progress: Progress) -> str:
    """连续天数的说法。今天还没开始时说清「从昨天数」，别让人以为断签。"""
    if progress.streak <= 0:
        return "还没开始"
    if progress.today_marks:
        return f"{progress.streak} 天"
    return f"{progress.streak} 天（今天还没背，从昨天数）"
