"""从已有的考试标签生成背单词用的词书，并单独产一份剔除清单。

为什么不再从 stardict.csv 抽一遍：`data/lexicon/tags.json` 已经是同一份 ECDICT
（MIT，见 THIRD-PARTY-NOTICE.md）tag 列的产物，词名也早就和 `lexicon.json` 对齐了。
只用仓库里这三个 json 就能重建，别人克隆下来不必再放那个 221 MB 的 csv。

为什么词书里只有词名、没有释义：释义在 `lexicon.json` 里本来就有，
复制一份到词书就会出现「改了词库、词书没跟上」的两份真相。
卡片背面一律用 `lexicon.display_rows()` 现查。

为什么剔除清单要单独一个文件：剔词是有判断的（哪些算专名、哪些算错拼），
判断要给得出理由、要能被人逐条回退。词书本身只留结果，理由留在 csv 里。

清洗规则只有三类，且都是「小刀」——
  proper_noun  纯地名/国名/洲名（7 个）。France 这种词备考的人本来就认识，
               放进词书只会让人觉得被当外行。语言/民族/历史形容词
               （German、Spanish、Soviet、Marxist）不算专名，一律保留。
  variant      拼写错误或已被标准形式取代的写法（4 个），
               前提是标准形式已经在四级词集里，剔掉不会凭空缺一个词。

**特意没有做的事**：
  1. 不按词频剔词。实测四级词集里 COCA 排名 > 20000 的有 68 个，
     但翻一眼就知道绝大多数是正常词——frost、bay、bush、grey、honour、lord、
     pearl、eagle、queen、graph、worse、worst。原因很直白：COCA 是美式语料，
     英式拼写（honour / favour / labour / woollen / aluminium / mould / plough /
     storey / cheque）和 bad 的比较级（worse / worst）都被系统性低估。
     按排名剔词会把这些真题里正常出现的词一起删掉。
  2. 不去英美重复对。全表只有 favour/favor、humour/humor 两对，
     为 2 个词引入拼写归一逻辑，比留着它们更麻烦。
  3. 不剔连字符词（up-to-date、well-known、so-called……）。它们没有 COCA 排名
     只是因为统计表按空格分词把连字符拆开了，词本身是完整、常用的。

用法：
  python tools/build_wordbook.py
  python tools/build_wordbook.py --keys cet4 cet6 --out-dir data/study
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

DEFAULT_TAGS = Path("data/lexicon/tags.json")
DEFAULT_OUT_DIR = Path("data/study")
DEFAULT_KEYS = ("cet4", "cet6")

# 词名 → (规则, 理由, 替代形式或 "")
# 只收「明确该剔」的；拿不准的一律留着，理由写在下面的 note 里。
EXCLUDED: dict[str, tuple[str, str, str]] = {
    "africa": ("proper_noun", "洲名，阅读里只作背景信息", ""),
    "atlantic": ("proper_noun", "大洋名，作「大西洋」专名使用", ""),
    "france": ("proper_noun", "国名", ""),
    "germany": ("proper_noun", "国名", ""),
    "india": ("proper_noun", "国名", ""),
    "mediterranean": ("proper_noun", "海域名，作「地中海」专名使用", ""),
    "oceania": ("proper_noun", "洲名，且 COCA 排名 42,429，最冷门的一档", ""),
    "reservior": ("variant", "拼写错误", "reservoir"),
    "uptodate": ("variant", "错误合写", "up-to-date"),
    "reflexion": ("variant", "旧式变体", "reflection"),
    "systematical": ("variant", "少见变体", "systematic"),
}

RULE_LABELS = {"proper_noun": "专名", "variant": "错拼/旧变体"}

NOTE = (
    "ECDICT 的 tag 列标注出的四级词集，不是官方大纲词汇表——同一个词可以同时标四级和六级"
    "（两个标签交集 3,450 词），所以对外只能说「四级词集」，不能说「四级大纲 4,500 词」。"
    "「不在表里」只意味着 ECDICT 没给标签，不等于「不是四级的词」。"
    "词书只存词名（字母序），释义与音标由 lexicon.display_rows() 现查；"
    "排序信号（COCA 排名）由 lexicon.freq_ranks() 现取，都不在词书里复制一份。"
    "剔除的 11 个词见同目录下的 -excluded.csv，逐条带理由，可随时回退。"
)


def load_tags(path: Path) -> dict[str, list[str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {key: [str(w).strip().lower() for w in raw.get(key, []) if str(w).strip()] for key in DEFAULT_KEYS}


def check_exclusions(words: set[str], lexicon_words: set[str]) -> list[str]:
    """被剔的词必须真的在词集里，替换形式若不在词集里要留下提醒。"""
    problems: list[str] = []
    for word, (rule, _reason, replacement) in EXCLUDED.items():
        if word not in words:
            problems.append(f"{word}: 已不在词集里（规则过期，可以删掉这条）")
        if word not in lexicon_words:
            problems.append(f"{word}: 词库里查不到（剔了也没有意义）")
        if rule == "variant" and replacement and replacement not in words:
            problems.append(f"{word}: 替换形式 {replacement} 不在本级词集里，剔掉会缺词")
    return problems


def build(key: str, tagged: list[str], lexicon_words: set[str]) -> tuple[list[str], dict[str, int]]:
    dropped = {w: EXCLUDED[w] for w in tagged if w in EXCLUDED}
    kept = sorted({w for w in tagged if w not in EXCLUDED and w in lexicon_words})
    counts = Counter(rule for rule, _r, _rep in dropped.values())
    return kept, dict(counts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成背单词词书与剔除清单")
    parser.add_argument("--tags", type=Path, default=DEFAULT_TAGS, help="tags.json 路径")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="输出目录")
    parser.add_argument("--keys", nargs="+", default=list(DEFAULT_KEYS), help="要出哪几本词书")
    args = parser.parse_args(argv)

    if not args.tags.exists():
        print(f"找不到 {args.tags}，先跑 tools/build_tags.py", file=sys.stderr)
        return 2

    tags = load_tags(args.tags)
    lexicon_path = Path("data/lexicon/lexicon.json")
    raw = json.loads(lexicon_path.read_text(encoding="utf-8"))
    payload = raw.get("words") if isinstance(raw.get("words"), dict) else raw
    lexicon_words = {str(w).strip().lower() for w in payload if str(w).strip()}

    args.out_dir.mkdir(parents=True, exist_ok=True)
    audit_rows: list[dict[str, str]] = []

    for key in args.keys:
        tagged = tags.get(key) or []
        if not tagged:
            print(f"{key}: tags.json 里没有这个词表，跳过", file=sys.stderr)
            continue
        problems = check_exclusions(set(tagged), lexicon_words)
        kept, counts = build(key, tagged, lexicon_words)

        book = {
            "source": "ECDICT (skywind3000/ECDICT, MIT, Copyright (c) 2017 Linwei)",
            "book": key,
            "label": "四级词集" if key == "cet4" else "六级词集",
            "tagged": len(tagged),
            "count": len(kept),
            "excluded": counts,
            "note": NOTE,
            "words": kept,
        }
        target = args.out_dir / f"{key}.json"
        target.write_text(json.dumps(book, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

        for word, (rule, reason, replacement) in EXCLUDED.items():
            if word in set(tagged):
                audit_rows.append(
                    {
                        "词": word,
                        "规则": rule,
                        "理由": reason,
                        "替代形式": replacement,
                        "替代形式在本级": ("是" if replacement and replacement in set(tagged) else ("—" if not replacement else "否")),
                    }
                )

        size_kb = target.stat().st_size / 1024
        detail = "、".join(f"{RULE_LABELS.get(r, r)} {n}" for r, n in sorted(counts.items()))
        print(f"写出 {target}（{size_kb:.0f} KB）：{book['label']} {len(tagged)} → {len(kept)} 词"
              + (f"（剔 {sum(counts.values())}：{detail}）" if counts else ""))

    if audit_rows:
        audit = args.out_dir / "wordbook-excluded.csv"
        with audit.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(audit_rows[0].keys()))
            writer.writeheader()
            writer.writerows(audit_rows)
        print(f"写出 {audit}（{len(audit_rows)} 行剔除记录）")

    for problem in check_exclusions(set(tags.get("cet4") or []), lexicon_words):
        print(f"提醒：{problem}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
