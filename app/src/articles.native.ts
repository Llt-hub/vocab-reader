/**
 * 生成过的短文——读写 `study.db` 的 `article` 表。
 *
 * 为什么单独一个文件而不是塞进 `studyDb.ts`：`studyDb.ts` 只负责建表和把库递出来，
 * 一旦它开始写业务 SQL，以后每加一个功能都会往里堆。这里按「一张表一个文件」放，
 * 界面只管调函数，不写 SQL。
 *
 * `articles.web.ts` 是同一组签名的浏览器版：web 上根本没有 SQLite，那边一律返回空，
 * 由 `supported = false` 让界面显示「浏览器预览不读手机记录」。
 */
import { useCallback, useEffect, useState } from "react";
import type { SQLiteDatabase } from "expo-sqlite";

import { useStudyDb } from "./studyDb";

/** 界面上要能判断「这个平台有没有历史功能」。 */
export const supported = true;

export type Article = {
  id: number;
  createdAt: Date;
  /** 这批词是从哪儿取的：batch / due / wrong / pick。 */
  source: string;
  genre: string;
  level: string;
  /** 写这篇用的模型名，换模型后能按篇对照。 */
  model: string;
  /** 目标词（原始词形）。 */
  words: string[];
  body: string;
  wordCount: number;
  /** 实际用上了几个目标词。 */
  used: number;
  /** 没写进去的目标词。 */
  missed: string[];
  /** 是不是写到一半断流了。 */
  partial: boolean;
  /**
   * 中文译文，与正文段落一一对应（v3）。空数组 = 这篇还没翻过。
   * 存下来是为了「翻一次永久有效」：历史里再打开不用再花一次钱。
   */
  translation: string[];
  /** 翻的时间；空串表示没翻过。 */
  translatedAt: string;
};

export type NewArticle = Omit<Article, "id" | "createdAt" | "translation" | "translatedAt">;

type Row = {
  id: number;
  created_at: string;
  source: string;
  genre: string;
  level: string;
  model: string;
  words: string;
  body: string;
  word_count: number;
  used: number;
  missed: string;
  partial: number;
  translation: string;
  translated_at: string;
};

const COLS = `id, created_at, source, genre, level, model, words, body, word_count, used, missed, partial, translation, translated_at`;

/** JSON 列坏了不该让整页崩：解析失败就当空数组。 */
function parseList(raw: string): string[] {
  try {
    const v: unknown = JSON.parse(raw);
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function toArticle(r: Row): Article {
  return {
    id: r.id,
    createdAt: new Date(r.created_at),
    source: r.source,
    genre: r.genre,
    level: r.level,
    model: r.model,
    words: parseList(r.words),
    body: r.body,
    wordCount: r.word_count,
    used: r.used,
    missed: parseList(r.missed),
    partial: r.partial === 1,
    translation: parseList(r.translation),
    translatedAt: r.translated_at ?? "",
  };
}

/**
 * 存一篇。不去重、不覆盖：连点两次「写一篇」就是两条记录。
 *
 * 译文两列不在这里写：新篇一律 `'[]'`（建表默认值），等用户真点了「译成中文」再补。
 */
export async function saveArticle(db: SQLiteDatabase, a: NewArticle): Promise<number> {
  const res = await db.runAsync(
    `INSERT INTO article
       (created_at, source, genre, level, model, words, body, word_count, used, missed, partial)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    [
      new Date().toISOString(),
      a.source,
      a.genre,
      a.level,
      a.model,
      JSON.stringify(a.words),
      a.body,
      a.wordCount,
      a.used,
      JSON.stringify(a.missed),
      a.partial ? 1 : 0,
    ]
  );
  return res.lastInsertRowId;
}

/** 最近若干篇，新→旧。第一版不做分页，100 条足够。 */
export async function listArticles(db: SQLiteDatabase, limit = 100): Promise<Article[]> {
  const rows = await db.getAllAsync<Row>(
    `SELECT ${COLS} FROM article ORDER BY created_at DESC, id DESC LIMIT ?`,
    [limit]
  );
  return rows.map(toArticle);
}

/**
 * 凭一个词找回。
 *
 * 两段查询再合并，而不是一条带 OR 的查询——因为要**词表命中排在正文命中前面**
 * （照网页版 `records.py` 的 `search()` 语义：真的拿它当目标词写过，比正文里碰巧
 * 提过一次更相关）。OR 一条查出来就没法分这两档了。
 */
export async function searchArticles(
  db: SQLiteDatabase,
  query: string,
  limit = 100
): Promise<Article[]> {
  const q = query.trim();
  if (!q) return listArticles(db, limit);

  const inWords = await db.getAllAsync<Row>(
    `SELECT ${COLS} FROM article WHERE words LIKE ? ORDER BY created_at DESC, id DESC LIMIT ?`,
    [`%"${q.toLowerCase()}"%`, limit]
  );
  const inBody = await db.getAllAsync<Row>(
    `SELECT ${COLS} FROM article WHERE body LIKE ? ORDER BY created_at DESC, id DESC LIMIT ?`,
    [`%${q}%`, limit]
  );

  const seen = new Set(inWords.map((r) => r.id));
  return [...inWords, ...inBody.filter((r) => !seen.has(r.id))].map(toArticle);
}

export async function getArticle(db: SQLiteDatabase, id: number): Promise<Article | null> {
  const row = await db.getFirstAsync<Row>(`SELECT ${COLS} FROM article WHERE id = ?`, [id]);
  return row ? toArticle(row) : null;
}

/**
 * 把译文挂到某一篇上。
 *
 * 只有翻译**整篇成功**才会调到这里——失败绝不留半份译文：一次 429 若被写进库，
 * 这篇就会被永久钉成「翻不出来」，用户下次打开看到的是半截中文而不是重试机会。
 */
export async function saveTranslation(
  db: SQLiteDatabase,
  id: number,
  parts: string[]
): Promise<void> {
  await db.runAsync(`UPDATE article SET translation = ?, translated_at = ? WHERE id = ?`, [
    JSON.stringify(parts),
    new Date().toISOString(),
    id,
  ]);
}

/**
 * 历史页用的取数 hook。
 *
 * `active` 由 Shell 传进来（当前是不是历史 tab）：三页同时挂载、只切 display，
 * 所以没有「进入页面」这个事件可用；靠 `active` 变 true 来重读，生成完切过来就能看到新篇。
 */
export function useArticles(active: boolean, limit = 100) {
  const db = useStudyDb();
  const [items, setItems] = useState<Article[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [rev, setRev] = useState(0);

  useEffect(() => {
    if (!active) return;
    let alive = true;
    setLoading(true);
    const q = query.trim();
    // 边打字边查库没必要每个字符都打一次：有关键词时停手 300ms 再查
    const timer = setTimeout(
      () => {
        void (async () => {
          try {
            const rows = q ? await searchArticles(db, q, limit) : await listArticles(db, limit);
            if (alive) {
              setItems(rows);
              setError(null);
            }
          } catch (e: unknown) {
            if (alive) setError(String(e));
          } finally {
            if (alive) setLoading(false);
          }
        })();
      },
      q ? 300 : 0
    );
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [db, active, query, rev, limit]);

  const reload = useCallback(() => setRev((n) => n + 1), []);

  return { items, loading, error, query, setQuery, reload };
}
