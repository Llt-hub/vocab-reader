/**
 * 高亮口径对账（TS 侧）：与 `check_highlight.py` 导出的命中序列逐条比对。
 *
 * 为什么必须对账：正文里「哪个词标了底色」和「统计说用上了几个」是同一套判定。
 * 两边只要有一处不一致，用户就会看到「说 12 个全用上，正文里却只有 10 个高亮」。
 *
 * 用法（在 app 目录下）：
 *   npx --yes esbuild scripts/check_highlight.ts --bundle --platform=node --format=cjs \
 *     --outfile=D:\Temp\check_highlight.cjs
 *   node D:\Temp\check_highlight.cjs
 */
import { readFileSync } from "node:fs";

import { candidateForms, segment } from "../src/highlight";

type Hit = { start: number; token: string; word: string };

const FIXTURES = "scripts/fixtures";

const fixture = JSON.parse(readFileSync(`${FIXTURES}/highlight.json`, "utf8")) as {
  text: string;
  words: string[];
};
const expect = (JSON.parse(readFileSync(`${FIXTURES}/highlight.expect.json`, "utf8")) as {
  hits: Hit[];
}).hits;

const pieces = segment(fixture.text, fixture.words);

// 1) 切片必须能原样拼回正文，否则位置就是错的
const rebuilt = pieces.map((p) => p.text).join("");
if (rebuilt !== fixture.text) {
  console.error("✗ 切片拼不回原文——segment() 丢了字符");
  process.exit(1);
}

const got: Hit[] = [];
let pos = 0;
for (const p of pieces) {
  if (p.word) got.push({ start: pos, token: p.text, word: p.word });
  pos += p.text.length;
}

// 2) 命中序列逐条比
const fmt = (h: Hit) => `${h.start}:${h.token}→${h.word}`;
let bad = 0;
const max = Math.max(expect.length, got.length);
for (let i = 0; i < max; i += 1) {
  const a = expect[i];
  const b = got[i];
  if (!a || !b || a.start !== b.start || a.token !== b.token || a.word !== b.word) {
    console.error(`✗ #${i}  Python ${a ? fmt(a) : "（无）"}  ≠  TS ${b ? fmt(b) : "（无）"}`);
    bad += 1;
  }
}

// 3) 规则法的边界也各测一条：两字母原形被 length>=3 过滤掉，是网页版现有行为
const tiny = ["be", "go"].filter((w) => !candidateForms("was").includes(w));
if (tiny.length !== 2) {
  console.error(`✗ 两字母过滤与网页版不一致：${tiny.join(",")} 本应被滤掉`);
  bad += 1;
}

if (bad === 0) {
  console.log(`✓ ${got.length} 处命中与 Python 完全一致（含位置与归属词）`);
  process.exit(0);
}
console.error(`✗ ${bad} 处不一致`);
process.exit(1);
