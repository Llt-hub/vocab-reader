/**
 * 用户记录的库：`study.db`。
 *
 * 和 `lexicon.db` 分开是有意的：词库是「随 App 打包的只读数据」，将来换词书、
 * 重新生成时会整体替换；而背词记录必须能挺过词库更新，所以另开一个库。
 *
 * 表结构（v3，2026-12-26 给 article 加译文两列）：
 * - `batch`       一次「这一批」的元信息，`done = 0` 表示还没背完
 * - `batch_word`  批次里的第 idx 个词、抽词时快照下来的释义、以及作答结果
 * - `event`       每回答一次写一条，是将来接 FSRS 调度和统计的唯一事实来源
 * - `article`     生成过的短文（正文、目标词、文体水平、覆盖率、是否半截、中文译文）
 *
 * 释义在 `batch_word` 里存了快照，是为了将来词库换了释义时，历史记录仍然
 * 能还原成「你当时看到的是哪句话」。多占几十个 KB，换一份可追溯的记录。
 */
import { createContext, useContext } from "react";
import type { SQLiteDatabase } from "expo-sqlite";

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS meta (
     key   TEXT PRIMARY KEY,
     value TEXT NOT NULL
   )`,
  `CREATE TABLE IF NOT EXISTS batch (
     id         INTEGER PRIMARY KEY AUTOINCREMENT,
     created_at TEXT    NOT NULL,
     size       INTEGER NOT NULL,
     done       INTEGER NOT NULL DEFAULT 0
   )`,
  `CREATE TABLE IF NOT EXISTS batch_word (
     batch_id    INTEGER NOT NULL,
     idx         INTEGER NOT NULL,
     word        TEXT    NOT NULL,
     pos         TEXT    NOT NULL DEFAULT '',
     phonetic    TEXT    NOT NULL DEFAULT '',
     definition  TEXT    NOT NULL DEFAULT '',
     result      TEXT,
     answered_at TEXT,
     PRIMARY KEY (batch_id, idx)
   )`,
  `CREATE TABLE IF NOT EXISTS event (
     id       INTEGER PRIMARY KEY AUTOINCREMENT,
     batch_id INTEGER NOT NULL,
     word     TEXT    NOT NULL,
     result   TEXT    NOT NULL,
     at       TEXT    NOT NULL
   )`,
  `CREATE INDEX IF NOT EXISTS idx_event_word ON event (word)`,
  /**
   * 生成过的短文。v2 新增（2026-12-26）。
   *
   * 为什么词表存 JSON 而不是另建 word↔article 关联表：目标词就是这篇的一部分，
   * 没有跨篇共享的实体意义；检索用 `words LIKE '%"abandon"%'`（引号当边界）就够。
   * 代价是 LIKE 走不了索引，但每篇约 1.5 KB，几百篇全表扫仍是毫秒级。
   * 真到几千篇再上 FTS 或关联表，现在不提前建。
   */
  `CREATE TABLE IF NOT EXISTS article (
     id         INTEGER PRIMARY KEY AUTOINCREMENT,
     created_at TEXT    NOT NULL,
     source     TEXT    NOT NULL,
     genre      TEXT    NOT NULL,
     level      TEXT    NOT NULL,
     model      TEXT    NOT NULL DEFAULT '',
     words      TEXT    NOT NULL,
     body       TEXT    NOT NULL,
     word_count INTEGER NOT NULL,
     used       INTEGER NOT NULL,
     missed     TEXT    NOT NULL DEFAULT '[]',
     partial    INTEGER NOT NULL DEFAULT 0,
     translation   TEXT NOT NULL DEFAULT '[]',
     translated_at TEXT NOT NULL DEFAULT ''
   )`,
  `CREATE INDEX IF NOT EXISTS idx_article_at ON article (created_at DESC)`,
];

/**
 * 给已有的表补一列（v2 → v3 用）。
 *
 * 为什么不能写进 `SCHEMA` 里就算完：`CREATE TABLE IF NOT EXISTS` 对**已存在**的表
 * 一句话都不会执行，老库永远拿不到新列。而 SQLite 又没有 `ADD COLUMN IF NOT EXISTS`，
 * 只能先 `PRAGMA table_info` 查一遍再决定加不加。
 *
 * 表名与列名都是本文件里的常量，所以拼串没有注入问题（`PRAGMA` 也不支持占位符绑定）。
 */
async function addColumnIfMissing(
  db: SQLiteDatabase,
  table: string,
  column: string,
  ddl: string
): Promise<void> {
  const rows = await db.getAllAsync<{ name: string }>(`PRAGMA table_info(${table})`);
  if (rows.some((r) => r.name === column)) return;
  await db.execAsync(`ALTER TABLE ${table} ADD COLUMN ${column} ${ddl}`);
}

/** 建表 + 补列。由 `SQLiteProvider` 的 `onInit` 调用，每次打开库都会走一遍，可重复执行。 */
export async function migrate(db: SQLiteDatabase): Promise<void> {
  await db.execAsync("PRAGMA journal_mode = WAL;");
  for (const sql of SCHEMA) {
    await db.execAsync(sql);
  }
  // v1 → v2 只是多了一张 article 表，全是 IF NOT EXISTS，老库打开不需要搬数据。
  // v2 → v3 给 article 加译文两列：新库在 SCHEMA 里已经带了，老库靠下面两句补上。
  await addColumnIfMissing(db, "article", "translation", "TEXT NOT NULL DEFAULT '[]'");
  await addColumnIfMissing(db, "article", "translated_at", "TEXT NOT NULL DEFAULT ''");
  await db.runAsync("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema', '3')");
}

/**
 * 把 `study.db` 递给界面。
 *
 * 为什么需要这个 Context：`App.native.tsx` 里套了两个 `SQLiteProvider`
 * （外层 study.db、内层 lexicon.db），而 `useSQLiteContext()` 只能拿到最近的那个。
 * 界面既要点词库又要写记录，所以外层的库单独从这里传。
 */
export const StudyDbContext = createContext<SQLiteDatabase | null>(null);

/**
 * 拿库，拿不到就抛。
 *
 * 用来在真机上「漏挂 Provider」时立刻炸在启动阶段，而不是等到某个按钮点下去才失效。
 */
export function useStudyDb(): SQLiteDatabase {
  const db = useContext(StudyDbContext);
  if (!db) {
    throw new Error("study.db 没有挂上：检查 App.native.tsx 里的 StudyDbContext.Provider");
  }
  return db;
}

/**
 * 拿库，拿不到给 null。**给浏览器预览用**。
 *
 * web 入口（`App.tsx`）只渲染 `<Shell />`，没有挂 `StudyDbContext.Provider`——
 * 那边压根没有 SQLite。所以任何要同时跑在 web 上的页面都不能调 `useStudyDb()`，
 * 否则一打开网页就抛错（而这不会被 tsc 和 bundle 发现，bundle 只证明打得出来）。
 * 调用方自己判空，空了就跳过写库。
 */
export function useStudyDbOptional(): SQLiteDatabase | null {
  return useContext(StudyDbContext);
}
