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
    "abandon": {"pos": "v.", "phonetic": "əˈbændən", "definition": "放弃；抛弃"},
    "coherent": {"pos": "adj.", "phonetic": "  kəuˈhiərənt  ", "definition": "连贯的"},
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

        print("7) 音标被读进 WordEntry，纯字符串写法不受影响")
        entry = lex.get("abandon")
        assert entry is not None and entry.phonetic == "əˈbændən", entry
        assert entry.pos == "v." and entry.definition == "放弃；抛弃"
        # 首尾空格要 strip 掉，否则展示层会拼出 `/  xxx  /` 这种破格式
        assert lex.get("coherent").phonetic == "kəuˈhiərənt", lex.get("coherent")
        # 没有音标字段的老写法（「词: 释义」）不能因为新增字段而报错
        assert lex.get("analyse").phonetic == ""
        print("  [ok] 有音标的读进字段并 strip，字符串写法留空")

        print("8) 四列展示：顺序不变、缺项用 —、连字符不冒充释义")
        rows = lexicon.display_rows(["abandon", "analyse", "run-on", "zzzz"], lex)
        assert [r["词形"] for r in rows] == ["abandon", "analyse", "run-on", "zzzz"]
        assert rows[0]["音标"] == "/əˈbændən/" and rows[0]["词性"] == "v."
        assert rows[0]["中文释义"] == "放弃；抛弃"
        assert set(rows[0]) == {"词形", "音标", "词性", "中文释义"}, set(rows[0])
        assert rows[1]["音标"] == lexicon.DASH and rows[1]["词性"] == lexicon.DASH
        # run-on 整体不在词库里；不能因为拆出 run 就把「跑」当它的释义
        assert rows[2]["中文释义"] == lexicon.DASH, rows[2]
        # 查不到的词也要留一行，否则用户以为漏了词
        assert rows[3]["中文释义"] == lexicon.DASH and rows[3]["词形"] == "zzzz"
        print("  [ok] 4 行 4 列，音标带斜杠，缺项与查不到都显示 " + lexicon.DASH)

        print("9) 词典缺失时展示层也不炸")
        assert lexicon.display_rows(["abandon"], missing) == [
            {"词形": "abandon", "音标": lexicon.DASH, "词性": lexicon.DASH,
             "中文释义": lexicon.DASH}
        ]
        print("  [ok] 空词典只出占位行（界面会在 available=False 时整块不渲染）")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
