"""生成一份较大的随机事件流水，用来压 FSRS 的分支一致性。

固定种子，可重复。覆盖：新词首评、Learning→Review、Review 里答 Again 进 Relearning、
同一天内再评（间隔 < 1 天走 short_term_stability）、以及故意制造的时间倒退。

跑法：

    .venv\\Scripts\\python.exe app\\scripts\\gen_fixture.py
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "fixtures" / "events_big.json"

WORDS = [
    "structure", "ancient", "harvest", "reluctant", "abandon", "benefit",
    "capable", "declare", "efficient", "fragile", "genuine", "hostile",
]
RESULTS = ["unknown", "hard", "known", "easy"]
TZ = timezone(timedelta(hours=8))


def main() -> int:
    random.seed(20261224)
    start = datetime(2026, 10, 1, 8, 0, tzinfo=TZ)
    events: list[dict] = []

    for word in WORDS:
        t = start + timedelta(days=random.randint(0, 5), minutes=random.randint(0, 600))
        for _ in range(random.randint(2, 9)):
            events.append({"word": word, "result": random.choice(RESULTS), "at": t.isoformat()})
            t = t + timedelta(days=random.randint(0, 12), minutes=random.randint(0, 1400))
            if random.random() < 0.12:
                # 故意倒退：模拟手工补录 / 双开页面
                t = t - timedelta(days=random.randint(1, 3), minutes=random.randint(0, 120))

    events.sort(key=lambda e: e["at"])
    OUT.write_text(json.dumps(events, indent=2, ensure_ascii=False), encoding="utf-8")

    same_day = sum(
        1
        for i in range(1, len(events))
        if events[i]["word"] == events[i - 1]["word"]
        and events[i]["at"][:10] == events[i - 1]["at"][:10]
    )
    print(f"{len(events)} 条事件 / {len(WORDS)} 个词 -> {OUT.name}（同日再评 {same_day} 次）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
