"""阶段 23（浏览器备份）验收：状态压缩 / 读回校验 / 截断 / 还原。

纯离线，不碰浏览器也不碰文件：这一层只负责「一段字符串 ↔ 一个状态」，
真正的 localStorage 读写由 app.py 里的组件完成（`06` §2.61）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import browser_store as store  # noqa: E402


def main() -> int:
    print("1) 往返：dict 事件与三元组事件都能压、都能读回")
    events = [
        {"word_id": "abandon", "batch_id": "b1", "event_ts": "2026-12-19T10:00:00+08:00", "result": "unknown"},
        ["coherent", "known", "2026-12-19T10:00:05+08:00"],
    ]
    batch = {"id": "b1", "started_at": "2026-12-19T09:59:00+08:00", "book": "cet4",
             "words": ["abandon", "coherent", "naive"], "index": 5, "restored": True}
    raw = store.dumps(batch=batch, index=1, events=events)
    assert isinstance(raw, str) and len(raw) < 400, raw
    back = store.loads(raw)
    assert back is not None
    assert back["batch"]["words"] == ["abandon", "coherent", "naive"]
    assert back["batch"]["id"] == "b1" and back["batch"]["book"] == "cet4"
    assert "restored" not in back["batch"], "只存恢复需要的字段，会话态不该写进备份"
    assert back["index"] == 1
    assert back["events"] == [
        ["abandon", "unknown", "2026-12-19T10:00:00+08:00"],
        ["coherent", "known", "2026-12-19T10:00:05+08:00"],
    ]
    print(f"  [ok] {len(raw)} 字符：{raw[:80]}…")

    print("2) 坏输入一律当没有，不抛错")
    assert store.loads(None) is None
    assert store.loads("") is None
    assert store.loads("{坏 json") is None
    assert store.loads("[]") is None
    assert store.loads(json.dumps({"v": 99, "events": []})) is None, "版本不认识就别硬解"
    assert store.loads(json.dumps({"v": 1})) == {"batch": None, "index": 0, "events": []}
    print("  [ok] None / 空串 / 坏 JSON / 数组 / 旧版本 / 缺字段 都安全降级")

    print("3) 事件清洗：非 known-unknown、空词、字段不够的都丢掉")
    dirty = store.dumps(
        batch=None,
        events=[
            ["a", "maybe", "t"],
            ["", "known", "t"],
            ["b", "known"],
            ["c", "unknown", "t"],
        ],
    )
    got = store.loads(dirty)
    assert got["events"] == [["c", "unknown", "t"]], got
    print("  [ok] 只剩合法那一条")

    print("4) 批次清洗：words 空 → null；index 超过词数 → 截到词数")
    assert store.loads(store.dumps(batch={"id": "x", "words": []}, events=[]))["batch"] is None
    big = store.loads(store.dumps(batch={"id": "x", "words": ["a", "b"]}, index=99, events=[]))
    assert big["index"] == 2, big
    neg = store.loads(store.dumps(batch={"id": "x", "words": ["a"]}, index=-5, events=[]))
    assert neg["index"] == 0
    print("  [ok] 空词表不落备份、index 越界被夹回 [0, len]")

    print("5) 上限：超过 MAX_EVENTS 只留最新的那批")
    many = [[f"w{i}", "known", f"2026-12-19T10:00:{i % 60:02d}+08:00"] for i in range(store.MAX_EVENTS + 50)]
    raw = store.dumps(batch=None, events=many)
    back = store.loads(raw)
    assert len(back["events"]) == store.MAX_EVENTS, len(back["events"])
    assert back["events"][0][0] == "w50", back["events"][0]
    assert back["events"][-1][0] == f"w{store.MAX_EVENTS + 49}"
    print(f"  [ok] 留最近 {store.MAX_EVENTS} 条（{len(raw)} 字符）")

    print("6) 还原成写文件需要的形状")
    state = store.loads(store.dumps(batch=batch, index=2, events=events))
    rows = store.event_rows(state)
    assert rows[0] == {"word_id": "abandon", "result": "unknown", "event_ts": "2026-12-19T10:00:00+08:00"}
    brow = store.batch_row(state)
    assert brow["batch_id"] == "b1" and brow["words"] == ["abandon", "coherent", "naive"]
    assert brow["started_at"].startswith("2026-12-19T09:59")
    assert store.batch_row(store.loads(store.dumps(batch=None, events=[]))) is None
    print(f"  [ok] 事件 {len(rows)} 条、批次 {brow['batch_id']}")

    print("7) 批次里「生成过哪一篇」也要能往返（V0.7.44）")
    made = dict(batch, record_name=r"C:\logs\2026-12-19-1010-ab12.md", record_words=["abandon"])
    back = store.loads(store.dumps(batch=made, index=3, events=[]))
    assert back["batch"]["record"] == "2026-12-19-1010-ab12.md", back["batch"]
    assert back["batch"]["record_words"] == ["abandon"], back["batch"]
    assert store.batch_row(back)["record"] == "2026-12-19-1010-ab12.md"
    # 更早的批次只有生成结果五元组（第 2 个是路径），也得能取出文件名
    legacy = store.loads(
        store.dumps(batch=dict(batch, record=("obj", r"/tmp/rec/2026-12-19-0900-zz.md", "note")), events=[])
    )
    assert legacy["batch"]["record"] == "2026-12-19-0900-zz.md", legacy["batch"]
    # 没生成过的批次不能凭空多出一个 record 字段值
    plain = store.loads(store.dumps(batch=batch, index=0, events=[]))
    assert plain["batch"]["record"] == "" and plain["batch"]["record_words"] == []
    print("  [ok] record 存文件名、旧五元组兼容、没生成过的批次为空")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
