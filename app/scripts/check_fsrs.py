"""对账用（Python 侧）：把同一份事件流水喂给网页版的 FSRS，导出每个词的到期时间。

配合 `check_fsrs.ts` 使用 —— 两边算出来的 due / stability / difficulty 必须一致，
这是 M1 判据④「同一份 events 喂网页版和 App，到期日必须一致」的执行方式。

跑法（仓库根目录）：

    .venv\\Scripts\\python.exe app\\scripts\\check_fsrs.py [events_big.json]

输出：`app/scripts/fixtures/<名字>.due.py.json`
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # 仓库根
sys.path.insert(0, str(ROOT))

from src.schedule import due_of, replay  # noqa: E402

FIXTURE = HERE / "fixtures" / (sys.argv[1] if len(sys.argv) > 1 else "events.json")
OUT = FIXTURE.with_name(FIXTURE.stem + ".due.py.json")


def main() -> int:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    # 网页版的事件字段名是 word_id / event_ts，这里做一次转写，不动 fixture。
    events = [
        {"word_id": row["word"], "result": row["result"], "event_ts": row["at"]}
        for row in raw
    ]

    cards = replay(events)
    out = {}
    for word, card in cards.items():
        due = due_of(card)
        out[word] = {
            "due": due.isoformat() if due else None,
            "due_ms": int(due.timestamp() * 1000) if due else None,
            "stability": round(card.stability, 6),
            "difficulty": round(card.difficulty, 6),
        }

    OUT.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(out)} 个词 -> {OUT.relative_to(ROOT)}")
    for word, item in sorted(out.items()):
        print(f"  {word:12s} due={item['due']}  S={item['stability']:.4f}  D={item['difficulty']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
