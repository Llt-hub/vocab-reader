"""`article` 表的 SQL 口径对账（纯 Python，不需要手机、不花 token）。

验五件事：
1. **老库升级（v1→v2）**：v1（三表 + 已有作答流水）跑一遍 v2 建表，老数据不能丢、
   `article` 要建好、`meta.schema` 变成 2；
2. **老库升级（v2→v3）**：v2 的老 `article` 表（没有译文两列）补列之后，老文章一条不少、
   两列拿到默认值（`'[]'` / `''`）、再跑一遍不会重复加列；
3. **列表顺序**：新→旧，同一时刻按 id 倒序；
4. **搜索口径**：词表命中排正文命中前面、同篇不重复、大小写不敏感；
5. **字段往返**：`partial` / `used` / `missed` / `translation` 存进去读出来要一致，
   `missed` / `translation` 默认 `'[]'`。

v2 的 `article` DDL 不手抄——从 v3 的 DDL 里删掉译文两行得到，这样只有一份真相来源。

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

COLS = ("id, created_at, source, genre, level, model, words, body, word_count, used, missed, "
        "partial, translation, translated_at")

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


def v2_article_ddl(v3_stmt: str) -> str:
    """把 v3 的 `article` 建表语句删掉译文两行，得到 v2 的样子。

    这样造老库不用手抄 DDL：SCHEMA 里改了列，这里自动跟上；
    万一哪天译文列改了名，`load_ddl` 那条断言会先失败，不会静默造出一个假老库。
    """
    keep = [
        line
        for line in v3_stmt.splitlines()
        if not line.strip().startswith(("translation ", "translated_at "))
    ]
    out = "\n".join(keep)
    # 删掉最后两列之后，原来的「partial …,」变成末尾多一个逗号，SQLite 会报 near ")"
    out = re.sub(r",(\s*\n\s*\))", r"\1", out)
    if "translation" in out:
        raise SystemExit("v2 DDL 里还留着 translation，列定义写法可能变了")
    return out


def add_column_if_missing(db: sqlite3.Connection, table: str, column: str, ddl: str) -> bool:
    """复刻 `studyDb.ts` 的 `addColumnIfMissing`：先查列，再 ALTER。返回这次有没有真加。"""
    names = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
    if column in names:
        return False
    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    return True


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


def save_translation(db: sqlite3.Connection, id_: int, parts: list[str]) -> None:
    """照 `saveTranslation` 的语句来。"""
    db.execute(
        "UPDATE article SET translation = ?, translated_at = ? WHERE id = ?",
        (json.dumps(parts, ensure_ascii=False), iso(datetime.now(timezone.utc)), id_),
    )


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
        "translation": json.loads(r["translation"]),
        "translatedAt": r["translated_at"] or "",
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
    article_create_v3 = next(s for s in ddl if "CREATE TABLE" in s and "article" in s.lower())
    article_index = [s for s in ddl if "INDEX" in s and "article" in s.lower()]
    print(f"DDL: v1 {len(v1)} 条 + article 建表 1 条 + 索引 {len(article_index)} 条")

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

    # ---- 2. 升到 v2（V0.8.8 的样子：article 只有 12 列）----
    v2_ddl = v2_article_ddl(article_create_v3)
    db.execute(v2_ddl)
    for s in article_index:
        db.execute(s)
    db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema', '2')")

    check("v1 的作答流水没丢", db.execute("SELECT COUNT(*) FROM event").fetchone()[0] == 1)
    check("v1 的批次还在", db.execute("SELECT COUNT(*) FROM batch").fetchone()[0] == 1)
    cols_v2 = {r["name"] for r in db.execute("PRAGMA table_info(article)")}
    check(
        "article 在 v2 是 12 列",
        len(cols_v2) == 12,
        f"实际 {len(cols_v2)} 列 {sorted(cols_v2)}",
    )
    check("v2 里没有 translation 列（老库就是这样）", "translation" not in cols_v2)

    # 老库里的文章：v2 的写入语句不带译文两列
    old_id = save(db, datetime.now(timezone.utc) - timedelta(days=3), source="batch",
                  genre="叙事", level="AUTO", words=["abandon"],
                  body="An old article written before translation existed.", used=1, missed=[])

    # ---- 3. 升到 v3：跑全量 DDL（IF NOT EXISTS 不会重建）+ 两句补列 ----
    for s in ddl:
        db.execute(s)
    added = [
        add_column_if_missing(db, "article", "translation", "TEXT NOT NULL DEFAULT '[]'"),
        add_column_if_missing(db, "article", "translated_at", "TEXT NOT NULL DEFAULT ''"),
    ]
    db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema', '3')")

    check("两句补列都真加了", added == [True, True], f"实际 {added}")
    cols_v3 = {r["name"] for r in db.execute("PRAGMA table_info(article)")}
    check(
        "article 升到 14 列且与 articles.native.ts 的 COLS 一致",
        cols_v3 == {c.strip() for c in COLS.split(",")},
        f"多 {sorted(cols_v3 - {c.strip() for c in COLS.split(',')})} "
        f"少 {sorted({c.strip() for c in COLS.split(',')} - cols_v3)}",
    )
    old = as_row(db.execute(f"SELECT {COLS} FROM article WHERE id = ?", (old_id,)).fetchone())
    check("v2 的老文章一条没丢", old["body"].startswith("An old article"))
    check("老文章拿到默认译文空数组（不是 null）", old["translation"] == [])
    check("老文章 translated_at 默认空串", old["translatedAt"] == "")
    check(
        "meta.schema 升到 3",
        db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()[0] == "3",
    )
    again = [
        add_column_if_missing(db, "article", "translation", "TEXT NOT NULL DEFAULT '[]'"),
        add_column_if_missing(db, "article", "translated_at", "TEXT NOT NULL DEFAULT ''"),
    ]
    check("第二次跑补列什么都不做（幂等，不会 ALTER 报重复列）", again == [False, False])

    # 给老文章补上译文，验一条 UPDATE 能落住
    save_translation(db, old_id, ["一篇在译文功能出现之前写下的老文章。"])
    old2 = as_row(db.execute(f"SELECT {COLS} FROM article WHERE id = ?", (old_id,)).fetchone())
    check("v2 老文章能被补上译文", old2["translation"] == ["一篇在译文功能出现之前写下的老文章。"])
    check("translated_at 写了时间", old2["translatedAt"].startswith("20"))
    print("   —— 此时 article 里有 1 篇老文章（已带译文）")

    # ---- 4. 新库直接建：两列本来就在 DDL 里，补列逻辑应当发现已存在 ----
    fresh = sqlite3.connect(":memory:")
    fresh.row_factory = sqlite3.Row
    for s in ddl:
        fresh.execute(s)
    fresh_cols = {r["name"] for r in fresh.execute("PRAGMA table_info(article)")}
    check("新库一建就有 14 列", len(fresh_cols) == 14, f"实际 {len(fresh_cols)}")
    check(
        "新库上补列逻辑判定「已经有了」",
        not add_column_if_missing(fresh, "article", "translation", "TEXT NOT NULL DEFAULT '[]'"),
    )
    fresh.close()

    # ---- 5. 灌四篇（此时库里还有那篇 v2 老文章 old_id）----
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

    check("列表新→旧（老文章按时间排在最后）",
          [r["id"] for r in list_articles(db)] == [id_a4, id_a1, id_a2, id_a3, old_id])

    # ---- 6. 搜索口径 ----
    hit = search(db, "abandon")
    check(
        "搜 abandon：词表命中的三篇在前，正文命中的 a2 在后",
        [r["id"] for r in hit] == [id_a1, id_a3, old_id, id_a2],
        f"实际 {[r['id'] for r in hit]}",
    )
    check("搜 Abandon（大写）结果一样——LIKE 对 ASCII 不敏感",
          [r["id"] for r in search(db, "Abandon")] == [id_a1, id_a3, old_id, id_a2])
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
    check("空关键词等于全部列表",
          [r["id"] for r in search(db, "   ")] == [id_a4, id_a1, id_a2, id_a3, old_id])

    # ---- 7. 字段往返 ----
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
    check(
        "新篇的译文默认是空数组、translatedAt 是空串（界面据此判断「没翻过」）",
        got["translation"] == [] and got["translatedAt"] == "",
        f"实际 {got['translation']!r} / {got['translatedAt']!r}",
    )

    # ---- 8. 实现文件里还是这几句 SQL ----
    ts = ARTICLES_TS.read_text(encoding="utf-8")
    for frag in (
        "ORDER BY created_at DESC, id DESC",
        "WHERE words LIKE ?",
        "WHERE body LIKE ?",
        '`%"${q.toLowerCase()}"%`',
        "INSERT INTO article",
        "partial ? 1 : 0",
        "UPDATE article SET translation = ?, translated_at = ? WHERE id = ?",
        "JSON.stringify(parts)",
    ):
        check(f"articles.native.ts 仍含：{frag}", frag in ts)

    # 补列的 DDL 与这里造的 v2 老库必须对得上，否则脚本验的是一套、真机跑的是另一套
    dbts = STUDY_DB_TS.read_text(encoding="utf-8")
    for frag in (
        "await addColumnIfMissing(db, \"article\", \"translation\", \"TEXT NOT NULL DEFAULT '[]'\")",
        "await addColumnIfMissing(db, \"article\", \"translated_at\", \"TEXT NOT NULL DEFAULT ''\")",
        'PRAGMA table_info(${table})',
        "ALTER TABLE ${table} ADD COLUMN ${column} ${ddl}",
        "VALUES ('schema', '3')",
    ):
        check(f"studyDb.ts 仍含：{frag}", frag in dbts)

    print()
    if fails:
        print(f"FAILED {len(fails)}/{checks}: {', '.join(fails)}")
        return 1
    print(f"PASS {checks}/{checks}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
