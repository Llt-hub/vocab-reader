/**
 * 用户记录的库：`study.db`。
 *
 * 和 `lexicon.db` 分开是有意的：词库是「随 App 打包的只读数据」，将来换词书、
 * 重新生成时会整体替换；而背词记录必须能挺过词库更新，所以另开一个库。
 *
 * 表结构（v1）：
 * - `batch`       一次「这一批」的元信息，`done = 0` 表示还没背完
 * - `batch_word`  批次里的第 idx 个词、抽词时快照下来的释义、以及作答结果
 * - `event`       每回答一次写一条，是将来接 FSRS 调度和统计的唯一事实来源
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
];

/** 建表。由 `SQLiteProvider` 的 `onInit` 调用，每次打开库都会走一遍，全部是 IF NOT EXISTS。 */
export async function migrate(db: SQLiteDatabase): Promise<void> {
  await db.execAsync("PRAGMA journal_mode = WAL;");
  for (const sql of SCHEMA) {
    await db.execAsync(sql);
  }
  await db.runAsync("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema', '1')");
}

/**
 * 把 `study.db` 递给界面。
 *
 * 为什么需要这个 Context：`App.native.tsx` 里套了两个 `SQLiteProvider`
 * （外层 study.db、内层 lexicon.db），而 `useSQLiteContext()` 只能拿到最近的那个。
 * 界面既要点词库又要写记录，所以外层的库单独从这里传。
 */
export const StudyDbContext = createContext<SQLiteDatabase | null>(null);

export function useStudyDb(): SQLiteDatabase {
  const db = useContext(StudyDbContext);
  if (!db) {
    throw new Error("study.db 没有挂上：检查 App.native.tsx 里的 StudyDbContext.Provider");
  }
  return db;
}
