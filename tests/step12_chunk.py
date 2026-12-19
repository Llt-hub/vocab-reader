"""阶段 1 第 12 步验收：分篇（`--chunk`）。

离线，不联网、不花钱：用一个"照抄词表"的假后端，每次调用把该篇的词原样写进正文，
所以覆盖率天然 100%，可以专心验**切法**与**汇总口径**，不掺模型随机性。

验四件事：
- 切法：均分（50 → 17/17/16），不是装满再剩一点；
- 汇总：合起来覆盖率、缺失词、轮数、分篇清单都对；
- 落盘：markdown 里逐篇有标题、有各自的覆盖率；
- 不分篇时行为跟以前完全一样（parts 为空、正文仍是一段）。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import chunks, cli, config  # noqa: E402
from src.llm.base import ChatResult, Diagnosis  # noqa: E402
from src.models import GenRecord  # noqa: E402


class EchoBackend:
    """按调用顺序依次吐出预先切好的词组。不联网。"""

    name = "echo"

    def __init__(self, groups: list[list[str]]) -> None:
        self.groups = [list(g) for g in groups]
        self.calls = 0
        self.deltas: list[str] = []

    def probe(self) -> Diagnosis:
        return Diagnosis(ok=True, message_zh="假后端，不联网")

    def chat(self, messages, *, timeout: float = 60.0, on_delta=None) -> ChatResult:
        group = self.groups[self.calls]
        self.calls += 1
        # 每个词都自己占一句，覆盖率必然 100%，不会触发补轮
        text = "\n\n".join(f"This line mentions {w} once." for w in group)
        self.deltas.append(text)
        if on_delta:
            on_delta(text)
        return ChatResult(text=text, backend="echo", model="echo-1", finish_reason="stop")


def words(n: int) -> list[str]:
    """一批互不包含的英文词（用 NATO 字母表：w01 会被 importer 当成"序号+词"洗掉数字）。"""
    pool = [
        "alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel",
        "india", "juliet", "kilo", "lima", "mike", "november", "oscar", "papa",
        "quebec", "romeo", "sierra", "tango", "uniform", "victor", "whiskey",
        "xray", "yankee", "zulu", "anchor", "balloon", "cactus", "dolphin",
        "engine", "fountain", "garden", "harbour", "island", "jungle",
        "kettle", "lantern", "magnet", "needle", "orchard", "pebble",
        "quarry", "ribbon", "saddle", "tunnel", "umbrella", "village",
        "window", "yellow", "zebra", "basket", "candle", "domino",
        "eagle", "fabric", "glider", "hammer", "invite", "jacket",
    ]
    assert n <= len(pool)
    return pool[:n]


def run_with_fake(
    spec: str, chunk_size: int | None, *, parts: int
) -> tuple[GenRecord, str, list, EchoBackend]:
    """把 cli.run 的后端换成假后端，其余链路（解析、切篇、汇总、落盘）都走真的。

    返回 (记录, 落盘的 markdown 文本, on_part 收到的调用, 假后端)。
    """
    groups = chunks.split_words(cli.parse_words(spec)[0], chunk_size or 0)
    assert len(groups) == parts, groups
    fake = EchoBackend(groups)
    calls: list[tuple[int, int, list[str]]] = []

    old_build, old_resolve = cli.build_backend, cli.resolve_config
    cli.build_backend = lambda name, cfg: fake  # type: ignore[assignment]
    cli.resolve_config = lambda name, **kw: config.LLMConfig(backend="echo")  # type: ignore[assignment]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            record, path, _ = cli.run(
                spec,
                backend_name="echo",
                chunk_size=chunk_size,
                records_dir=Path(tmp),
                on_part=lambda i, total, group: calls.append((i, total, list(group))),
            )
            saved = path.read_text(encoding="utf-8")
    finally:
        cli.build_backend, cli.resolve_config = old_build, old_resolve
    return record, saved, calls, fake


def main() -> int:
    print("1) 切法：均分，不是装满再剩一点；单篇不足 12 词就不拆")
    assert chunks.plan_sizes(50, 17) == [17, 17, 16], chunks.plan_sizes(50, 17)
    assert chunks.plan_sizes(35, 17) == [18, 17], chunks.plan_sizes(35, 17)
    assert chunks.plan_sizes(30, 17) == [15, 15], chunks.plan_sizes(30, 17)
    assert chunks.plan_sizes(25, 17) == [13, 12], chunks.plan_sizes(25, 17)
    assert chunks.plan_sizes(24, 17) == [12, 12], chunks.plan_sizes(24, 17)
    assert chunks.plan_sizes(20, 17) == [20], "20 词拆成 10/10 太碎，应当一篇写完"
    assert chunks.plan_sizes(18, 17) == [18], "18 词拆成 9/9 更碎"
    assert chunks.plan_sizes(17, 17) == [17]
    assert chunks.plan_sizes(3, 17) == [3]
    assert chunks.plan_sizes(0, 17) == []
    assert chunks.plan_sizes(50, 0) == [50], "chunk_size=0 应当等于不分篇"
    assert chunks.split_words(words(5), 0) == [words(5)]
    print("  [ok] 50→17/17/16、35→18/17、30→15/15、25→13/12、20→一篇")

    print("2) describe：一篇时返回空串（界面就不提分篇）")
    assert chunks.describe(chunks.split_words(words(10), 17)) == ""
    assert chunks.describe(chunks.split_words(words(50), 17)) == "3 篇（17/17/16）"
    print("  [ok] 「3 篇（17/17/16）」")

    print("3) 端到端分篇：30 词、每篇 ≤17 → 2 篇，覆盖率合计 100%")
    spec = ", ".join(words(30))
    record, saved, calls, fake = run_with_fake(spec, 17, parts=2)
    assert fake.calls == 2, fake.calls
    assert [c[0] for c in calls] == [1, 2] and all(c[1] == 2 for c in calls), calls
    assert [len(c[2]) for c in calls] == [15, 15], calls
    assert len(record.parts) == 2, record.parts
    assert record.coverage == 1.0 and not record.missed, (record.coverage, record.missed)
    assert record.attempts == 2, record.attempts
    assert all(p["coverage"] == 1.0 for p in record.parts)
    print(f"  [ok] 2 次请求、各 15 词；合计 {record.coverage:.0%}，轮数 {record.attempts}")

    print("4) 落盘 markdown：总账 + 逐篇标题，两篇都在")
    text = saved
    for must in ("- 分篇：2 篇（15/15 词）", "### 第 1 篇", "### 第 2 篇", "覆盖率：100%（30/30）"):
        assert must in text, must
    assert "缺失词：无" in text
    print("  [ok] 有「分篇：2 篇（15/15 词）」，逐篇标题与合计覆盖率都在")

    print("5) 不分篇：行为跟以前一样（parts 为空、正文一段、没有分篇行）")
    record1, saved1, calls1, fake1 = run_with_fake(spec, None, parts=1)
    text1 = saved1
    assert fake1.calls == 1 and len(record1.parts) == 0
    assert "分篇：" not in text1 and "### 第" not in text1, text1[:400]
    assert record1.coverage == 1.0 and record1.attempts == 1
    print("  [ok] 一次请求、无 parts、markdown 不分篇")

    print("6) GenRecord 能存能读，旧记录没有 parts 也能读")
    data = record.to_dict()
    assert len(data["parts"]) == 2
    back = GenRecord.from_dict(data)
    assert [p["index"] for p in back.parts] == [1, 2]
    old = dict(data)
    old.pop("parts")
    assert GenRecord.from_dict(old).parts == []
    print("  [ok] round-trip 正常，缺字段当空列表")

    print("7) 命令行 --chunk 能被解析")
    args = cli.build_parser().parse_args(["--words", "a,b", "--chunk", "17"])
    assert args.chunk == 17
    assert cli.build_parser().parse_args(["--words", "a,b"]).chunk is None
    print("  [ok] --chunk 17 / 不填为 None")

    print("8) 界面：40 词按默认分 3 篇，逐篇覆盖率都渲染出来")
    import logging
    import os

    from src import paths

    os.environ["VOCAB_READER_BACKEND"] = "demo_static"  # 离线示例，不发请求
    logging.getLogger("streamlit").setLevel(logging.ERROR)
    from streamlit.testing.v1 import AppTest

    secrets = Path(tempfile.mkdtemp()) / "empty_secrets.toml"
    secrets.write_text('[llm]\nbackend = "auto"\n', encoding="utf-8")
    paths.SECRETS_FILE = secrets
    # 同 step11：AppTest 点「生成」会把记录写进 paths.RECORDS_DIR，不指走就塞进仓库的 data/records
    paths.RECORDS_DIR = Path(tempfile.mkdtemp()) / "records"

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90).run()
    at.text_area(key="words").set_value(", ".join(words(40))).run()
    # 按标签点：V0.7.41 起「背单词」是第一个 tab，button[0] 已经是「开始这一批」了
    [b for b in at.button if str(b.label) == "生成文章"][0].click().run()
    assert not at.exception, at.exception
    caps = [str(c.value) for c in at.caption]
    assert any(c.startswith("这次会分成 3 篇") for c in caps), caps
    assert any(c.startswith("分篇：3 篇（14/13/13 词）") for c in caps), caps
    assert sum(1 for c in caps if c.startswith(("✅ 第", "⚠️ 第"))) == 3, caps
    print("  [ok] 生成前预告 3 篇，结果区逐篇列了覆盖率")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

