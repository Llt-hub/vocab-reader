"""从 ECDICT 的 `stardict.csv` 抽出词频排名，生成 `data/lexicon/freq.json`。

为什么单独一份、不并进 `lexicon.json`：那份 5.5 MB 每个进程都要读，而词频只在「结果页算难度」时用一次；
和 `tags.json` 同样处理——按需加载，文件不在就不显示那一项。

用的列：`frq`（ECDICT 注释为 COCA 词频排名，数字越小越常用）。实测 `lexicon.json` 里 58,185 个词
**全部**都有 bnc 与 frq，所以不缺行；真缺了某一列就退回另一列，两列都没有就不收。

用法：
    python tools/build_freq.py                       # 默认读 Dictionary_Database/stardict.csv
    python tools/build_freq.py --rank bnc            # 换成 BNC 排名
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC = ROOT / "Dictionary_Database" / "stardict.csv"
DEFAULT_LEXICON = ROOT / "data" / "lexicon" / "lexicon.json"
DEFAULT_OUT = ROOT / "data" / "lexicon" / "freq.json"

RANKS = ("frq", "bnc")


def read_lexicon_words(path: Path) -> set[str]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    words = payload.get("words", payload)
    return {str(w).lower() for w in words}


def collect(src: Path, words: set[str], rank_key: str = "frq") -> dict[str, int]:
    """词名（小写）→ 排名整数。只收词库里真实存在的词。"""
    out: dict[str, int] = {}
    with Path(src).open(encoding="utf-8", errors="ignore", newline="") as handle:
        for row in csv.DictReader(handle):
            word = (row.get("word") or "").strip()
            if not word:
                continue
            key = word.lower()
            if key not in words:
                continue
            rank = None
            for column in (rank_key, *[r for r in RANKS if r != rank_key]):
                raw = (row.get(column) or "").strip()
                if raw.isdigit() and int(raw) > 0:
                    rank = int(raw)
                    break
            if rank is not None:
                out[key] = rank
    return out


def band(rank: int) -> str:
    if rank <= 2000:
        return "top2000"
    if rank <= 5000:
        return "top5000"
    if rank <= 10000:
        return "top10000"
    return "rare"


def main() -> int:
    parser = argparse.ArgumentParser(description="生成词频排名索引")
    parser.add_argument("--src", default=str(DEFAULT_SRC))
    parser.add_argument("--lexicon", default=str(DEFAULT_LEXICON))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--rank", default="frq", choices=RANKS, help="主用哪一列（缺了退回另一列）")
    args = parser.parse_args()

    words = read_lexicon_words(Path(args.lexicon))
    ranks = collect(Path(args.src), words, args.rank)
    if not ranks:
        print("没收到任何词频，检查 --src / --lexicon 路径")
        return 1

    counts: dict[str, int] = {}
    for rank in ranks.values():
        counts[band(rank)] = counts.get(band(rank), 0) + 1

    payload = {
        "source": "ECDICT (skywind3000/ECDICT, MIT) — stardict.csv 的 frq 列（COCA 排名）",
        "note": "数字越小越常用；只收 data/lexicon/lexicon.json 里存在的词；词名全部小写",
        "rank_key": args.rank,
        "banks": {"top2000": "≤2000", "top5000": "2001–5000", "top10000": "5001–10000", "rare": ">10000"},
        "counts": counts,
        "lexicon_words": len(words),
        "ranked_words": len(ranks),
        "words": dict(sorted(ranks.items())),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    size_kb = out.stat().st_size / 1024
    print(f"{out}  {size_kb:.0f} KB")
    print(f"词库 {len(words):,} 词，有排名 {len(ranks):,}")
    for key in ("top2000", "top5000", "top10000", "rare"):
        n = counts.get(key, 0)
        print(f"  {key:9s} {n:6,}  {n / len(ranks):5.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
