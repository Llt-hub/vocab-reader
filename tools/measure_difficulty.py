"""量一批文本的难度画像（`04` §14.6 的基线测量）。

三种用法：

  # 1) 一篇文章：直接看
  python tools/measure_difficulty.py --text-file some.md

  # 2) 一批记录：默认只算真实生成的（跳过「离线示例，非本次生成」）
  python tools/measure_difficulty.py --records data/records

  # 3) 贴几段真题/别人的产出当对照
  python tools/measure_difficulty.py --text-file cet4.txt --text-file cet6.txt

输出：每篇一行摘要 + 汇总（token 加权与中位数两个口径），`--json` 出机器可读版。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import checker, difficulty, lexicon, records  # noqa: E402


def collect_records(folder: Path, *, include_demo: bool) -> list[tuple[str, str]]:
    """从 data/records 里取正文。默认跳过离线示例（它们不是模型写的，进了基线就是脏数据）。

    用 `records.article()` 而不是 `body()`：body 会把「- 词表：tentative, cite, site…」也留下，
    那批目标词本身就是「5000 词外」的分子，混进分母把 11 篇的均值从 8.6% 抬到 11.4%
    （2026-12-19 发现，见 `docs/06` §2.55）。同一篇在结果页与基线表里必须是一个数。
    """
    out: list[tuple[str, str]] = []
    for path in sorted(folder.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        meta = records.parse(path)
        if meta is None:
            continue
        head = text.split("## 正文", 1)[0]
        if not include_demo and "离线示例" in head:
            continue
        body = records.article(text)
        if body.strip():
            out.append((path.stem, body))
    return out


def summarize(name: str, items: list[tuple[str, difficulty.Difficulty]], *, weighted: bool) -> dict:
    if not items:
        return {"name": name, "docs": 0}
    keys = difficulty.LEVELS
    if weighted:
        total = sum(d.tokens for _, d in items)
        ratios = {
            key: (sum(d.counts[key] for _, d in items) / total if total else 0.0) for key in keys
        }
        basis = "token 加权"
    else:
        ratios = {key: statistics.median(d.ratios[key] for _, d in items) for key in keys}
        basis = "中位数"
    return {
        "name": name,
        "docs": len(items),
        "basis": basis,
        "tokens": sum(d.tokens for _, d in items),
        "avg_tokens": round(statistics.mean(d.tokens for _, d in items), 1),
        "avg_sentence_len": round(statistics.mean(d.avg_sentence_len for _, d in items), 2),
        "ratios": {key: round(value, 4) for key, value in ratios.items()},
        "hard_ratio": (
            round(1 - sum(d.freq_counts["top2000"] + d.freq_counts["top5000"] for _, d in items) / total, 4)
            if weighted and total else
            round(statistics.median(d.hard_ratio for _, d in items), 4)
        ),
        "median_rank": round(statistics.median(d.freq_median_rank for _, d in items if d.freq_median_rank), 1)
        if any(d.freq_median_rank for _, d in items) else None,
        "unknown_top": [
            word
            for word, _ in sorted(
                (
                    (word, sum(d.unknown_sample.count(word) for _, d in items))
                    for word in {w for _, d in items for w in d.unknown_sample}
                ),
                key=lambda kv: (-kv[1], kv[0]),
            )[:10]
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="量一批文本的难度画像（词汇层）")
    parser.add_argument("--records", type=Path, default=ROOT / "data" / "records", help="记录目录")
    parser.add_argument("--text-file", type=Path, action="append", default=[], help="额外文本文件（可多次）")
    parser.add_argument("--include-demo", action="store_true", help="把离线示例也算进来（不建议）")
    parser.add_argument("--json", type=Path, default=None, help="把结果写成 JSON")
    args = parser.parse_args(argv)

    lex = lexicon.load()
    tags = lexicon.exam_tags()
    ranks = lexicon.freq_ranks()
    if tags is None:
        print("提示：没有 data/lexicon/tags.json，四六级占比算不出（先跑 tools/build_tags.py）", file=sys.stderr)
    if ranks is None:
        print("提示：没有 data/lexicon/freq.json，词频维度算不出（先跑 tools/build_freq.py）", file=sys.stderr)

    groups: list[tuple[str, list[tuple[str, difficulty.Difficulty]]]] = []

    ours = collect_records(args.records, include_demo=args.include_demo) if args.records.exists() else []
    groups.append(("本项目生成（真实请求）", [(name, difficulty.profile(text, lex=lex, tags=tags, ranks=ranks)) for name, text in ours]))

    for path in args.text_file:
        if not path.exists():
            print(f"跳过（不存在）：{path}", file=sys.stderr)
            continue
        text = path.read_text(encoding="utf-8")
        groups.append((f"文本：{path.name}", [(path.stem, difficulty.profile(text, lex=lex, tags=tags, ranks=ranks))]))

    for name, items in groups:
        print(f"\n=== {name}：{len(items)} 篇 ===")
        for stem, d in items[:40]:
            print(f"  {stem}  {d.one_line()}")
        if len(items) > 40:
            print(f"  ……另 {len(items) - 40} 篇略")
        if items:
            # 只看未收录里最扎眼的那几个词：专名/错拼/超纲，八成在这里
            sample = sorted({w for _, d in items for w in d.unknown_sample})
            print(f"  未收录词取样：{'、'.join(sample[:15])}")
            if not lex.available:
                print("  ⚠️ 词库没加载上，untagged/unknown 的划分不可信")

    report = {
        "tagged_words": (len(tags["cet4"]) + len(tags["cet6"])) if tags else 0,
        "groups": [
            summarize(name, items, weighted=True) for name, items in groups
        ] + [
            summarize(name + "（中位数口径）", items, weighted=False) for name, items in groups
        ],
    }

    print("\n=== 汇总（token 加权 / 中位数两个口径）===")
    for block in report["groups"]:
        if not block.get("docs"):
            continue
        r = block["ratios"]
        print(
            f"{block['name']}：{block['docs']} 篇，平均 {block['avg_tokens']} 词，平均句长 {block['avg_sentence_len']}"
            f" → 四级 {r['cet4']:.1%} / 六级 {r['cet6']:.1%} / 无标签 {r['untagged']:.1%} / 未收录 {r['unknown']:.1%}"
            + (f" · 5000 词外 {block['hard_ratio']:.1%}" if block.get("hard_ratio") is not None else "")
        )

    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n写出 {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
