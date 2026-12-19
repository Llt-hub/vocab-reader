"""从 ECDICT 的 stardict.csv 抽考试标签，生成 data/lexicon/tags.json。

为什么单独一个文件、而不是并进 lexicon.json：词库那份是每个进程都要读的 5.5 MB，
而「这批词里有几个六级词」只是界面上的一句提示。分开之后，
不关心这件事的路径（生成、翻译、校验）一个字节都不用多读。

输入：
  Dictionary_Database/stardict.csv（ECDICT，MIT，见 THIRD-PARTY-NOTICE.md）
  data/lexicon/lexicon.json（只取它的词名当白名单：标签只对词库里真实存在的词有意义）

输出：
  data/lexicon/tags.json —— {"source": …, "note": …, "coverage": …, "cet4": [...], "cet6": [...]}

用法：
  python tools/build_tags.py
  python tools/build_tags.py --keys cet4 cet6 ky --out data/lexicon/tags.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

csv.field_size_limit(10 ** 7)

DEFAULT_SRC = Path("Dictionary_Database/stardict.csv")
DEFAULT_LEXICON = Path("data/lexicon/lexicon.json")
DEFAULT_OUT = Path("data/lexicon/tags.json")
DEFAULT_KEYS = ("cet4", "cet6")


def read_lexicon_words(path: Path) -> set[str]:
    """词库里的词名（小写），当标签白名单用。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    payload = raw.get("words") if isinstance(raw.get("words"), dict) else raw
    return {str(word).strip().lower() for word in payload if str(word).strip()}


def collect(src: Path, keep: set[str], keys: tuple[str, ...]) -> tuple[dict[str, set[str]], int]:
    """扫一遍 stardict.csv，按 tag 列收词。返回 ({key: {词}}, 一个考试标签都没有的词数)。"""
    buckets: dict[str, set[str]] = {key: set() for key in keys}
    tagged: set[str] = set()
    with src.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            word = (row.get("word") or "").strip().lower()
            if not word or word not in keep:
                continue
            tags = set((row.get("tag") or "").split())
            if tags:
                tagged.add(word)
            for key in keys:
                if key in tags:
                    buckets[key].add(word)
    return buckets, len(keep) - len(tagged)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 ECDICT 的 stardict.csv 抽考试标签")
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC, help="stardict.csv 路径")
    parser.add_argument("--lexicon", type=Path, default=DEFAULT_LEXICON, help="lexicon.json 路径")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="输出的 tags.json 路径")
    parser.add_argument(
        "--keys",
        nargs="+",
        default=list(DEFAULT_KEYS),
        help="要抽哪些标签（ECDICT 可选：zk gk cet4 cet6 ky toefl ielts gre）",
    )
    args = parser.parse_args(argv)

    if not args.src.exists():
        print(f"找不到 {args.src}，先把 ECDICT 的 stardict.csv 放好（见 THIRD-PARTY-NOTICE.md）", file=sys.stderr)
        return 2
    if not args.lexicon.exists():
        print(f"找不到 {args.lexicon}，先跑 tools/build_lexicon.py", file=sys.stderr)
        return 2

    keep = read_lexicon_words(args.lexicon)
    keys = tuple(dict.fromkeys(args.keys))
    buckets, untagged = collect(args.src, keep, keys)

    payload = {
        "source": "ECDICT (skywind3000/ECDICT, MIT, Copyright (c) 2017 Linwei)",
        "note": (
            "从 stardict.csv 的 tag 列抽出，词名小写；只收 data/lexicon/lexicon.json 里真实存在的词。"
            f"词库 {len(keep)} 词里有 {len(keep) - untagged} 个至少带一个考试标签，"
            f"剩下 {untagged} 个（{untagged / len(keep):.1%}）ECDICT 本来就没标——"
            "所以「不在表里」只意味着没标签，不等于「不是这个考试的词」。"
        ),
        "keys": list(keys),
        "lexicon_words": len(keep),
        "untagged_words": untagged,
        **{key: sorted(buckets[key]) for key in keys},
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    size_kb = args.out.stat().st_size / 1024
    print(f"写出 {args.out}（{size_kb:.0f} KB）：" + "、".join(f"{key} {len(buckets[key])} 词" for key in keys))
    print(f"词库 {len(keep)} 词，{untagged} 个没有任何考试标签（{untagged / len(keep):.1%}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
