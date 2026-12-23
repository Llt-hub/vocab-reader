# -*- coding: utf-8 -*-
"""把 data/lexicon/*.json 打成一个 App 用的 SQLite（V0.8.1）。

为什么是 SQLite 而不是继续用 JSON：

- 手机上是「按词查释义」，一次查一个词。JSON 整份 5.4 MB 要全读进内存再建 dict，
  在手机上首启动很痛；SQLite 有主键索引，查一个词是常数级，而且不用全量加载。
- SQLite 是 Android 系统自带的能力（不会因为引入它多几 MB 运行时）。
- `cet4` / `cet6` / COCA 排名可以直接当列，App 里「从四级里抽 12 个词」就是一句 SQL。

输出：`app/assets/lexicon.db`

用法：
    .venv\\Scripts\\python.exe tools\\build_lexicon_sqlite.py
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEXICON_DIR = ROOT / "data" / "lexicon"
OUT = ROOT / "app" / "assets" / "lexicon.db"

SCHEMA = """
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE words (
    word       TEXT PRIMARY KEY,   -- 小写原形，与 lexicon.json 的键一致
    pos        TEXT NOT NULL DEFAULT '',
    phonetic   TEXT NOT NULL DEFAULT '',
    definition TEXT NOT NULL,
    lemma      TEXT NOT NULL DEFAULT '',
    cet4       INTEGER NOT NULL DEFAULT 0,
    cet6       INTEGER NOT NULL DEFAULT 0,
    coca       INTEGER                -- COCA 排名，NULL = 没收录
);
"""


def load_json(name: str) -> dict:
    path = LEXICON_DIR / name
    if not path.exists():
        print(f"  （没有 {name}，相关列留空）")
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    started = time.time()
    print("1) 读三份 JSON")
    lexicon = load_json("lexicon.json")
    tags = load_json("tags.json")
    freq = load_json("freq.json")
    words: dict[str, dict] = lexicon.get("words") or {}
    if not words:
        raise SystemExit("lexicon.json 里没有 words，先跑 tools/build_lexicon.py")
    print(f"   词库 {len(words):,} 词")

    cet4 = set(tags.get("cet4") or ())
    cet6 = set(tags.get("cet6") or ())
    ranks: dict[str, int] = freq.get("words") or {}
    print(f"   四级 {len(cet4):,} 词 / 六级 {len(cet6):,} 词 / 有词频 {len(ranks):,} 词")

    print("2) 建表")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.unlink(missing_ok=True)          # 每次重建，避免旧列残留
    conn = sqlite3.connect(OUT)
    # 建库期间关掉日志与同步：这是一次性写入，崩了重跑即可，快 3 倍以上
    conn.executescript(
        "PRAGMA journal_mode = OFF;\nPRAGMA synchronous = OFF;\n" + SCHEMA
    )

    print("3) 灌数据")
    rows = []
    for word, entry in words.items():
        rows.append(
            (
                word,
                (entry.get("pos") or "").strip(),
                (entry.get("phonetic") or "").strip(),
                (entry.get("definition") or "").strip(),
                (entry.get("lemma") or "").strip(),
                1 if word in cet4 else 0,
                1 if word in cet6 else 0,
                ranks.get(word),
            )
        )
    conn.executemany(
        "INSERT INTO words (word, pos, phonetic, definition, lemma, cet4, cet6, coca)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )

    meta = {
        "source": lexicon.get("source", ""),
        "license": "ECDICT, MIT (Copyright (c) 2017 Linwei)",
        "note": tags.get("note", ""),
        "words": str(len(rows)),
        "cet4": str(len(cet4)),
        "cet6": str(len(cet6)),
        "coca": str(len(ranks)),
        "built_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "schema": "1",
    }
    conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta.items())
    conn.commit()

    print("4) 收尾（ANALYZE + VACUUM，让查询计划与体积都干净）")
    conn.execute("ANALYZE")
    conn.commit()
    conn.execute("VACUUM")
    conn.close()

    size = OUT.stat().st_size
    print(f"\n完成：{OUT}（{size / 1e6:.1f} MB，{time.time() - started:.1f} 秒）")

    print("5) 自测：按词查 / 随机抽四级词 / 体积")
    conn = sqlite3.connect(OUT)
    t0 = time.perf_counter()
    for _ in range(200):
        conn.execute(
            "SELECT word, pos, phonetic, definition FROM words WHERE word = ?",
            ("ambiguous",),
        ).fetchone()
    per = (time.perf_counter() - t0) / 200 * 1000
    row = conn.execute(
        "SELECT word, pos, phonetic, definition FROM words WHERE word = 'ambiguous'"
    ).fetchone()
    print(f"   单次按词查 {per:.3f} ms → {row}")
    sample = conn.execute(
        "SELECT word FROM words WHERE cet4 = 1 ORDER BY RANDOM() LIMIT 12"
    ).fetchall()
    print(f"   随机 12 个四级词：{', '.join(r[0] for r in sample)}")
    for key in ("source", "words", "cet4", "cet6"):
        print(f"   meta.{key} = {conn.execute('SELECT value FROM meta WHERE key = ?', (key,)).fetchone()[0]}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
