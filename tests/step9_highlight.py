"""阶段 1 第 9 步验收：目标词高亮（纯本地后处理）。

重点验证三件事：
  1. 标的词 == 覆盖率算命中的词（同一套候选形式），不能"加粗了却说漏了"；
  2. 流式分块不能把词切坏（"calc"+"ulated" 也要标成 calculated）；
  3. 落盘文件里是 **加粗**，而 record.article 保持纯文本（补轮 prompt 不能带标记）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import checker, cli, highlight
from src.highlight import ANSI_OFF, ANSI_ON
from src.models import GenParams, GenRecord, VocabPack

TEXT = (
    "The report is analytical, not a full analysis. He calculated the cost, then "
    "calculated it again. A naive reader might call it genuine."
)


def pack_of(words: list[str]) -> VocabPack:
    return VocabPack(words=words, batch_date="2026-12-16", source="paste")


def main() -> int:
    print("1) 三种样式")
    assert highlight.mark(TEXT, ["calculate"], "none") == TEXT
    md = highlight.mark(TEXT, ["calculate"], "markdown")
    assert "**calculated**" in md and md.count("**calculated**") == 2, md
    ansi = highlight.mark(TEXT, ["calculate"], "ansi")
    assert ansi.count(f"{ANSI_ON}calculated{ANSI_OFF}") == 2
    print("  [ok] none 原样、markdown 用 ** **、ansi 用转义序列，两次出现都标")

    print("2) 屈折变化标得上，派生词不误标")
    marked = highlight.mark(TEXT, ["analyse"], "markdown")
    assert "**analytical**" not in marked and "**analysis**" not in marked, marked
    assert "**naive**" in highlight.mark(TEXT, ["naive"], "markdown")
    assert "**genuine**" in highlight.mark(TEXT, ["genuine"], "markdown")
    print("  [ok] analyse 不误标 analytical/analysis；naive / genuine 正常标出")

    print("3) 大小写与标点原样保留")
    out = highlight.mark("Genuine effort, genuine result.", ["genuine"], "markdown")
    assert out == "**Genuine** effort, **genuine** result.", out
    print(f"  [ok] 只加标记，不动原文大小写与标点 → {out}")

    print("4) 标的词与覆盖率命中的词一致")
    words = ["calculate", "naive", "genuine", "resilient", "obscure"]
    report = checker.coverage(TEXT, pack_of(words))
    for word in report.hit:
        assert f"**{word}**" in highlight.mark(TEXT, [word], "markdown") or highlight.mark(
            TEXT, [word], "markdown"
        ) != TEXT, word
    for word in report.miss:
        assert highlight.mark(TEXT, [word], "markdown") == TEXT, word
    print(f"  [ok] hit={report.hit} 都有标记；miss={report.miss} 一个都没标")

    print("5) 流式分块：逐字符喂也不能切坏词")
    words = ["calculate", "naive", "genuine"]
    expected = highlight.mark(TEXT, words, "ansi")
    for step in (1, 2, 3, 7):
        painter = highlight.StreamHighlighter(words, "ansi")
        got = "".join(painter.feed(TEXT[i:i + step]) for i in range(0, len(TEXT), step))
        got += painter.finish()
        assert got == expected, (step, got[:80], expected[:80])
    print("  [ok] 块长 1/2/3/7 拼回来与一次性上色完全相同")

    print("6) 流式样式为 none 时零开销直通")
    painter = highlight.StreamHighlighter(words, "none")
    assert "".join(painter.feed(p) for p in ("a", "b", "c")) == "abc"
    assert painter.finish() == ""
    print("  [ok] style=none 不做匹配，直接返回原文")

    print("7) 落盘是加粗版，record.article 保持纯文本")
    pack = pack_of(["calculate", "naive", "genuine"])
    record = GenRecord(
        id="20261216-test", ts="2026-12-16T00:00:00", pack=pack,
        params=GenParams(), article=TEXT, coverage=1.0, missed=[],
        attempts=1, model="fake", backend="demo_static",
    )
    text = cli.render_markdown(record, note="测试")
    assert "**calculated**" in text and "**naive**" in text, text[:200]
    assert record.article == TEXT
    print("  [ok] 文件里是 **加粗**，内存里的正文仍是纯文本（补轮 prompt 不会带标记）")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
