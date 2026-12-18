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

    print("6) 三档水平：AUTO 不写水平约束")
    default_params = GenParams(genre="科普")
    assert default_params.level == "AUTO"
    auto_user = prompt_builder.build(pack, default_params)[1]["content"]
    assert "水平：" not in auto_user
    print("  [ok] 默认 AUTO → prompt 里没有水平约束")
    for raw in ("none", "不限", "auto", " "):
        assert GenParams(level=raw).level == "AUTO", raw
    print("  [ok] none / 不限 / 空串 都归一到 AUTO")

    print("7) 四六级是可选项，且以自然度为先")
    cet6 = prompt_builder.build(pack, GenParams(level="cet6"))[1]["content"]
    assert "六级（CET6）" in cet6 and "自然度与水平冲突时，选自然" in cet6
    cet4 = prompt_builder.build(pack, GenParams(level="CET-4"))[1]["content"]
    assert "四级（CET4）" in cet4
    print("  [ok] 六级/四级分别渲染，并写明冲突时以自然度优先")

    print("8) 合理性优先于覆盖率")
    messages = prompt_builder.build(pack, default_params)
    assert "宁可少用一个目标词" in messages[0]["content"]
    assert "做不到就少用" in messages[1]["content"]
    print("  [ok] system 与 user 两处都写了「宁可不写也不要硬塞」")

    print("9) 篇幅不设硬区间，显式值才生效")
    default_user = prompt_builder.build(pack, default_params)[1]["content"]
    assert "不设字数上限" in default_user and "不少于约 200 词" in default_user
    assert "350" not in default_user, "不该再把上限写进 prompt：上限会逼模型压缩内容"
    print("  [ok] 默认不设上限、只留 200 词地板，不再给 350 词上限")
    ranged = prompt_builder.build(pack, GenParams(length_min=300, length_max=200))[1]["content"]
    assert "200–300 词" in ranged
    print("  [ok] 显式 length 生效，且上下限颠倒会自动纠正")
    assert PROMPT_VERSION == "7"
    print(f"  [ok] PROMPT_VERSION={PROMPT_VERSION}（改 prompt 必升版本，旧缓存不能冒充新结果）")

    print("10) 空词表与空缺失词")
    for bad in (lambda: prompt_builder.build(pack_of([]), default_params),
                lambda: prompt_builder.build_repair(pack, default_params, ARTICLE, [])):
        try:
            bad()
        except ValueError:
            pass
        else:
            raise AssertionError("应当报 ValueError")
    print("  [ok] 空词表 / 空缺失词都明确报错，不静默返回空 prompt")

    print("11) 局部修复 prompt")
    repair = prompt_builder.build_repair(pack, default_params, ARTICLE, ["obscure"])[1]["content"]
    assert "obscure" in repair and "只修改必须修改的句子" in repair
    assert "放弃它，不要为此写坏句子" in repair
    assert ARTICLE in repair
    print("  [ok] 修复 prompt 带缺失词与原文，且允许放弃无法自然融入的词")

    print("12) 两种 prompt 末尾都有一句道谢，且不贴在待修原文后面")
    first = prompt_builder.build(pack, default_params)[1]["content"]
    assert first.rstrip().endswith("谢谢。"), first[-60:]
    assert repair.index("谢谢。") < repair.index("原文"), "道谢不能跟在原文后面，否则会被当成正文"
    assert prompt_builder.build_repair(pack, default_params, ARTICLE, ["obscure"])[0] == (
        prompt_builder.build(pack, default_params)[0]
    ), "道谢只加在 user 消息里，system 不必重复"
    print("  [ok] 首轮与补轮都带「谢谢」，位置在指令段末尾")

    print("13) 文体给的是写法约束，而不是一个词")
    seen = {}
    for g in prompt_builder.GENRE_HINTS:
        line = [
            ln for ln in prompt_builder.build(
                pack, GenParams(genre=g)
            )[1]["content"].splitlines() if ln.startswith("文体：")
        ][0]
        assert line.startswith(f"文体：{g}——"), line
        assert len(line) > len(f"文体：{g}——") + 20, f"{g} 的约束太短，等于没说"
        seen[g] = line
    assert "2–4 个自然段" in seen["叙事"], seen["叙事"]
    assert "Name:" in seen["对话"], "对话没给「一句一行」的格式"
    assert "不要写成个人故事" in seen["说明"], "说明没挡住叙事化"
    print(f"  [ok] {len(seen)} 个文体各有写法约束，未收录的退回通用要求")

    print("13b) 句长约束对所有文体生效（V0.7.16：原先只有叙事有）")
    unknown = prompt_builder.build(pack, GenParams(genre="科普"))[1]["content"]
    assert prompt_builder.GENRE_FALLBACK in unknown, "没收录的文体要退回通用要求，不能漏掉这一行"
    for g in list(prompt_builder.GENRE_HINTS) + ["科普"]:
        body = prompt_builder.build(pack, GenParams(genre=g))[1]["content"]
        assert prompt_builder.SENTENCE_HINT in body, f"{g} 缺句长约束"
        assert "12–22 词" in body
        # 只能出现一次：文体行里再写一遍会挤掉别的约束
        assert body.count("12–22 词") == 1, f"{g} 的句长约束重复了"
    print("  [ok] 六种文体（含未收录的文体会退回通用要求）都带「12–22 词」句长上限，且不重复")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

