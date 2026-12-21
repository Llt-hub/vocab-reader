"""阶段 26（学习进度回看）验收：连续天数 / 本周口径 / 忘了率 / 补零 / 脏数据。

纯离线：不联网、不动 data/study。对应 docs/06 §2.77。
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import progress  # noqa: E402


def ev(day, word="alpha", result="known"):
    """一条流水：日期 + 词 + 档位。时间固定 10:00（本地 +08:00）。"""
    return {
        "word_id": word,
        "batch_id": "b1",
        "event_ts": f"{day}T10:00:00+08:00",
        "result": result,
        "context": "study",
    }


TODAY = date(2026, 12, 21)  # 周一


print("1) 空流水 / 脏数据都不抛错")
p = progress.collect([], today=TODAY)
assert (p.today_marks, p.total_marks, p.streak, p.active_days) == (0, 0, 0, 0), p
assert p.recent(7)[-1].day == TODAY and len(p.recent(7)) == 7
bad = [
    {"word_id": "alpha", "result": "known"},                      # 没有时间戳
    {"word_id": "beta", "result": "known", "event_ts": "坏时间"},   # 解析不了
    {"word_id": "", "result": "known", "event_ts": "2026-12-21T10:00:00+08:00"},  # 没有词
    ev(TODAY, "gamma"),
]
p = progress.collect(bad, today=TODAY)
assert p.total_marks == 1 and p.total_words == 1, p
print("  [ok] 只有一条有效事件被算进去")

print("2) 同一天标三次同一个词：次数 3、词数 1")
rows = [ev(TODAY, "alpha") for _ in range(3)]
p = progress.collect(rows, today=TODAY)
assert (p.today_marks, p.today_words) == (3, 1), p
assert p.days[0].marks == 3 and p.days[0].words == 1
print("  [ok] 次数与词数分开记")

print("3) 连续天数：今天有记录就从今天数")
rows = [ev(TODAY - timedelta(days=i), f"w{i}") for i in range(3)]
p = progress.collect(rows, today=TODAY)
assert p.streak == 3, p.streak
assert progress.streak_text(p) == "3 天"
print("  [ok] 连续 3 天")

print("4) 今天还没背：从昨天数，且文案要说清")
rows = [ev(TODAY - timedelta(days=i), f"w{i}") for i in (1, 2)]
p = progress.collect(rows, today=TODAY)
assert p.streak == 2 and p.today_marks == 0
assert "从昨天数" in progress.streak_text(p), progress.streak_text(p)
print("  [ok]", progress.streak_text(p))

print("5) 断档就停在断的地方，不把空白天算进连续")
rows = [ev(TODAY, "w1"), ev(TODAY - timedelta(days=2), "w2"), ev(TODAY - timedelta(days=3), "w3")]
p = progress.collect(rows, today=TODAY)
assert p.streak == 1, p.streak
print("  [ok] 昨天缺一天，连续回到 1")

print("6) 本周口径：周一起算，跨天同一个词只算一个")
rows = [
    ev(TODAY, "same"),                      # 本周一
    ev(TODAY - timedelta(days=7), "same"),  # 上周一，不该进本周
    ev(TODAY - timedelta(days=6), "old"),   # 上周二
    ev(TODAY - timedelta(days=1), "same"),  # 昨天 = 上周日（TODAY 是周一）
]
p = progress.collect(rows, today=TODAY)
assert p.week_marks == 1, p.week_marks      # 只有 TODAY 那条在本周
assert p.week_words == 1
assert p.total_marks == 4 and p.total_words == 2, (p.total_marks, p.total_words)
print("  [ok] 本周 1 次 / 累计 4 次；同一词跨天只算一个")

print("7) 忘了率：只认 unknown 一档，吃力不算忘")
rows = [ev(TODAY, "a", "unknown"), ev(TODAY, "b", "hard"), ev(TODAY, "c", "known"), ev(TODAY, "d", "easy")]
p = progress.collect(rows, today=TODAY)
assert p.week_forgotten == 1 and p.week_marks == 4
assert abs(p.week_forget_rate - 0.25) < 1e-9, p.week_forget_rate
assert p.total_forget_rate == p.week_forget_rate
print("  [ok] 4 次里 1 次「忘了」= 25%")

print("8) recent(7) 补零：长度恒定、末尾是今天、空白天 marks 为 0")
rows = [ev(TODAY, "a"), ev(TODAY - timedelta(days=3), "b")]
p = progress.collect(rows, today=TODAY)
week = p.recent(7)
assert len(week) == 7
assert [d.day for d in week] == [TODAY - timedelta(days=6 - i) for i in range(7)]
assert week[-1].marks == 1 and week[3].marks == 1
assert [d.marks for d in week].count(0) == 5, [d.marks for d in week]
print("  [ok] 7 天里有 5 天是 0，时间轴没被压缩")

print("\n全部通过")
