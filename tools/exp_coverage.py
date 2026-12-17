"""覆盖率实验台：一次跑一组对照，结果写进 CSV，不落 data/records。

为什么要它：`06` §2.7 只测过 20 / 50 词两个点，而"词数多少会掉覆盖率""拆组值不值""换个体裁还成立吗"
都需要同一套方法重复测，否则结论没法比。这里把变量固定成「词数 / 文体 / 是否拆组 / 是否开思考」，
其余照旧走 `retry.generate()`——也就是产品真实在跑的那条链路，不另写一份生成逻辑。

用法（在本项目根目录，用 .venv 的 python）：

    python tools/exp_coverage.py --exp curve --repeats 3
    python tools/exp_coverage.py --exp genre --repeats 2
    python tools/exp_coverage.py --exp split --repeats 2
    python tools/exp_coverage.py --exp all --repeats 2

每条记录写一行 CSV（默认 data/exp/coverage.csv，已被 .gitignore 的 data/*.csv 覆盖），
跑完会打印按组汇总的表：达标率、平均轮数、平均秒数、平均花费（元）、平均正文词数。
"""

from __future__ import annotations

import argparse
import csv
import random
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import cli, config, models, pricing, retry  # noqa: E402

# 50 个词：抽象词与具体词各占一半，难度大致相当于四六级。顺序固定，取子集时按固定种子打乱，
# 这样"1 个词"不会永远是 ambiguous 这种最好写的词。
WORD_POOL = [
    "ambiguous", "coherent", "empirical", "feasible", "legitimate", "compensate",
    "obscure", "resilient", "inherent", "arbitrary", "controversy", "interpretation",
    "fluctuate", "integrity", "consensus", "implicit", "plausible", "rigorous",
    "subtle", "trivial", "viable", "redundant", "pragmatic", "provisional",
    "reciprocal", "sceptical", "preliminary", "substantial", "tentative", "unanimous",
    "helmet", "cartilage", "treadmill", "invoice", "warehouse", "orchard",
    "ferry", "kettle", "ladder", "whistle", "blanket", "scissors",
    "lantern", "bicycle", "corridor", "balcony", "chimney", "harbour",
    "magnet", "compass",
]

# 实验分组。尺寸刻意包含 1 —— 界面现在允许只贴一个词，得知道一个词能写成什么样。
CURVE_SIZES = [1, 3, 5, 10, 20, 30, 50]
GENRE_NAMES = ["说明", "叙事", "议论", "评论", "对话"]
GENRE_SIZES = [5, 10, 20]

# 设了它就把每次生成的原文存下来，供人工判断"这么短的正文还算不算一段话"
DUMP_DIR: Path | None = None


def pick_words(n: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    pool = list(WORD_POOL)
    rng.shuffle(pool)
    return pool[:n]


def cents(yuan: float | None) -> float:
    return 0.0 if yuan is None else yuan * 100


def run_one(backend, words: list[str], *, genre: str, max_attempts: int, min_coverage: float) -> dict:
    """跑一次生成，返回这一行的全部观测量（含多轮 usage 汇总）。"""
    pack = cli.make_pack(words, "manual", date=datetime.now().strftime("%Y-%m-%d"))
    params = models.GenParams(level="AUTO", genre=genre)
    params.min_coverage = min_coverage

    started = time.perf_counter()
    outcome = retry.generate(pack, params, backend, max_attempts=max_attempts)
    elapsed = time.perf_counter() - started

    if DUMP_DIR is not None:
        # 存原文是为了人读：覆盖率能算，但"读起来是不是一段话"只能眼睛判断。
        DUMP_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{datetime.now().strftime('%H%M%S')}-{genre}-n{len(words)}.md"
        (DUMP_DIR / name).write_text(
            f"# 目标词（{len(words)}）\n\n{'、'.join(words)}\n\n"
            f"# 覆盖率 {outcome.report.rate:.0%} / {outcome.attempts} 轮 / 正文 "
            f"{len(outcome.article.split())} 词\n\n{outcome.article}\n",
            encoding="utf-8",
        )

    prompt_tokens = completion_tokens = 0
    for item in outcome.history:
        usage = item.get("usage") or {}
        if isinstance(usage, dict):
            prompt_tokens += int(usage.get("prompt_tokens") or 0)
            completion_tokens += int(usage.get("completion_tokens") or 0)

    price = pricing.load_prices().get(outcome.model)
    cost = pricing.cost(price, prompt_tokens, completion_tokens)

    return {
        "n_words": len(words),
        "genre": genre,
        "rate": round(outcome.report.rate, 4),
        "hit": len(outcome.report.hit),
        "missed": len(outcome.report.miss),
        "missed_words": " ".join(outcome.report.miss),
        "attempts": outcome.attempts,
        "seconds": round(elapsed, 1),
        "cost_yuan": None if cost is None else round(cost, 6),
        "article_words": len(outcome.article.split()),
        "truncated": outcome.truncated_rounds,
        "model": outcome.model,
    }


def write_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # 字段取所有行的并集：curve / genre 的行没有 group，split 的行有，不能拿第一行当表头。
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        if not exists:
            writer.writeheader()
        writer.writerows(rows)


def summarize(rows: list[dict]) -> None:
    """按 (实验, 词数, 文体) 汇总。达标率 = 覆盖率恰好 100% 的次数占比。"""
    buckets: dict[tuple, list[dict]] = {}
    for row in rows:
        buckets.setdefault((row["exp"], row["n_words"], row["genre"]), []).append(row)

    print(f"\n{'实验':<8}{'词数':>4}  {'文体':<4}{'次数':>4}{'达标率':>8}{'平均轮':>7}"
          f"{'平均秒':>8}{'平均分':>8}{'正文词':>7}")
    for (exp, n, genre), items in sorted(buckets.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        passed = sum(1 for i in items if i["rate"] >= 1.0) / len(items)
        attempts = statistics.mean(i["attempts"] for i in items)
        seconds = statistics.mean(i["seconds"] for i in items)
        costs = cents(statistics.mean(i["cost_yuan"] or 0 for i in items))
        words = statistics.mean(i["article_words"] for i in items)
        print(f"{exp:<8}{n:>4}  {genre:<4}{len(items):>4}{passed:>7.0%}{attempts:>7.1f}"
              f"{seconds:>8.1f}{costs:>8.2f}{words:>7.0f}")


def exp_curve(backend, repeats: int, max_attempts: int, min_coverage: float) -> list[dict]:
    rows: list[dict] = []
    for n in CURVE_SIZES:
        for i in range(repeats):
            words = pick_words(n, seed=1000 * n + i)
            row = run_one(backend, words, genre="说明", max_attempts=max_attempts,
                          min_coverage=min_coverage)
            row.update(exp="curve", repeat=i, seed=1000 * n + i)
            rows.append(row)
            print(f"  curve n={n} #{i + 1} → {row['rate']:.0%} / {row['attempts']} 轮 / "
                  f"{row['seconds']}s / {row['article_words']} 词")
    return rows


def exp_genre(backend, repeats: int, max_attempts: int, min_coverage: float) -> list[dict]:
    rows: list[dict] = []
    for genre in GENRE_NAMES:
        for n in GENRE_SIZES:
            for i in range(repeats):
                words = pick_words(n, seed=2000 * n + i)
                row = run_one(backend, words, genre=genre, max_attempts=max_attempts,
                              min_coverage=min_coverage)
                row.update(exp="genre", repeat=i, seed=2000 * n + i)
                rows.append(row)
                print(f"  genre {genre} n={n} #{i + 1} → {row['rate']:.0%} / "
                      f"{row['seconds']}s / {row['article_words']} 词")
    return rows


def exp_split(backend, repeats: int, max_attempts: int, min_coverage: float) -> list[dict]:
    """50 个词整组 vs 拆 25+25 vs 拆 10×5，看合起来能不能到 100%。"""
    rows: list[dict] = []
    for i in range(repeats):
        words = pick_words(50, seed=3000 + i)

        whole = run_one(backend, words, genre="说明", max_attempts=max_attempts,
                        min_coverage=min_coverage)
        whole.update(exp="split-whole", repeat=i, seed=3000 + i, group="whole")
        rows.append(whole)
        print(f"  split whole #{i + 1} → {whole['rate']:.0%} / {whole['attempts']} 轮 / "
              f"{whole['seconds']}s / 缺 {whole['missed']} 个")

        for size, tag in ((25, "2x25"), (10, "5x10")):
            parts = [words[k:k + size] for k in range(0, len(words), size)]
            merged: list[str] = []
            total_seconds = 0.0
            total_cost = 0.0
            merged_words = 0
            for part in parts:
                sub = run_one(backend, part, genre="说明", max_attempts=max_attempts,
                              min_coverage=min_coverage)
                merged.extend(sub["missed_words"].split())
                total_seconds += sub["seconds"]
                total_cost += sub["cost_yuan"] or 0.0
                merged_words += sub["article_words"]
            row = {
                "n_words": 50, "genre": "说明",
                "rate": round((50 - len(merged)) / 50, 4),
                "hit": 50 - len(merged), "missed": len(merged),
                "missed_words": " ".join(merged),
                "attempts": len(parts),
                "seconds": round(total_seconds, 1),
                "cost_yuan": round(total_cost, 6),
                "article_words": merged_words,
                "truncated": 0,
                "model": whole["model"],
                "exp": f"split-{tag}", "repeat": i, "seed": 3000 + i, "group": tag,
            }
            rows.append(row)
            print(f"  split {tag} #{i + 1} → {row['rate']:.0%}（合并）/ "
                  f"{total_seconds:.1f}s / {len(parts)} 篇 / 缺 {len(merged)} 个")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="覆盖率实验台")
    parser.add_argument("--exp", choices=["curve", "genre", "split", "all"], default="curve")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--min-coverage", type=float, default=1.0)
    parser.add_argument("--think", action="store_true", help="开思考（默认关）")
    parser.add_argument("-p", "--provider", default="")
    parser.add_argument("-m", "--model", default="")
    parser.add_argument("--out", default="data/exp/coverage.csv")
    parser.add_argument("--dump", default="", help="把每次生成的原文存到这个目录，便于人工读")
    args = parser.parse_args()

    global DUMP_DIR
    DUMP_DIR = Path(args.dump) if args.dump else None

    cfg = cli.resolve_config(config.BACKEND_AUTO, provider=args.provider, model=args.model)
    cfg.reasoning_effort = "" if args.think else "none"
    backend = cli.build_backend(cfg.backend, cfg)
    print(f"后端 {backend.name} / 模型 {cfg.model} / 思考 {'开' if args.think else '关'} / "
          f"门槛 {args.min_coverage} / 最多 {args.max_attempts} 轮")

    rows: list[dict] = []
    if args.exp in ("curve", "all"):
        print("\n[词数曲线] 说明体，1→50 词")
        rows += exp_curve(backend, args.repeats, args.max_attempts, args.min_coverage)
    if args.exp in ("genre", "all"):
        print("\n[文体] 说明/叙事/议论/评论/对话 × 5/10/20 词")
        rows += exp_genre(backend, args.repeats, args.max_attempts, args.min_coverage)
    if args.exp in ("split", "all"):
        print("\n[拆组] 50 词：整组 vs 25+25 vs 10×5")
        rows += exp_split(backend, args.repeats, args.max_attempts, args.min_coverage)

    if not rows:
        print("没有产生任何记录。")
        return 1
    write_rows(Path(args.out), rows)
    summarize(rows)
    print(f"\n明细已追加到 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
