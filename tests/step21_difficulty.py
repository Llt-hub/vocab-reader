"""阶段 8（难度画像）验收脚本：四桶分类、比率口径、降级与空输入。

全部离线：造一份小词库 + 小标签索引，不读仓库里的真数据；最后对真数据做一次冒烟（存在才跑）。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import difficulty, lexicon  # noqa: E402

# 小词库：只放判定要用到的几个词
LEXICON = {
    "words": {
        "abandon": {"pos": "v.", "phonetic": "əˈbændən", "definition": "放弃"},
        "coherent": {"pos": "adj.", "phonetic": "", "definition": "连贯的"},
        "ambiguous": {"pos": "adj.", "phonetic": "", "definition": "模糊的"},
        "zebra": {"pos": "n.", "phonetic": "", "definition": "斑马"},
        "the": {"pos": "art.", "phonetic": "", "definition": "这"},
        "and": {"pos": "conj.", "phonetic": "", "definition": "和"},
        "run": {"pos": "v.", "phonetic": "", "definition": "跑", "lemma": "run"},
        "abandoned": {"pos": "adj.", "phonetic": "", "definition": "被放弃的", "lemma": "abandon"},
    }
}

TAGS = {"source": "test", "cet4": ["abandon", "coherent", "the", "and", "run"], "cet6": ["ambiguous", "abandon"]}


def build(tmp: Path) -> tuple[lexicon.Lexicon, dict, Path]:
    lex_path = tmp / "lexicon.json"
    lex_path.write_text(json.dumps(LEXICON, ensure_ascii=False), encoding="utf-8")
    tags_path = tmp / "tags.json"
    tags_path.write_text(json.dumps(TAGS, ensure_ascii=False), encoding="utf-8")
    return lexicon.load(lex_path, allow_nltk=False), lexicon.exam_tags(tags_path), tags_path


def main() -> int:
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        lex, tags, tags_path = build(tmp)
        assert lex.available and tags is not None

        print("1) 四桶分类与优先级（四级优先）")
        assert difficulty.classify_token("abandon", lex, tags) == "cet4", "同时标四级六级 → 四级"
        assert difficulty.classify_token("ambiguous", lex, tags) == "cet6", "只标六级 → 六级"
        assert difficulty.classify_token("zebra", lex, tags) == "untagged", "在词库、无标签 → untagged"
        assert difficulty.classify_token("zzzzqx", lex, tags) == "unknown", "词库没有 → unknown"
        assert difficulty.classify_token("Abandoned", lex, tags) == "cet4", "词形归一 + 大小写"
        print("  [ok] cet4 / cet6 / untagged / unknown 与大小写、屈折")

        print("2) 比率口径：分母是全部 token，四桶和为 1")
        text = "Abandon the ambiguous zebra and run. Zzzzqx!"
        d = difficulty.profile(text, lex=lex, tags=tags)
        assert d.tokens == 7, f"token 数应为 7（含功能词，不含标点），实际 {d.tokens}"
        assert d.sentences == 2
        assert sum(d.counts.values()) == d.tokens
        assert abs(sum(d.ratios.values()) - 1.0) < 1e-9
        assert d.counts["cet4"] == 4, d.counts  # Abandon / the / and / run，功能词也算（口径：分母是全部 token）
        assert d.counts["cet6"] == 1 and d.counts["untagged"] == 1 and d.counts["unknown"] == 1
        print(f"  counts={d.counts} ratios={ {k: round(v, 3) for k, v in d.ratios.items()} }")

        print("3) 未收录词取样按频次排序、去重")
        d2 = difficulty.profile("qwerty qwerty zzzz", lex=lex, tags=tags)
        assert d2.counts["unknown"] == 3
        assert d2.unknown_sample[0] == "qwerty", d2.unknown_sample
        assert d2.unknown_sample.count("qwerty") == 1, "取样去重"
        print("  [ok] 取样去重并按频次降序")

        print("4) 没有标签索引时：只分两桶，并明说算不出")
        d3 = difficulty.profile("abandon ambiguous zebra", lex=lex, tags={})  # 空 dict = 有对象没数据
        assert not d3.tags_available
        assert d3.counts["cet4"] == 0 and d3.counts["cet6"] == 0
        assert d3.counts["untagged"] == 3, "空标签下都在词库里的词进 untagged，不冒充超纲"
        assert d3.note and "算不出" in d3.note, "必须在 note 里说明算不出，别让人以为四六级是 0%"
        print(f"  [ok] note：{d3.note}")

        print("5) 空文本与纯符号不炸")
        for text in ("", "   ", "!!! ??? ..."):
            d5 = difficulty.profile(text, lex=lex, tags=tags)
            assert d5.tokens == 0 and d5.ratios["unknown"] == 0.0
            assert d5.one_line() == "空文本"
        print("  [ok] 空输入返回零值")

        print("6) 真数据冒烟（存在才跑）")
        real_tags = lexicon.exam_tags(ROOT / "data" / "lexicon" / "tags.json")
        real_lex = lexicon.load()
        if real_tags and real_lex.available:
            d6 = difficulty.profile(
                "The article argues that a coherent plan is more useful than an ambiguous ambition.",
                lex=real_lex,
                tags=real_tags,
            )
            assert d6.tokens > 0 and d6.tags_available
            print(f"  [ok] {d6.one_line()}；未收录取样 {d6.unknown_sample}")
        else:
            print("  [skip] 真词库/真索引不在")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
