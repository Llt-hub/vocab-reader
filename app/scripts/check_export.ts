/**
 * `exportText.ts` 的口径用例（纯 node，不碰手机、不花 token）。
 *
 * 导出这块最容易出的错是「文件内容看着对、格式全错」：多一个空行、CSV 少一个引号、
 * BOM 丢了、`undefined` 被字符串化写进单元格。这些在真机上只有点开文件才发现，
 * 所以把拼装逻辑单独抽成不依赖 Expo 的纯函数，在这里逐条钉住。
 *
 * 跑法（必须在 app 目录下）：
 *   npx --yes esbuild scripts/check_export.ts --bundle --platform=node --format=cjs --outfile=D:\Temp\check_export.cjs
 *   node D:\Temp\check_export.cjs
 */
import {
  articleText,
  clockLabel,
  dayLabel,
  excerpt,
  fileStamp,
  headerLine,
  wordsCsv,
  wordsLine,
  withTranslation,
  LEVEL_SHORT,
} from "../src/exportText";
import type { Word } from "../src/types";

let checks = 0;
const fails: string[] = [];

function check(name: string, ok: boolean, detail = ""): void {
  checks += 1;
  if (ok) {
    console.log(`  ok   ${name}`);
  } else {
    console.log(`  FAIL ${name}${detail ? `  ${detail}` : ""}`);
    fails.push(name);
  }
}

function eq(name: string, got: unknown, want: unknown): void {
  check(name, JSON.stringify(got) === JSON.stringify(want), `实际 ${JSON.stringify(got)}`);
}

const w = (word: string, pos: string, phonetic: string, definition: string): Word => ({
  word,
  pos,
  phonetic,
  definition,
});

// ---- 1. 正文 + 译文之间的空行 ----
eq("gap=4：正文和译文之间正好 4 个空行（5 个换行）", withTranslation("A", "B", 4), "A\n\n\n\n\nB\n");
eq("gap=6：网页版口径也能拼", withTranslation("A", "B", 6), "A\n\n\n\n\n\n\nB\n");
eq("没译文：只留正文 + 一个换行", withTranslation("A", ""), "A\n");
eq("没译文且译文是空白：同没译文", withTranslation("A", "   \n "), "A\n");
eq("正文尾部多余空白被裁掉（不然会多出空行）", withTranslation("A\n\n  ", "B"), "A\n\n\n\n\nB\n");

// ---- 2. 头行 / 目标词行 ----
const at = new Date(2026, 11, 26, 10, 5, 0);
eq(
  "头行：时间 ｜ 文体·水平 ｜ 词数 ｜ 用上 x/y",
  headerLine({
    createdAt: at,
    genre: "叙事",
    level: "CET4",
    wordCount: 329,
    used: 5,
    words: ["a", "b", "c", "d", "e"],
  }),
  "2026-12-26 10:05 ｜ 叙事·四级 ｜ 329 词 ｜ 用上 5/5"
);
eq("水平 AUTO 显示「不设水平」", headerLine({
  createdAt: at, genre: "议论", level: "AUTO", wordCount: 200, used: 1, words: ["a"],
}).includes("议论·不设水平"), true);
eq("未知水平原样显示，不当成 AUTO", headerLine({
  createdAt: at, genre: "说明", level: "CET8", wordCount: 200, used: 1, words: ["a"],
}).includes("说明·CET8"), true);
eq("目标词用顿号连起来", wordsLine(["abandon", "sow"]), "目标词：abandon、sow");
eq("LEVEL_SHORT 三档齐", Object.keys(LEVEL_SHORT).sort(), ["AUTO", "CET4", "CET6"]);

// ---- 3. 一篇的完整内容 ----
const full = articleText({
  createdAt: at,
  genre: "叙事",
  level: "CET6",
  wordCount: 12,
  used: 2,
  words: ["abandon", "sow"],
  body: "He had to abandon the field.\n\nThen he sowed again.",
  translation: "他只好放弃了那块地。\n\n后来他又播了种。",
});
check("完整内容：头行在正文前", full.startsWith("2026-12-26 10:05 ｜ 叙事·六级 ｜ 12 词 ｜ 用上 2/2\n目标词：abandon、sow\n\n"));
check("完整内容：正文原样保留（段间空行不被吃掉）", full.includes("He had to abandon the field.\n\nThen he sowed again."));
check("完整内容：译文在最后", full.endsWith("他只好放弃了那块地。\n\n后来他又播了种。\n"));
check("完整内容里没有 Markdown 井号", !full.includes("#"));

// ---- 4. CSV ----
const rows: Word[] = [
  w("abandon", "v.", "/əˈbændən/", "放弃，抛弃"),
  w("sow", "v.", "/səʊ/", "播种；散布，传播"), // 含中文逗号，不需要转义
  w("brake", "n.", "/breɪk/", "刹车, 制动器"), // 含英文逗号，必须加引号
  w("quote", "n.", "", '引号"与"缺失'), // 含双引号，必须翻倍
  w("multi", "adj.", "", "第一行\n第二行"), // 含换行，必须整格加引号
];
const csv = wordsCsv(rows);
check("CSV 以 UTF-8 BOM 开头（WPS/Excel 才不乱码）", csv.charCodeAt(0) === 0xfeff);
check("CSV 只有开头一个 BOM", (csv.match(/\uFEFF/g) ?? []).length === 1);
const lines = csv.replace(/^\uFEFF/, "").split("\n").filter((l) => l.length > 0);
eq("CSV 表头是中文四列", lines[0], "单词,音标,词性,释义");
const plainRows = rows.filter((r) => !r.definition.includes("\n"));
eq(
  "CSV 行数 = 1 + 词数（不含带换行的那格）",
  wordsCsv(plainRows).replace(/^\uFEFF/, "").split("\n").filter((l) => l.length > 0).length,
  1 + plainRows.length
);
eq("普通行不加多余引号", lines[1], "abandon,/əˈbændən/,v.,放弃，抛弃");
eq("中文逗号不需要转义（不是分隔符）", lines[2].includes("播种；散布，传播"), true);
eq("英文逗号让整格加引号", lines[3], 'brake,/breɪk/,n.,"刹车, 制动器"');
eq("双引号翻倍", lines[4], 'quote,,n.,"引号""与""缺失"');
check(
  "含换行的单元格被整格引起来（于是这行在 split 后占两行）",
  csv.includes('"第一行\n第二行"') && lines.length === 7,
  JSON.stringify(lines)
);
check("空音标写成空串，不出现 undefined", !csv.includes("undefined"), csv.slice(0, 120));
check("CSV 末尾有换行（不然最后一行在某些工具里丢失）", csv.endsWith("\n"));
eq("空词表只剩表头", wordsCsv([]).replace(/^\uFEFF/, ""), "单词,音标,词性,释义\n");

// ---- 5. 文件名与日期 ----
eq("时间戳 20261226-1005", fileStamp(at), "20261226-1005");
check("时间戳形状固定（按月日时分补零）", /^\d{8}-\d{4}$/.test(fileStamp(new Date(2026, 0, 2, 3, 4))));
eq("凌晨补零：20260102-0304", fileStamp(new Date(2026, 0, 2, 3, 4)), "20260102-0304");
eq("clock 补零", clockLabel(new Date(2026, 11, 26, 9, 7)), "09:07");

const today = new Date();
const yest = new Date();
yest.setDate(today.getDate() - 1);
const before = new Date();
before.setDate(today.getDate() - 2);
eq("今天", dayLabel(today), "今天");
eq("昨天", dayLabel(yest), "昨天");
check("前天写日期而不是「前天」", /^\d{4}-\d{2}-\d{2}$/.test(dayLabel(before)), dayLabel(before));

// ---- 6. 概要 ----
eq("概要把换行压成空格", excerpt("a\n\nb   c"), "a b c");
eq("短文本不加省略号", excerpt("short"), "short");
check("超长截断加省略号", excerpt("x".repeat(100), 80).endsWith("…"));
eq("截断长度按 max 算", excerpt("x".repeat(100), 80).length, 81);

console.log();
if (fails.length > 0) {
  console.log(`FAILED ${fails.length}/${checks}: ${fails.join(", ")}`);
  process.exit(1);
}
console.log(`PASS ${checks}/${checks}`);
