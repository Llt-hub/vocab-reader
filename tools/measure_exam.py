"""四六级真题正文的难度标定：给「5000 词外」这把尺子找人话锚点。

用法（仓库根目录）：

    .venv\\Scripts\\python.exe tools\\measure_exam.py
    .venv\\Scripts\\python.exe tools\\measure_exam.py --json out.json

文本不在仓库里：真题原文有版权，转写结果放在 `四六级数据参考\\exam-texts.json`
（该目录已进 `.gitignore`）。本脚本只读它；文件缺失时打印怎么补，不报错退出。

三件事必须做对，否则数字没有意义：

1. **剔除专有名词**。四级·段落匹配里有人名地名星名（Hilde Hoven / Dobsonian / Scorpius /
   Maui / Auckland），词库当然没有——不剔的话「未收录」会从 0.6% 冲到 7.9%，
   读起来像「四级比我们难得多」，其实是专名。
   判据：某个 token 首字母大写、又不是它所在句子的第一个 token。句首大写不算（The / In / But 到处都是）。
2. **按 token 加权合并**，不取各篇百分比的算术平均——短篇会占便宜。
3. **分开报「阅读正文」与「段落匹配」**。段落匹配是 A–O 分段的匹配题文章，句子更长、
   事实密度更高，和一篇连贯短文的读感不是一回事；混在一起会互相糊掉。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import difficulty, lexicon  # noqa: E402

DEFAULT_SRC = ROOT / "四六级数据参考" / "exam-texts.json"

_SENT = re.compile(r"[^.!?]+[.!?]*")
_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")


def strip_proper(text: str) -> tuple[str, list[str]]:
    """去掉句中的大写词（专有名词），返回 (干净文本, 被去掉的词)。

    句首的大写词不动：那里只是一个普通的句首字母，不是专名信号。
    """
    out: list[str] = []
    names: list[str] = []
    for sent in _SENT.findall(text):
        hits = list(_WORD.finditer(sent))
        if not hits:
            out.append(sent)
            continue
        head = hits[0].start()
        buf = sent
        for m in reversed(hits):
            if m.start() != head and m.group(0)[0].isupper():
                names.append(m.group(0))
                buf = buf[: m.start()] + buf[m.end():]
        out.append(buf)
    return "".join(out), names


def measure(src: Path) -> tuple[list[dict], list[tuple[str, dict]]]:
    data = json.loads(src.read_text(encoding="utf-8"))
    lex = lexicon.load(allow_nltk=False)
    tags = lexicon.exam_tags()
    ranks = lexicon.freq_ranks()

    rows: list[dict] = []
    for s in data["samples"]:
        clean, names = strip_proper(s["text"])
        d = difficulty.profile(clean, lex=lex, tags=tags, ranks=ranks)
        rows.append(
            {
                "id": s["id"],
                "label": s["label"],
                "level": s["level"],
                "kind": s["kind"],
                "tokens": d.tokens,
                "proper_names": len(names),
                "avg_sentence_len": round(d.avg_sentence_len, 2),
                "hard_ratio": round(d.hard_ratio, 4),
                "cet4_ratio": round(d.ratios["cet4"], 4),
                "cet6_ratio": round(d.ratios["cet6"], 4),
                "unknown_ratio": round(d.ratios["unknown"], 4),
                "median_rank": d.freq_median_rank,
                "names": sorted(set(names)),
                "_d": d,
            }
        )

    def merge(label: str, pick) -> tuple[str, dict]:
        sel = [r for r in rows if pick(r)]
        tok = sum(r["tokens"] for r in sel)

        def w(key: str) -> float:
            return sum(r["tokens"] * r[key] for r in sel) / tok

        return label, {
            "tokens": tok,
            "hard_ratio": round(w("hard_ratio"), 4),
            "cet4_ratio": round(w("cet4_ratio"), 4),
            "cet6_ratio": round(w("cet6_ratio"), 4),
            "unknown_ratio": round(w("unknown_ratio"), 4),
        }

    groups = [
        merge("四级合计", lambda r: r["level"] == "cet4"),
        merge("六级合计", lambda r: r["level"] == "cet6"),
        merge("四段合计", lambda r: True),
        merge("两篇阅读正文", lambda r: r["kind"] == "reading"),
    ]
    return rows, groups


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--json", type=Path, default=None, help="把结果另存一份 JSON")
    args = ap.parse_args()

    if not args.src.exists():
        print(f"没找到 {args.src}")
        print("这是故意的：真题原文有版权，不随仓库分发。")
        print("自己截图转写一份 exam-texts.json 放进去（结构见本文件 docstring 与 docs/06 §2.55），再跑。")
        return 0

    rows, groups = measure(args.src)

    print(f"{'样本':24}{'词':>5}{'专名':>5}{'句长':>7}{'5000外':>8}{'四级':>7}{'六级':>7}{'未收录':>7}{'中位排名':>8}")
    for r in rows:
        print(
            f"{r['label']:24}{r['tokens']:5d}{r['proper_names']:5d}{r['avg_sentence_len']:7.1f}"
            f"{r['hard_ratio']*100:7.1f}%{r['cet4_ratio']*100:6.1f}%{r['cet6_ratio']*100:6.1f}%"
            f"{r['unknown_ratio']*100:6.1f}%{(r['median_rank'] or 0):8.0f}"
        )

    print()
    for label, g in groups:
        print(
            f"{label:12} 词={g['tokens']:4d}  5000词外={g['hard_ratio']*100:5.1f}%  "
            f"四级={g['cet4_ratio']*100:5.1f}%  六级={g['cet6_ratio']*100:5.1f}%  "
            f"未收录={g['unknown_ratio']*100:4.1f}%"
        )

    if args.json:
        payload = {
            "samples": [{k: v for k, v in r.items() if k != "_d"} for r in rows],
            "groups": {label: g for label, g in groups},
        }
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已写入 {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
