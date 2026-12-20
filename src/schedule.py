"""按 FSRS 算「这个词下次该哪天再见」（V0.7.46）。

为什么不用自己定的三档间隔（1 天 / 3 天 / 7 天）：间隔长短取决于「这个词对你有多难」
和「你记得它多久了」，这两件事只有真实复习日志才说得准。FSRS 是开源的记忆模型，
在百万级复习日志上训出来，Anki 23.10 起内置；官方 21 个默认参数不训练也能直接用，
正好适合我们这种还没攒出个人历史的项目。用它省掉的不是代码，是「拍间隔」这件事。

**不训练参数**：参数优化要足够长的个人历史（官方建议几千条复习记录），
我们现在的流水不够；用默认值反而是对的，等有人背了半年再谈。

两个必须避开的坑（写在这里，免得以后有人「优化」掉）：

1. **Py-FSRS 只认 UTC**。我们的事件存的是 +08:00 的 ISO 字符串，进算法前一律
   `astimezone(timezone.utc)`，出算法的 `due` 再转回本地时区再和「今天」比。
   漏转一次就是整整差 8 小时——东亚时区里「明天到期」会变成「今天到期」。
2. **必须关掉「学习步」**。默认 `learning_steps` 是 1 分钟 / 10 分钟，那是给
   一天刷几百张卡片的 Anki 用的；我们是按天背，不关掉的话第一次标完
   「认识」，下一次到期会是 10 分钟后，整批词当场全部到期。
3. **必须关掉 fuzzing**。默认会在间隔上随机加减一两天用来打散到期日，
   但我们的卡片是每次重放算出来的——不关掉，同一批流水每次刷新都可能算出
   不同的到期日，「今天有几个词到期」会自己变。可复现比分散更重要。

只读：这里不写任何文件。事件流水是唯一真相，卡片状态每次都是从流水重放算出来的
（`docs/03` §6.5 的存储边界），所以不存在「卡片和流水对不上」这种状态。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Iterator

from fsrs import Card, Rating, Scheduler

# 我们的四档评分 → FSRS 的四个档位。
# `known` / `unknown` 是 V0.7.40 就在用的两个值，保留原名：旧流水不用迁移，
# 旧数据里的「认识」天然就是 Good、「不认识」就是 Again。
RATING_OF = {
    "unknown": Rating.Again,
    "hard": Rating.Hard,
    "known": Rating.Good,
    "easy": Rating.Easy,
}

# 界面上按钮的顺序与中文名（`app.py` 渲染按钮时按这个顺序来，测试也按它断言）。
RATINGS = ("unknown", "hard", "known", "easy")


def _scheduler() -> Scheduler:
    """关掉学习步、关掉抖动（fuzzing）的调度器。

    - `learning_steps=()`：我们要的是「明天 / 后天 / 下周」，不是「十分钟后」。
    - `enable_fuzzing=False`：默认开启的 fuzzing 会在算出的间隔上随机加减一两天，
      用意是把同一批卡片的到期日打散（Anki 里合理）。但我们的卡片状态是**每次从流水
      重放**出来的，同一条流水必须算出同一个到期日，否则刷新一下「明天该背」就变成
      「后天该背」——用户会以为调度坏了。宁可到期日挤一点，也不能不可复现。
    """
    return Scheduler(learning_steps=(), enable_fuzzing=False)


def parse_ts(value) -> datetime | None:
    """把事件里的时间戳读成带时区的 datetime；读不出来返回 None。

    没有时区的（老数据里理论上不会有，但日志是运行期写的东西）按本地时区补，
    而不是按 UTC 猜——猜错会让到期日整体偏一天。
    """
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, str) and value.strip():
        try:
            stamp = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    else:
        return None
    return stamp if stamp.tzinfo is not None else stamp.astimezone()


def _ordered(events: Iterable[dict]) -> Iterator[tuple[int, datetime, dict]]:
    """按时间排序的事件流。同一秒内的多次点击保持写入顺序（事件 id 就是行号）。"""
    rows: list[tuple[datetime, int, dict]] = []
    for order, row in enumerate(events):
        when = parse_ts(row.get("event_ts"))
        if when is None or not row.get("word_id"):
            continue
        rows.append((when, order, row))
    rows.sort(key=lambda item: (item[0], item[1]))
    for when, order, row in rows:
        yield order, when, row


def replay(events: Iterable[dict], *, now: datetime | None = None) -> dict[str, Card]:
    """把事件流水重放成「每个词当前的 FSRS 卡片」。

    逐条喂 `review_card`，等价于当时就实时算过——FSRS 的状态转移只依赖
    （卡片状态, 评分, 时间间隔），所以重放和实时是同一件事。

    `now` 只影响「还没到复习时间就算复习了」的容忍度：补录旧事件时时间一定早于现在，
    不需要特殊处理；这里收 `now` 是为了让调用方传一个固定时间做测试。
    """
    scheduler = _scheduler()
    cards: dict[str, Card] = {}
    for _order, when, row in _ordered(events):
        word = str(row["word_id"])
        rating = RATING_OF.get(str(row.get("result")), Rating.Good)
        card = cards.get(word) or Card()
        review_at = when.astimezone(timezone.utc)
        # 事件时间可能因为手工补录 / 双开页面而倒退；FSRS 要求时间单调，
        # 倒退就压到上一次之后一秒，别让它抛错把整页打不开。
        last = getattr(card, "last_review", None)
        if last is not None and review_at <= last:
            review_at = last + timedelta(seconds=1)
        card, _log = scheduler.review_card(card, rating, review_at)
        cards[word] = card
    return cards


def due_of(card: Card) -> datetime | None:
    """卡片下次该复习的本地时间；新建卡（没有 due）返回 None。"""
    due = getattr(card, "due", None)
    return due.astimezone() if due is not None else None


def due_words(events: Iterable[dict], *, today: date | None = None) -> list[tuple[str, datetime]]:
    """今天该复习的词，按「欠得最久」排前面。

    按**日期**比而不是按秒比：这是按天背的产品，今天 23:00 到期和今天 09:00 到期，
    在用户眼里都是「今天的活」，不该因为他上午打开就漏掉。
    """
    day = today or datetime.now().astimezone().date()
    out: list[tuple[str, datetime]] = []
    for word, card in replay(events).items():
        when = due_of(card)
        if when is not None and when.date() <= day:
            out.append((word, when))
    out.sort(key=lambda item: item[1])
    return out


def history(events: Iterable[dict]) -> dict[str, dict]:
    """每个词见过几次、上次见是什么时候。只用来在卡片上写一行小字。"""
    out: dict[str, dict] = {}
    for _order, when, row in _ordered(events):
        word = str(row["word_id"])
        item = out.setdefault(word, {"count": 0, "last": when, "last_result": ""})
        item["count"] += 1
        item["last"] = when
        item["last_result"] = str(row.get("result") or "")
    return out


def days_since(when: datetime, *, now: datetime | None = None) -> int:
    """「上次见」到现在的天数，给「2 天前见过」那行字用。"""
    now = now or datetime.now().astimezone()
    return max(0, (now.astimezone().date() - when.astimezone().date()).days)
