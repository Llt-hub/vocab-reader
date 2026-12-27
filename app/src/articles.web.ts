/**
 * 生成过的短文——浏览器版：什么都没有。
 *
 * web 上没有 SQLite（`expo-sqlite` 要 WASM + 跨站隔离头），而浏览器只用来在电脑上
 * 看布局，不存记录。签名与 `articles.native.ts` 完全一致，界面代码一行都不用分叉；
 * `supported = false` 让历史页直接显示一句说明，而不是假装空列表。
 *
 * 注意：`tsconfig` 的 `moduleSuffixes` 只有 `[".native", ""]`，所以 tsc **不检查**这个
 * 文件——它只靠 web bundle 能不能打出来验。改这里记得也跑一遍 web bundle。
 */
import type { SQLiteDatabase } from "expo-sqlite";

import type { Article, NewArticle } from "./articles.native";

export const supported = false;

export async function saveArticle(_db: SQLiteDatabase, _a: NewArticle): Promise<number> {
  throw new Error("浏览器里没有 study.db，不能存历史");
}

export async function listArticles(_db: SQLiteDatabase, _limit = 100): Promise<Article[]> {
  return [];
}

export async function searchArticles(
  _db: SQLiteDatabase,
  _query: string,
  _limit = 100
): Promise<Article[]> {
  return [];
}

export async function getArticle(_db: SQLiteDatabase, _id: number): Promise<Article | null> {
  return null;
}

export async function saveTranslation(
  _db: SQLiteDatabase,
  _id: number,
  _parts: string[]
): Promise<void> {
  throw new Error("浏览器里没有 study.db，不能存译文");
}

export function useArticles(_active: boolean, _limit = 100) {
  return {
    items: [] as Article[],
    loading: false,
    error: null as string | null,
    query: "",
    setQuery: (_q: string) => {},
    reload: () => {},
  };
}
