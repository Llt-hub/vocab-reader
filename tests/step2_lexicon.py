"""阶段 1 第 2 步（词库层）验收脚本。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import lexicon  # noqa: E402

SAMPLE = {
    "analyse": "v. 分析",
    "abandon": {"pos": "v.", "definition": "放弃；抛弃"},
    "analysis": "n. 分析",
    "run": "v. 跑",
    "child": "n. 孩子",
    "go": "v. 去",
    "well-known": "adj. 著名的",
}


def main() -> int:
    print("1) 词库缺失时的降级")
    missing = lexicon.load(Path("__no_such__.json"), allow_nltk=False)
    assert not missing.available
    assert missing.is_word("zzzz") is True, "词库缺失时必须不过滤"
    assert missing.define("analyse") is None
    print("  [ok] available=False，is_word 不拦截（避免整层丢词）")

    print("2) 正常加载与查询")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "lexicon.json"
        path.write_text(json.dumps(SAMPLE, ensure_ascii=False), encoding="utf-8")
        lex = lexicon.load(path, allow_nltk=False)
        assert lex.available and len(lex) == len(SAMPLE)
        assert lex.is_word("analyse")
        assert lex.is_word("Analyse") and lex.is_word("(abandon)")
        assert not lex.is_word("zzzz")
        assert lex.define("abandon") == "放弃；抛弃"
        assert lex.define("analyse") == "v. 分析"
        assert lex.is_word("well-known"), "连字符词整体命中"
        print(f"  [ok] {len(lex)} 词，大小写/标点归一、释义查询正常")

        print("3) 词形归一（规则法，不依赖 nltk）")
        cases = {
            "analysed": "analyse",
            "analyses": "analyse",
            "running": "run",
            "children": "child",
            "went": "go",
            "abandoning": "abandon",
        }
        for src, want in cases.items():
            got = lex.lemma(src)
            assert got == want, f"{src}: 期望 {want}，实际 {got}"
            print(f"  [ok] {src} → {got}")

        print("4) 词形归一（nltk 可用时）")
        lex_nltk = lexicon.load(path, allow_nltk=True)
        print(f"  引擎 = {lex_nltk.lemma_engine}")
        assert lex_nltk.lemma("analysed") == "analyse"
        assert lex_nltk.lemma("children") == "child"
        print("  [ok] 两条路径结果一致")

        print("5) 词库文件损坏时不崩")
        bad = Path(tmp) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        broken = lexicon.load(bad, allow_nltk=False)
        assert not broken.available and broken.is_word("anything")
        print(f"  [ok] source={broken.source}，按缺失处理")

        print("6) 派生词不被误判为屈折")
        assert lex.lemma("analytical") == "analytical", "派生词不应被还原成 analyse"
        print("  [ok] analytical 保持原形（避免假阳性）")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
