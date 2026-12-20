"""把「背单词的进度」打包成一段 JSON，存在浏览器 localStorage 里（V0.7.43）。

为什么要这一层：站点是容器，每次部署都会重建、空闲还会被回收，`data/study/` 里的两份
jsonl 跟着清空（实测见 `06` §2.60）。要让人「第二天回来还在」，进度必须存在用户那头。
这里只做**编解码**，不碰浏览器、不碰文件，所以能离线测。

格式刻意压扁（版本号 + 批次 + 事件三元组），因为这段字符串会被反复写进 localStorage：
    {"v": 1,
     "batch": {"id": "...", "started_at": "...", "book": "cet4", "words": [...]} | null,
     "index": 3,
     "events": [["word", "known", "2026-12-19T10:00:00+08:00"], ...]}

`events` 是**全量镜像**而不是「这一批的」：累计生词池（`EventLog.pending()`）要跨批次才有意义，
只存本批的话，浏览器恢复回来的池子会比服务端小一截。上限 `MAX_EVENTS` 条，超了丢最老的。
"""

from __future__ import annotations

import json

STATE_VERSION = 1
MAX_EVENTS = 2000
# 四档评分（V0.7.46）：白名单必须跟着 `study.RESULTS` 走，否则备份里只会留下
# 认识 / 不认识两种，恢复后的复习历史被压平成两档。
RESULTS = ("known", "unknown", "hard", "easy")


def dumps(
    *,
    batch: dict | None,
    index: int = 0,
    events: list[dict] | list[list[str]],
) -> str:
    """把当前状态压成一段字符串。事件支持 dict（`EventLog.read_all()` 的原样）或三元组。"""
    picked: list[list[str]] = []
    for row in events[-MAX_EVENTS:]:
        if isinstance(row, dict):
            word = str(row.get("word_id") or "")
            result = str(row.get("result") or "")
            ts = str(row.get("event_ts") or "")
        elif isinstance(row, (list, tuple)) and len(row) >= 3:
            word, result, ts = (str(part) for part in row[:3])
        else:
            continue
        if word and result in RESULTS:
            picked.append([word, result, ts])
    payload = {
        "v": STATE_VERSION,
        "batch": _clean_batch(batch),
        "index": max(0, int(index or 0)),
        "events": picked,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _clean_batch(batch: dict | None) -> dict | None:
    if not batch:
        return None
    words = [str(w) for w in (batch.get("words") or []) if str(w).strip()]
    if not words:
        return None
    return {
        "id": str(batch.get("id") or ""),
        "started_at": str(batch.get("started_at") or ""),
        "book": str(batch.get("book") or ""),
        "words": words,
        # 这一批生成过哪一篇（V0.7.44）：恢复回来才知道「已经生成过」，
        # 否则结束页的按钮能再点一次，等于悄悄再花一次钱。
        "record": _record_name(batch),
        "record_words": [str(w) for w in (batch.get("record_words") or []) if str(w).strip()],
    }


def _record_name(batch: dict) -> str:
    """从会话里的批次取记录文件名。

    `record_name` 是 V0.7.44 起显式记的；更早的批次只有 `record`（生成结果五元组，
    第 2 个是路径），所以顺手兼容一下，取路径的文件名——线上容器路径每次都不一样，
    存绝对路径没有意义。
    """
    name = batch.get("record_name") or batch.get("record")
    if not isinstance(name, str):
        # 更早的批次只有生成结果五元组（第 2 个是路径）
        name = name[1] if isinstance(name, (list, tuple)) and len(name) > 1 else ""
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1]


def loads(raw: str | None) -> dict | None:
    """读回；版本不对、结构不对、坏 JSON 一律 None（当作没有备份，而不是报错）。"""
    if not raw or not isinstance(raw, str):
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict) or data.get("v") != STATE_VERSION:
        return None

    events: list[list[str]] = []
    for row in data.get("events") or []:
        if not isinstance(row, (list, tuple)) or len(row) < 3:
            continue
        word, result, ts = (str(part) for part in row[:3])
        if word and result in RESULTS:
            events.append([word, result, ts])

    batch = _clean_batch(data.get("batch") if isinstance(data.get("batch"), dict) else None)
    try:
        index = max(0, int(data.get("index") or 0))
    except (TypeError, ValueError):
        index = 0
    if batch is not None:
        index = min(index, len(batch["words"]))
    return {"batch": batch, "index": index, "events": events}


def event_rows(state: dict) -> list[dict]:
    """把备份里的事件还原成 `EventLog.append` 需要的形状（顺序保留）。"""
    rows: list[dict] = []
    for word, result, ts in state.get("events") or []:
        rows.append({"word_id": word, "result": result, "event_ts": ts})
    return rows


def batch_row(state: dict) -> dict | None:
    """把备份里的批次还原成 `BatchLog.start` 需要的形状。"""
    batch = state.get("batch")
    if not batch:
        return None
    return {
        "batch_id": batch["id"],
        "started_at": batch.get("started_at", ""),
        "book": batch.get("book", ""),
        "words": list(batch["words"]),
        "record": batch.get("record", ""),
        "record_words": list(batch.get("record_words") or []),
    }
