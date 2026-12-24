/**
 * 对账用（App 侧）：把同一份事件流水喂给 `src/fsrs.ts`，和 Python 的结果逐词比。
 *
 * 这是 M1 判据④的执行方式 ——「同一个 events.jsonl 喂网页版和 App，到期日必须一致」。
 *
 * 跑法（先跑 Python 侧生成 due.py.json）：
 *
 *     .venv\\Scripts\\python.exe app\\scripts\\check_fsrs.py
 *     npx esbuild app/scripts/check_fsrs.ts --bundle --platform=node --format=cjs --outfile=D:\\Temp\\check_fsrs.cjs
 *     node D:\\Temp\\check_fsrs.cjs            # 在 app/ 目录下跑
 *
 * 为什么不直接 `node x.ts`：源码里的 import 是 RN 风格的无扩展名路径，
 * 需要先打包一次；esbuild 只是本地跑对账，不进 App 依赖。
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { replay, type ReviewEvent } from "../src/fsrs";

const FIX = join("scripts", "fixtures");
const NAME = process.argv[2] ?? "events.json";
const DUE_TOLERANCE_MS = 1000;
const NUM_TOLERANCE = 1e-3;

type PyResult = {
  due: string | null;
  due_ms: number | null;
  stability: number;
  difficulty: number;
};

const events = JSON.parse(readFileSync(join(FIX, NAME), "utf8")) as ReviewEvent[];
const expected = JSON.parse(
  readFileSync(join(FIX, NAME.replace(/\.json$/, "") + ".due.py.json"), "utf8")
) as Record<string, PyResult>;

const mine = replay(events);

let bad = 0;
const words = [...new Set([...Object.keys(expected), ...mine.keys()])].sort();

console.log("word          py_due                      ts_due                      Δms      ΔS       ΔD");
for (const word of words) {
  const py = expected[word];
  const ts = mine.get(word);
  if (!py || !ts) {
    console.log(`${word.padEnd(12)}  缺失：py=${!!py} ts=${!!ts}`);
    bad += 1;
    continue;
  }

  const dt = Math.abs(ts.due.getTime() - (py.due_ms ?? 0));
  const ds = Math.abs(ts.stability - py.stability);
  const dd = Math.abs(ts.difficulty - py.difficulty);
  const ok = dt <= DUE_TOLERANCE_MS && ds <= NUM_TOLERANCE && dd <= NUM_TOLERANCE;
  if (!ok) bad += 1;

  console.log(
    `${word.padEnd(12)}  ${(py.due ?? "-").padEnd(27)} ${ts.due.toISOString().padEnd(27)} ` +
      `${String(dt).padStart(6)}  ${ds.toFixed(5)}  ${dd.toFixed(5)}  ${ok ? "ok" : "✗"}`
  );
}

console.log("");
if (bad === 0) {
  console.log(`一致：${words.length} 个词，到期日与 S/D 全部对上。`);
} else {
  console.log(`不一致：${bad} / ${words.length} 个词。`);
  process.exitCode = 1;
}
