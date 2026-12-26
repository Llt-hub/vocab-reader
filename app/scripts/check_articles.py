"""`article` 表的 SQL 口径对账（纯 Python，不需要手机、不花 token）。

验四件事：
1. **老库升级**：v1（三表 + 已有作答流水）跑一遍 v2 建表，老数据不能丢、`article` 要建好、
   `meta.schema` 要变成 2；
2. **列表顺序**：新→旧，同一时刻按 id 倒序；
3. **搜索口径**：词表命中排正文命中前面、同篇不重复、大小写不敏感；
4. **字段往返**：`partial` / `used` / `missed` 存进去读出来要一致，`missed` 默认 `'[]'`。

DDL 不在这里手抄，直接从 `app/src/studyDb.ts` 的 `SCHEMA` 里抠出来——那边改了这里自动跟上，
否则脚本自己就成了第二个真相来源。查询语句按 `articles.native.ts` 的写法复刻，
并在最后断言那份文件里确实还是这几句（防止实现改了脚本还在验旧口径）。

用法：
    .venv\\Scripts\\python.exe app\\scripts\\check_articles.py
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUDY_DB_TS = ROOT / "app" / "src" / "studyDb.ts"
ARTICLES_TS = ROOT / "app" / "src" / "articles.native.ts"

COLS = "id, created_at, source, genre, level, model, words, body, word_count, used, missed, partial"

fails: list[str] = []
checks = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global checks
    checks += 1
    if ok:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}{('  ' + detail) if detail else ''}")
        fails.append(name)


def load_ddl() -> list[str]:
    src = STUDY_DB_TS.read_text(encoding="utf-8")
    block = src.split("const SCHEMA = [", 1)[1].split("\n];", 1)[0]
    stmts = [s.strip() for s in re.findall(r"`([^`]+)`", block) if "CREATE" in s]
    if len(stmts) < 6:
        raise SystemExit(f"从 studyDb.ts 只抠到 {len(stmts)} 条 DDL，SCHEMA 的结构可能变了")
    return stmts


def iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def save(db: sqlite3.Connection, when: datetime, *, source: str = "batch", genre: str = "叙事",
         level: str = "AUTO", model: str = "qwen3.8-flash", words: list[str],
         body: str, used: int, missed: list[str], partial: bool = False) -> int:
    """照 `saveArticle` 的语句来。"""
    word_count = len(body.split())
    cur = db.execute(
        f"""INSERT INTO article
              (created_at, source, genre, level, model, words, body, word_count, used, missed, partial)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (iso(when), source, genre, level, model, json.dumps(words), body, word_count,
         used, json.dumps(missed), 1 if partial else 0),
    )
    return int(cur.lastrowid)


def as_row(r: sqlite3.Row) -> dict:
    """照 `toArticle` 的解析来。"""
    return {
        "id": r["id"],
        "createdAt": r["created_at"],
        "words": json.loads(r["words"]),
        "body": r["body"],
        "wordCount": r["word_count"],
        "used": r["used"],
        "missed": json.loads(r["missed"]),
        "partial": r["partial"] == 1,
        "model": r["model"],
        "source": r["source"],
    }


def list_articles(db: sqlite3.Connection, limit: int = 100) -> list[dict]:
    rows = db.execute(
        f"SELECT {COLS} FROM article ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [as_row(r) for r in rows]


def search(db: sqlite3.Connection, query: str, limit: int = 100) -> list[dict]:
    q = query.strip()
    if not q:
        return list_articles(db, limit)
    in_words = db.execute(
        f"SELECT {COLS} FROM article WHERE words LIKE ? ORDER BY created_at DESC, id DESC LIMIT ?",
        (f'%"{q.lower()}"%', limit),
    ).fetchall()
    in_body = db.execute(
        f"SELECT {COLS} FROM article WHERE body LIKE ? ORDER BY created_at DESC, id DESC LIMIT ?",
        (f"%{q}%", limit),
    ).fetchall()
    seen = {r["id"] for r in in_words}
    return [as_row(r) for r in [*in_words, *[b for b in in_body if b["id"] not in seen]]]


def main() -> int:
    ddl = load_ddl()
    v1 = [s for s in ddl if "article" not in s.lower()]
    v2_rest = [s for s in ddl if "article" in s.lower()]
    print(f"DDL: v1 {len(v1)} 条 + article {len(v2_rest)} 条")

    # ---- 1. 造一个 v1 老库，灌两条作答流水 ----
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    for s in v1:
        db.execute(s)
    db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema', '1')")
    db.execute("INSERT INTO batch (created_at, size, done) VALUES (?, 12, 0)", (iso(datetime.now(timezone.utc)),))
    db.execute(
        "INSERT INTO batch_word (batch_id, idx, word, result) VALUES (1, 0, 'abandon', 'unknown')"
    )
    db.execute(
        "INSERT INTO event (batch_id, word, result, at) VALUES (1, 'abandon', 'unknown', ?)",
        (iso(datetime.now(timezone.utc)),),
    )

    # ---- 2. 跑 v2 建表（模拟 migrate）----
    for s in ddl:
        db.execute(s)
    db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema', '2')")

    check("v1 的作答流水没丢", db.execute("SELECT COUNT(*) FROM event").fetchone()[0] == 1)
    check("v1 的批次还在", db.execute("SELECT COUNT(*) FROM batch").fetchone()[0] == 1)
    check(
        "meta.schema 升到 2",
        db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()[0] == "2",
    )
    cols = {r["name"] for r in db.execute("PRAGMA table_info(article)")}
    check(
        "article 12 列齐",
        cols == {"id", "created_at", "source", "genre", "level", "model", "words", "body",
                 "word_count", "used", "missed", "partial"},
        f"实际 {sorted(cols)}",
    )
    check("重复跑 migrate 不报错（IF NOT EXISTS）", all(
        True for s in ddl if db.execute(s) is not None
    ))
    print("   —— 此时 article 里应是 0 条：", db.execute("SELECT COUNT(*) FROM article").fetchone()[0])

    # ---- 3. 灌四篇 ----
    now = datetime.now(timezone.utc)
    id_a1 = save(db, now - timedelta(hours=1), source="wrong",
                 words=["abandon", "sow"],
                 body="The farmer had to abandon the plan after raining on his sowing field.",
                 used=2, missed=[], partial=False)
    id_a2 = save(db, now - timedelta(days=1), source="batch", genre="说明", level="CET4",
                 words=["brisk"], body="A brisk walk helps you abandon bad habits.", used=1,
                 missed=["stray"], partial=False)
    id_a3 = save(db, now - timedelta(days=2), source="due", genre="议论", level="CET6",
                 words=["abandon"], body="Never abandon hope.", used=1, missed=[], partial=False)
    id_a4 = save(db, now - timedelta(minutes=5), source="pick",
                 words=["harvest"], body="The sowing season ended early this year.", used=1,
                 missed=["harvest"], partial=True)

    check("列表新→旧", [r["id"] for r in list_articles(db)] == [id_a4, id_a1, id_a2, id_a3])

    # ---- 4. 搜索口径 ----
    hit = search(db, "abandon")
    check(
        "搜 abandon：词表命中的两篇在前，正文命中的 a2 在后",
        [r["id"] for r in hit] == [id_a1, id_a3, id_a2],
        f"实际 {[r['id'] for r in hit]}",
    )
    check("搜 Abandon（大写）结果一样——LIKE 对 ASCII 不敏感",
          [r["id"] for r in search(db, "Abandon")] == [id_a1, id_a3, id_a2])
    check(
        "同篇不会被列两次（a1 词表和正文都命中）",
        len({r["id"] for r in hit}) == len(hit),
    )
    check(
        "搜 sow：词表里真有 sow 的 a1 排第一，正文里含 sowing 的 a4 只作次档跟在后面",
        [r["id"] for r in search(db, "sow")] == [id_a1, id_a4],
        f"实际 {[r['id'] for r in search(db, 'sow')]}",
    )
    check(
        "搜 sowing：词表查不到，退回正文子串，两篇都提过 sowing",
        [r["id"] for r in search(db, "sowing")] == [id_a4, id_a1],
        f"实际 {[r['id'] for r in search(db, 'sowing')]}",
    )
    check("空关键词等于全部列表", [r["id"] for r in search(db, "   ")] == [id_a4, id_a1, id_a2, id_a3])

    # ---- 5. 字段往返 ----
    a4 = next(r for r in list_articles(db) if r["id"] == id_a4)
    check("partial 存得住读得出", a4["partial"] is True)
    check("missed 往返", a4["missed"] == ["harvest"] and a4["used"] == 1)
    check("词数按正文空格算", a4["wordCount"] == len("The sowing season ended early this year.".split()))
    check("词表被写进 JSON 而不是逗号串", a4["words"] == ["harvest"])
    a1 = next(r for r in list_articles(db) if r["id"] == id_a1)
    check("来源/模型/文体都落库", a1["source"] == "wrong" and a1["model"] == "qwen3.8-flash")

    default_row = db.execute(
        "INSERT INTO article (created_at, source, genre, level, words, body, word_count, used)"
        " VALUES (?, 'batch', '叙事', 'AUTO', '[]', 'x', 1, 0)",
        (iso(now),),
    )
    check("missed / partial / model 有默认值，漏传也能插", default_row.lastrowid > 0)
    last_id = int(default_row.lastrowid)
    got = next(r for r in list_articles(db) if r["id"] == last_id)
    check("默认 missed 读出来是空数组不是 null", got["missed"] == [] and got["partial"] is False)

    # ---- 6. 实现文件里还是这几句 SQL ----
    ts = ARTICLES_TS.read_text(encoding="utf-8")
    for frag in (
        "ORDER BY created_at DESC, id DESC",
        "WHERE words LIKE ?",
        "WHERE body LIKE ?",
        '`%"${q.toLowerCase()}"%`',
        "INSERT INTO article",
        "partial ? 1 : 0",
    ):
        check(f"articles.native.ts 仍含：{frag}", frag in ts)

    print()
    if fails:
        print(f"FAILED {len(fails)}/{checks}: {', '.join(fails)}")
        return 1
    print(f"PASS {checks}/{checks}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
