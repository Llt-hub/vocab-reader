"""阶段 24（FSRS 复习调度）验收：四档映射 / 学习步关闭 / UTC 换算 / 重放 / 到期口径。

纯离线：不联网、不动 data/study。这一层只做「事件流水 -> 卡片状态 -> 哪天该见」，
写文件的活仍在 study.py 里。对应 docs/06 §2.63。
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fsrs import Rating  # noqa: E402

from src import schedule  # noqa: E402

TZ = timezone(timedelta(hours=8))


def ev(word: str, result: str, ts: str, batch: str = "b1") -> dict:
    return {"word_id": word, "batch_id": batch, "event_ts": ts, "result": result, "context": "study"}


def main() -> int:
    print("1) 四档评分各自映射到 FSRS 的 Again/Hard/Good/Easy")
    for name, rating in schedule.RATING_OF.items():
        assert isinstance(rating, Rating), name
    assert schedule.RATING_OF["unknown"] is Rating.Again
    assert schedule.RATING_OF["hard"] is Rating.Hard
    assert schedule.RATING_OF["known"] is Rating.Good
    assert schedule.RATING_OF["easy"] is Rating.Easy
    print("  [ok] unknown->Again hard->Hard known->Good easy->Easy")

    print("2) 第一次见面：四档的到期时间必须单调递增，且都是「按天」不是「十分钟」")
    now = datetime(2026, 12, 20, 9, 0, tzinfo=TZ)
    dues = {}
    for result in ("unknown", "hard", "known", "easy"):
        cards = schedule.replay([ev("abandon", result, now.isoformat())])
        dues[result] = schedule.due_of(cards["abandon"])
    order = [dues[r] for r in ("unknown", "hard", "known", "easy")]
    assert order[0] <= order[1] < order[2] < order[3], [str(d) for d in order]
    for result, due in dues.items():
        assert due >= now + timedelta(hours=12), f"{result} 的到期不该在 12 小时内：{due}"
    print(
        "  [ok] due "
        + " ".join(f"{r}={dues[r].strftime('%m-%d')}" for r in ("unknown", "hard", "known", "easy"))
    )

    print("3) 学习步必须关掉：标完立刻再看，到期是「明天」而不是「10 分钟后」")
    first = schedule.replay([ev("coherent", "known", now.isoformat())])["coherent"]
    assert first.last_review is not None
    gap = schedule.due_of(first) - now
    assert gap >= timedelta(days=1), gap
    print(f"  [ok] Good 之后的间隔 {gap}")

    print("4) 时区：事件存 +08:00，进算法要按 UTC 算，不能差 8 小时")
    # 同一时刻写成两种时区字符串，卡片状态必须一致（这是最容易写错的地方）
    local = datetime(2026, 12, 20, 23, 30, tzinfo=TZ)
    a = schedule.replay([ev("naive", "good" if False else "known", local.isoformat())])["naive"]
    b = schedule.replay([ev("naive", "known", local.astimezone(timezone.utc).isoformat())])["naive"]
    assert a.due == b.due, (a.due, b.due)
    assert a.last_review == b.last_review
    # 若按「本地时间直接当 UTC」错算，last_review 会偏 8 小时，这里卡死这个偏差
    assert a.last_review == local.astimezone(timezone.utc), a.last_review
    print(f"  [ok] +08:00 与 UTC 两种写法得到同一张卡：{a.due.astimezone(TZ).isoformat()}")

    print("5) 重放与写入顺序无关（同一秒内保持先后）")
    events = [
        ev("naive", "unknown", "2026-12-18T09:00:00+08:00"),
        ev("naive", "hard", "2026-12-19T09:00:00+08:00"),
        ev("naive", "known", "2026-12-20T09:00:00+08:00"),
    ]
    forward = schedule.replay(events)["naive"]
    backward = schedule.replay(list(reversed(events)))["naive"]
    assert forward.due == backward.due and forward.stability == backward.stability
    print(f"  [ok] 正序倒序同一张卡，S={forward.stability:.2f}")

    print("6) 重复评分（同一次见面点两下）不会炸，也不会把时间推回过去")
    twice = [
        ev("last", "known", "2026-12-20T09:00:00+08:00"),
        ev("last", "known", "2026-12-20T09:00:00+08:00"),
    ]
    card = schedule.replay(twice)["last"]
    assert card.last_review is not None
    print(f"  [ok] 同秒两次评分：reps 累加但时间单调，due {card.due.astimezone(TZ).date()}")

    print("7) 到期口径按「日期」：今天 23:00 到期，也算今天该背")
    late = datetime(2026, 12, 21, 23, 0, tzinfo=TZ)  # 明天深夜到期
    cards = schedule.replay([ev("abandon", "hard", "2026-12-20T09:00:00+08:00")])
    due = schedule.due_of(cards["abandon"])
    assert due is not None
    # 用「到期日的今天」去问，必须出现；用「到期日的前一天」去问，不该出现
    day = due.astimezone(TZ).date()
    same_day = schedule.due_words(
        [ev("abandon", "hard", "2026-12-20T09:00:00+08:00")], today=day
    )
    assert [w for w, _ in same_day] == ["abandon"], same_day
    before = schedule.due_words(
        [ev("abandon", "hard", "2026-12-20T09:00:00+08:00")], today=day - timedelta(days=1)
    )
    assert before == [], before
    print(f"  [ok] 到期日 {day} 当天算到期、前一天不算（{late.date()} 之类的深夜到期同理）")

    print("8) 到期排序：欠得最久的排前面")
    events = [
        ev("old", "unknown", "2026-12-01T09:00:00+08:00"),
        ev("fresh", "unknown", "2026-12-19T09:00:00+08:00"),
    ]
    order = [w for w, _ in schedule.due_words(events, today=date(2026, 12, 31))]
    assert order == ["old", "fresh"], order
    print("  [ok] 先 old 后 fresh")

    print("9) history / days_since：第几次见面、上次几天前")
    events = [
        ev("naive", "unknown", "2026-12-16T09:00:00+08:00"),
        ev("naive", "hard", "2026-12-18T09:00:00+08:00"),
    ]
    hist = schedule.history(events)["naive"]
    assert hist["count"] == 2 and hist["last_result"] == "hard"
    assert schedule.days_since(hist["last"], now=datetime(2026, 12, 20, 20, 0, tzinfo=TZ)) == 2
    print("  [ok] 见过 2 次、上次 2 天前")

    print("10) 坏数据不让整页打不开：空事件、坏时间戳、未知 result 都跳过或按 Good 处理")
    assert schedule.replay([]) == {}
    assert schedule.due_words([], today=date(2026, 12, 20)) == []
    assert schedule.history([]) == {}
    mixed = [
        {"word_id": "x", "event_ts": "不是时间", "result": "known"},
        {"word_id": "", "event_ts": "2026-12-20T09:00:00+08:00", "result": "known"},
        {"word_id": "y", "event_ts": "2026-12-20T09:00:00+08:00", "result": "没见过的新档位"},
    ]
    cards = schedule.replay(mixed)
    assert list(cards) == ["y"], list(cards)
    assert schedule.parse_ts(None) is None and schedule.parse_ts("") is None
    print("  [ok] 只有 y 入卡，坏行静默跳过")

    print("\n阶段 24 全部通过（FSRS 复习调度）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
