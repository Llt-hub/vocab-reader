"""阶段 1 第 3 步验收：checker（覆盖率）+ prompt_builder（渲染）。全部离线，不发请求。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import checker, prompt_builder
from src.models import GenParams, VocabPack
from src.prompt_builder import PROMPT_VERSION


def pack_of(words: list[str]) -> VocabPack:
    return VocabPack(words=words, batch_date="2026-12-16", source="paste")


ARTICLE = (
    "When I first started college, I was naive about how easy it would be to make lasting "
    "connections. My distant attitude kept most classmates away, and I calculated that a "
    "casual friendship could do more harm than good. One rainy afternoon a girl assured me "
    "that she was happy to help, no strings attached. Over the following months I learned to "
    "treasure such genuine kindness. It taught me that meaningful bonds appear when we least "
    "expect them."
)


def main() -> int:
    print("1) 分词与句子切分")
    tokens = checker.tokenize("Well-known books don't lie. It's 2026!")
    assert tokens == ["Well-known", "books", "don't", "lie", "It's"], tokens
    print(f"  [ok] 连字符与撇号保留 → {tokens}")
    assert checker.count_sentences(ARTICLE) == 5, checker.count_sentences(ARTICLE)
    print("  [ok] 句数统计 → 5")

    print("2) 覆盖率：全部命中")
    pack = pack_of(["naive", "lasting", "genuine", "distant", "casual",
                    "calculate", "assured", "treasure", "meaningful"])
    report = checker.coverage(ARTICLE, pack)
    assert report.rate == 1.0 and not report.miss, (report.rate, report.miss)
    print(f"  [ok] rate={report.rate:.0%}，hit={len(report.hit)}")
    assert report.detail["forms"]["calculate"] == ["calculated"], report.detail["forms"]
    print("  [ok] 屈折变化被识别 → calculate ← calculated")
    assert report.detail["forms"]["assured"] == ["assured"]
    print("  [ok] 目标词自带屈折形式也能命中 → assured")

    print("3) 覆盖率：缺词与部分命中")
    pack2 = pack_of(["naive", "obscure", "treasure", "resilient"])
    report2 = checker.coverage(ARTICLE, pack2)
    assert report2.hit == ["naive", "treasure"], report2.hit
    assert report2.miss == ["obscure", "resilient"], report2.miss
    assert abs(report2.rate - 0.5) < 1e-9, report2.rate
    print(f"  [ok] rate={report2.rate:.0%}，miss={report2.miss}")

    print("4) 空文章与空词表不抛异常")
    empty = checker.coverage("", pack)
    assert empty.rate == 0.0 and len(empty.miss) == len(pack.words)
    assert checker.coverage(ARTICLE, pack_of([])).rate == 0.0
    print("  [ok] 空文章 → rate=0；空词表 → rate=0，未抛异常")

    print("5) 派生词不误判（analytical 不得算成 analyse）")
    assert checker.coverage("The report is analytical.", pack_of(["analyse"])).rate == 0.0
    print("  [ok] analytical ≠ analyse")

    print("6) prompt 渲染")
    params = GenParams(level="cet6", genre="科普", min_coverage=0.9)
    messages = prompt_builder.build(pack, params)
    assert [m["role"] for m in messages] == ["system", "user"]
    user = messages[1]["content"]
    assert "1. naive" in user and "9. meaningful" in user
    assert "六级" in user and "220–300 词" in user
    assert "3%" in user
    print("  [ok] 词表带序号、难度/文体/篇幅/词汇下限均渲染")
    assert PROMPT_VERSION == "1"
    print(f"  [ok] PROMPT_VERSION={PROMPT_VERSION}")

    print("7) 档位与参数覆盖")
    advanced = prompt_builder.build(pack, params, preset="advanced")[1]["content"]
    assert "320–450 词" in advanced and "12%" in advanced
    print("  [ok] advanced 档位 → 320–450 词 / 12% 下限")
    tail = prompt_builder.build(pack, GenParams(length_min=120, length_max=160))[1]["content"]
    assert "120–160 词" in tail
    print("  [ok] 显式 length_min/max 覆盖档位默认值")
    try:
        prompt_builder.build(pack, params, preset="nope")
    except ValueError as exc:
        print(f"  [ok] 未知档位被拒 → {exc}")
    else:
        raise AssertionError("未知档位应当报错")

    print("8) 空词表与空缺失词")
    for bad in (lambda: prompt_builder.build(pack_of([]), params),
                lambda: prompt_builder.build_repair(pack, params, ARTICLE, [])):
        try:
            bad()
        except ValueError:
            pass
        else:
            raise AssertionError("应当报 ValueError")
    print("  [ok] 空词表 / 空缺失词都明确报错，不静默返回空 prompt")

    print("9) 局部修复 prompt")
    repair = prompt_builder.build_repair(pack, params, ARTICLE, ["obscure"])[1]["content"]
    assert "obscure" in repair and "只修改必须修改的句子" in repair
    assert ARTICLE in repair
    print("  [ok] 修复 prompt 带上缺失词与原文，并要求局部改动")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
