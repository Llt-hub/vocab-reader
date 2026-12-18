"""从 ECDICT 的 stardict.csv 裁剪出 vocab-reader 用的 lexicon.json。

输入：Dictionary_Database/stardict.csv（ECDICT，MIT，见 THIRD-PARTY-NOTICE.md）
输出：data/lexicon/lexicon.json，结构见 src/lexicon.py._parse_entries：
    {"words": {"abandon": {"lemma": "abandon", "pos": "vt./n.", "phonetic": "...", "definition": "..."}}}

筛选规则：
- 词头是单个英文词（小写字母开头，只含字母、连字符、撇号），排除词组、专名缩写符号；
- 有中文释义；
- 有"常见度信号"：tag（zk/gk/cet4/cet6/ky/toefl/ielts/gre）或 collins 星级或 oxford
  或 bnc/frq 词频非 0。按词频裁而不是按 CET 裁：用户粘的词常常超纲，裁掉反而最需要释义。
清洗规则：
- 音标统一为常见 IPA 字符；遇到 ECDICT 里编码损坏的音标（^、\\、?@ 等）直接丢弃该字段，
  宁可空着也不显示乱码；
- 释义按行拆出词性前缀（n. / vt. / a. ...）→ pos 列；去掉 [网络]/[计] 等专业域行
  （有词性行时），释义拼成单行、逗号换分号。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC = ROOT / "Dictionary_Database" / "stardict.csv"
DEFAULT_OUT = ROOT / "data" / "lexicon" / "lexicon.json"

# 词头：单个英文词（允许连字符、撇号），排除词组与符号
_WORD_RE = re.compile(r"^[a-z][a-z'\-]*$")

# 词性缩写归一：ECDICT 的 translation 行首前缀 → 显示用简写
_POS_MAP = {
    "n": "n.", "a": "adj.", "adj": "adj.", "ad": "adv.", "adv": "adv.",
    "v": "v.", "vt": "vt.", "vi": "vi.", "r": "adv.",
    "abbr": "abbr.", "prep": "prep.", "conj": "conj.", "pron": "pron.",
    "num": "num.", "interj": "interj.", "int": "interj.", "pl": "pl.",
    "art": "art.", "aux": "aux.", "vbl": "v.", "pref": "pref.",
}
_POS_LINE = re.compile(r"^([A-Za-z]+)\.\s*(.*)$")
_DOMAIN_LINE = re.compile(r"^\[([^\]]+)\]\s*(.*)$")
_CJK = re.compile(r"[\u4e00-\u9fff]")

# 音标清洗
_PHON_REPLACE = str.maketrans({
    "ә": "ə",  # 西里尔 schwa 混入
    "є": "ɛ", "ε": "ɛ",
    "ʼ": "ˈ", "ˊ": "ˈ", "'": "ˈ",
    ":": "ː",
    ",": "ˌ",
})
# 允许出现在音标里的字符；除此之外视为脏数据
_PHON_BAD = re.compile(r"[^a-zA-Zɑɒɔəɛɜɝɚɪʊʌæʃʒθðŋɡɹɨɵʏʷʰˈˌː̩̃()\- .]")


def clean_phonetic(raw: str) -> str:
    """把 ECDICT 的老式音标（ә'fi:zәbl）洗成常见 IPA；脏数据返回空串。"""
    ph = raw.strip().strip("[]").strip()
    if not ph:
        return ""
    ph = re.split(r"[;；]", ph)[0].strip().lstrip(".").strip()
    # 老式记法里 "ә:" / "ə:" 是长元音 /ɜː/（如 berth = bɜːθ），要先于 ə 的替换处理
    ph = ph.replace("ә:", "ɜː").replace("ə:", "ɜː")
    ph = ph.translate(_PHON_REPLACE)
    ph = re.sub(r"^[,.\-]+", "ˌ", ph)
    ph = re.sub(r"\s+", " ", ph)
    if _PHON_BAD.search(ph):
        return ""
    return ph


def clean_meaning(text: str) -> str:
    """释义统一成单行：逗号/分号换“；”，去首尾标点。"""
    s = text.strip()
    s = re.sub(r"[,，;；]\s*", "；", s)
    s = re.sub(r"；{2,}", "；", s)
    return s.strip("； ")


def parse_translation(raw: str) -> tuple[str, str]:
    """把 ECDICT 的 translation 拆成 (pos, definition)。"""
    lines = [ln.strip() for ln in raw.replace("\\n", "\n").splitlines() if ln.strip()]
    if not lines:
        return "", ""
    senses: list[tuple[str, str]] = []
    extras: list[str] = []
    domains: list[str] = []
    for ln in lines:
        m = _DOMAIN_LINE.match(ln)
        if m:
            body = m.group(2).strip()
            if body:
                domains.append(body)
            continue
        m = _POS_LINE.match(ln)
        if m and m.group(1).lower() in _POS_MAP:
            body = clean_meaning(m.group(2))
            if body:
                senses.append((_POS_MAP[m.group(1).lower()], body))
            continue
        extras.append(ln)

    if senses:
        pos_list: list[str] = []
        def_list: list[str] = []
        for label, body in senses:
            if label not in pos_list:
                pos_list.append(label)
            def_list.append(body)
        return "/".join(pos_list), clean_meaning("；".join(def_list))

    if extras:
        return "", clean_meaning("；".join(extras))
    return "", clean_meaning("；".join(domains))


def parse_lemma(word: str, exchange: str) -> str:
    """把 exchange 里的 0:base（词形变化的主词原形）提出来当 lemma。"""
    for part in exchange.split("/"):
        if part.startswith("0:"):
            base = part[2:].strip().lower()
            if base and base != word and _WORD_RE.match(base):
                return base
    return word


def is_common(row: dict[str, str]) -> bool:
    return bool(
        row["tag"].strip()
        or row["collins"].strip()
        or row["oxford"].strip()
        or row["bnc"].strip() not in ("", "0")
        or row["frq"].strip() not in ("", "0")
    )


def build(src: Path) -> tuple[dict[str, dict[str, str]], dict[str, int]]:
    words: dict[str, dict[str, str]] = {}
    stats = {"rows": 0, "kept": 0, "with_phonetic": 0, "phonetic_dropped": 0, "with_pos": 0}
    with src.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            stats["rows"] += 1
            raw_word = row["word"].strip()
            word = raw_word.lower()
            if not _WORD_RE.match(word):
                continue
            if not is_common(row):
                continue
            pos, definition = parse_translation(row["translation"])
            if not definition or not _CJK.search(definition):
                continue
            if word in words:
                continue

            phonetic_raw = row["phonetic"].strip()
            phonetic = clean_phonetic(phonetic_raw) if phonetic_raw else ""
            if phonetic:
                stats["with_phonetic"] += 1
            elif phonetic_raw:
                stats["phonetic_dropped"] += 1
            if pos:
                stats["with_pos"] += 1

            entry: dict[str, str] = {}
            lemma = parse_lemma(word, row["exchange"].strip())
            if lemma != word:
                entry["lemma"] = lemma
            if pos:
                entry["pos"] = pos
            if phonetic:
                entry["phonetic"] = phonetic
            entry["definition"] = definition
            words[word] = entry
    # lemma 必须指向词库里真实存在的词：ECDICT 的 exchange 偶尔给出不存在的原形
    # （如 persevering → 0:persever），这种 lemma 删掉，让 _parse_entries 回落成自身
    for entry in words.values():
        lemma = entry.get("lemma")
        if lemma and lemma not in words:
            del entry["lemma"]
    stats["kept"] = len(words)
    return words, stats


def main() -> int:
    ap = argparse.ArgumentParser(description="从 ECDICT stardict.csv 生成 data/lexicon/lexicon.json")
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    if not args.src.exists():
        print(f"找不到 {args.src}，先把 ECDICT 的 stardict.csv 放好（见 THIRD-PARTY-NOTICE.md）", file=sys.stderr)
        return 1

    words, stats = build(args.src)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"source": "ECDICT (skywind3000/ECDICT, MIT)", "words": dict(sorted(words.items()))}
    args.out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    size_mb = args.out.stat().st_size / 1024 / 1024
    print(f"写出 {args.out}（{len(words)} 词，{size_mb:.2f} MB）")
    print(
        f"行数 {stats['rows']} → 保留 {stats['kept']}；"
        f"带音标 {stats['with_phonetic']}，音标损坏已丢弃 {stats['phonetic_dropped']}，带词性 {stats['with_pos']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())