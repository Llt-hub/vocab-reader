/**
 * 导出用的纯文本拼装：不改内容，只决定"文件里长什么样"。
 *
 * 与落盘/分享分开：这个文件不 import 任何 Expo 模块，可以在 node 里直接跑用例；
 * `exportFile.native.ts` / `exportFile.web.ts` 只管"把字符串变成手机上的文件"。
 *
 * 与网页版 `src/export.py` 的差异只有一处：**不加 `.md`**。手机上没有 Markdown
 * 阅读器，`.md` 点开是一屏 `#` 和 `**`，用户会以为文件坏了；网页版自己也写着
 * 「第二颗是给电脑用的」。
 */
import type { Word } from "./types";

/** 列表与导出里用的短标签（与「生成」页的档位文案同一套意思，只是不带括号）。 */
export const LEVEL_SHORT: Record<string, string> = {
  AUTO: "不设水平",
  CET4: "四级",
  CET6: "六级",
};

export const SOURCE_SHORT: Record<string, string> = {
  batch: "这一批",
  due: "今天到期",
  wrong: "背错的",
  pick: "自己挑",
};

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/** 文件名用的时间戳：`20261226-1015`。用本地时间——用户找文件时想的是"今天下午那篇"。 */
export function fileStamp(d: Date): string {
  return `${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}-${pad2(d.getHours())}${pad2(
    d.getMinutes()
  )}`;
}

/** 正文开头那行「什么时候、什么文体、用了几个词」。 */
export function headerLine(a: {
  createdAt: Date;
  genre: string;
  level: string;
  wordCount: number;
  used: number;
  words: string[];
}): string {
  const when = `${a.createdAt.getFullYear()}-${pad2(a.createdAt.getMonth() + 1)}-${pad2(
    a.createdAt.getDate()
  )} ${pad2(a.createdAt.getHours())}:${pad2(a.createdAt.getMinutes())}`;
  const level = LEVEL_SHORT[a.level] ?? a.level;
  return `${when} ｜ ${a.genre}·${level} ｜ ${a.wordCount} 词 ｜ 用上 ${a.used}/${a.words.length}`;
}

/** 目标词一行，方便回看"这篇是拿哪些词写的"。 */
export function wordsLine(words: string[]): string {
  return `目标词：${words.join("、")}`;
}

/**
 * 正文 + 可选译文，中间隔 `gap` 个空行。
 *
 * 为什么是 4 个空行而不是网页版的 6：手机上 6 行要滑两屏才看到中文，
 * 4 行已经足够把「正文结束」和「译文开始」分成两个视感不同的段落。
 * 注意 `gap` 个空行需要 `gap + 1` 个换行符（末尾那个换行结束正文最后一行）。
 */
export function withTranslation(plain: string, translation: string, gap = 4): string {
  const body = plain.replace(/\s+$/, "");
  const zh = (translation || "").trim();
  if (!zh) return body + "\n";
  return `${body}\n${"\n".repeat(gap)}${zh}\n`;
}

/** 一篇短文导出的完整内容。 */
export function articleText(a: {
  createdAt: Date;
  genre: string;
  level: string;
  wordCount: number;
  used: number;
  words: string[];
  body: string;
  translation?: string;
}): string {
  const head = [headerLine(a), wordsLine(a.words)].join("\n");
  const body = withTranslation(a.body, a.translation ?? "");
  return `${head}\n\n${body}`;
}

/** CSV 单元格转义：含逗号、引号、换行就整体加引号，内部引号翻倍。 */
function cell(v: string): string {
  const s = v ?? "";
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/**
 * 词表 CSV 四列（单词 / 音标 / 词性 / 释义）。
 *
 * 表头用中文——文件是要发给别人、或者在手机上用 WPS 打开的，
 * `phonetic` 这种词看不懂的人比看得懂的多。
 *
 * 开头加 UTF-8 BOM：安卓上的 WPS 与 Excel 拿到**没有 BOM** 的 UTF-8 CSV
 * 会按本地编码解，中文释义直接变成乱码。网页版没这个问题（用户是拿电脑下载的），
 * 手机上必须有。
 */
export function wordsCsv(rows: Word[]): string {
  const lines = ["单词,音标,词性,释义"];
  for (const w of rows) {
    lines.push([cell(w.word), cell(w.phonetic ?? ""), cell(w.pos ?? ""), cell(w.definition ?? "")].join(","));
  }
  return `\uFEFF${lines.join("\n")}\n`;
}

/** 从正文里摘一句当列表概要。 */
export function excerpt(body: string, max = 80): string {
  const one = body.replace(/\s+/g, " ").trim();
  return one.length > max ? `${one.slice(0, max)}…` : one;
}

/** 今天 / 昨天 / 2026-12-24 —— 只有最近两天用相对说法，再早就写日期。 */
export function dayLabel(d: Date): string {
  const key = (x: Date) => `${x.getFullYear()}-${pad2(x.getMonth() + 1)}-${pad2(x.getDate())}`;
  const now = new Date();
  if (key(d) === key(now)) return "今天";
  const y = new Date(now);
  y.setDate(now.getDate() - 1);
  if (key(d) === key(y)) return "昨天";
  return key(d);
}

/** `10:15` */
export function clockLabel(d: Date): string {
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}
