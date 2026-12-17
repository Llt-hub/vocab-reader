"""Prompt 变体对照：加一条"不许把目标词堆成清单"的约束，到底有没有用。

只测一件事：同一批 50 词、同一模型、同一门槛，加与不加这条约束，读感会不会变好。
读感是主观的，所以除了人读，还算两个客观代理量：
- 每句平均目标词数（越小越不像在点货）；
- "堆词句"数量：一句话里出现 ≥3 个目标词的句子有几处。

用法：
    python tools/exp_prompt.py --repeats 3
    python tools/exp_prompt.py --variant no_enum --repeats 3
"""

from __future__ import annotations

import argparse
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import checker, cli, config, models, pricing, prompt_builder, retry  # noqa: E402
from tools.exp_coverage import WORD_POOL, pick_words  # noqa: E402

# 变体正文：只加两条，不动原有优先级（自然度仍然高于覆盖率）。
# 刻意点出"换场景"而不是"放弃这个词"——放弃会把覆盖率打下来，那就测不出约束本身的效果了。
NO_ENUM_RULE = (
    "另外两条关于用词方式的硬约束：\n"
    "A. 每个目标词都要承担它所在句子的意思，不要把它们罗列成清单，也不要一句里塞好几个；\n"
    "B. 一句话里最多出现两个目标词；如果某个词只能靠列举才放得进去，"
    "说明这个场景不适合它，换一个更适合的场景重写，而不是硬塞。"
)

VARIANTS = {"base": "", "no_enum": NO_ENUM_RULE}


def patch_prompt(extra: str) -> None:
    """把附加约束塞进首轮与补轮的 user 消息。只改实验进程，不动产品代码。"""
    if not extra:
        return
    build, build_repair = prompt_builder.build, prompt_builder.build_repair

    def build_with_rule(pack, params):
        msgs = build(pack, params)
        msgs[1]["content"] += "\n" + extra
        return msgs

    def repair_with_rule(pack, params, article, missing):
        msgs = build_repair(pack, params, article, missing)
        # 补轮的 user 消息以「原文 + 正文」结尾，约束要插在指令段（写作要求之前），不能贴到原文后面
        msgs[1]["content"] = msgs[1]["content"].replace("写作要求", extra + "\n\n写作要求", 1)
        return msgs

    prompt_builder.build = build_with_rule
    prompt_builder.build_repair = repair_with_rule


def sentence_stats(article: str, words: list[str]) -> tuple[float, int]:
    """返回（每句平均目标词数，堆词句数）。堆词句 = 一句里 ≥3 个目标词。"""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", article.strip()) if s.strip()]
    if not sentences:
        return 0.0, 0
    forms = [checker.forms_of(w) for w in words]
    counts: list[int] = []
    for sentence in sentences:
        tokens = checker.tokenize(sentence)
        seen: set[str] = set()
        for token in tokens:
            seen |= checker.forms_of(token)
        counts.append(sum(1 for want in forms if want & seen))
    return round(statistics.mean(counts), 2), sum(1 for c in counts if c >= 3)


def main() -> int:
    parser = argparse.ArgumentParser(description="Prompt 变体对照")
    parser.add_argument("--variant", choices=sorted(VARIANTS), default="")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--seed", type=int, default=3000)
    parser.add_argument("--dump", default="data/exp/prompt")
    args = parser.parse_args()

    cfg = cli.resolve_config(config.BACKEND_AUTO)
    cfg.reasoning_effort = "none"
    backend = cli.build_backend(cfg.backend, cfg)
    names = [args.variant] if args.variant else ["base", "no_enum"]
    words = pick_words(args.n, seed=args.seed)
    dump_dir = Path(args.dump)
    dump_dir.mkdir(parents=True, exist_ok=True)

    print(f"模型 {cfg.model} / {args.n} 词 / 每组 {args.repeats} 次 / 变体 {names}\n")
    results: dict[str, list[dict]] = {name: [] for name in names}
    for name in names:
        patch_prompt(VARIANTS[name])  # 每次重置：base 不附加任何东西
        for i in range(args.repeats):
            pack = cli.make_pack(words, "manual", date=datetime.now().strftime("%Y-%m-%d"))
            params = models.GenParams(level="AUTO", genre="说明")
            params.min_coverage = 1.0
            started = time.perf_counter()
            outcome = retry.generate(pack, params, backend, max_attempts=3)
            seconds = time.perf_counter() - started

            prompt_tokens = completion_tokens = 0
            for item in outcome.history:
                usage = item.get("usage") or {}
                prompt_tokens += int(usage.get("prompt_tokens") or 0)
                completion_tokens += int(usage.get("completion_tokens") or 0)
            cost = pricing.cost(pricing.load_prices().get(outcome.model), prompt_tokens, completion_tokens)

            words_in_article = len(outcome.article.split())
            per_sentence, stacking = sentence_stats(outcome.article, words)
            row = {
                "rate": outcome.report.rate,
                "attempts": outcome.attempts,
                "seconds": round(seconds, 1),
                "cost_yuan": cost,
                "article_words": words_in_article,
                "density": len(words) / max(words_in_article, 1),
                "per_sentence": per_sentence,
                "stacking": stacking,
            }
            results[name].append(row)
            (dump_dir / f"{name}-{i + 1}.md").write_text(
                f"# 变体 {name} / 第 {i + 1} 次\n\n"
                f"覆盖率 {row['rate']:.0%} / {row['attempts']} 轮 / {row['seconds']}s / "
                f"正文 {words_in_article} 词 / 密度 {row['density']:.1%} / "
                f"每句目标词 {per_sentence} / 堆词句 {stacking}\n\n{outcome.article}\n",
                encoding="utf-8",
            )
            print(f"  [{name}] #{i + 1} 覆盖 {row['rate']:.0%} / {row['attempts']} 轮 / "
                  f"{row['seconds']}s / 正文 {words_in_article} 词 / 每句 {per_sentence} 词 / "
                  f"堆词句 {stacking}")

    print(f"\n{'变体':<9}{'达标':>6}{'轮数':>6}{'秒':>7}{'分':>7}{'正文词':>8}"
          f"{'密度':>8}{'每句词':>8}{'堆词句':>7}")
    for name, rows in results.items():
        passed = sum(1 for r in rows if r["rate"] >= 1.0) / len(rows)
        print(f"{name:<9}{passed:>6.0%}{statistics.mean(r['attempts'] for r in rows):>6.1f}"
              f"{statistics.mean(r['seconds'] for r in rows):>7.1f}"
              f"{statistics.mean((r['cost_yuan'] or 0) * 100 for r in rows):>7.2f}"
              f"{statistics.mean(r['article_words'] for r in rows):>8.0f}"
              f"{statistics.mean(r['density'] for r in rows):>8.1%}"
              f"{statistics.mean(r['per_sentence'] for r in rows):>8.2f}"
              f"{statistics.mean(r['stacking'] for r in rows):>7.1f}")
    print(f"\n原文在 {dump_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
