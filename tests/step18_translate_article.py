"""整篇一次翻验收（04 §15.9）：按段对齐、段数不符就降级、失败不缓存、绝不硬塞。

全部离线：假后端按脚本返回，把六种情况各走一遍。

验七件事：
- 成功：`[1]…[3]…` 拆成 3 段，与原文一一对应，且只发 **1 次**请求；
- 缓存：同一篇第二次调用 0 次请求；换模型不复用；
- 段数不符：模型只给 2 段 → `ok=False`、`kind=E_FORMAT`、`whole` 带全文、**不写缓存**；
- 格式缺失：完全不打段号 → 同样降级，不猜、不塞进第一段；
- 空 / 英文：`E_EMPTY` / `E_NOT_CHINESE` 各自可辨；
- 失败不缓存：429 之后再调仍真发请求；
- 隔离：只写 translate 目录，不碰 records / usage。
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import translate  # noqa: E402
from src.llm.base import ChatResult, LLMError  # noqa: E402
from src.llm.openai_compat import KIND_EMPTY, KIND_QUOTA, KIND_TIMEOUT  # noqa: E402

PARAS = [
    "When researchers design a new study, they must ensure the hypothesis is coherent.",
    "Once the foundation is set, the team moves to the empirical phase.",
    "She never treated our conversations as a favour, and I treasured them.",
]

GOOD = (
    "[1] 当研究者设计一项新研究时，他们必须确保假设是连贯的。\n\n"
    "[2] 基础一旦打好，团队就进入实证阶段。\n\n"
    "[3] 她从不把我们的谈话当作恩惠，而我很珍惜它们。"
)


class FakeBackend:
    """按脚本返回：每次调用取一条，取完就一直重复最后一条。"""

    name = "fake"

    def __init__(self, script: list[object]) -> None:
        self.script = list(script)
        self.calls: list[list[dict]] = []
        self.timeouts: list[float] = []

    def chat(self, messages, *, timeout=60.0, on_delta=None) -> ChatResult:
        self.calls.append(messages)
        self.timeouts.append(timeout)
        item = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if isinstance(item, Exception):
            raise item
        return ChatResult(text=str(item), backend=self.name, model="fake-model")

    def probe(self):
        raise NotImplementedError


def be(text: str) -> FakeBackend:
    return FakeBackend([text])


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        cache_root = Path(tmp) / "translate"
        kw = dict(provider="qwen", model="qwen3.8-flash", cache_root=cache_root, day="2026-12-18")

        print("1) 成功：一次请求拆成 3 段，与原文一一对应")
        b = be(GOOD)
        r = translate.translate_article(PARAS, backend=b, **kw)
        assert r.ok and len(r.parts) == 3, r
        assert "研究者" in r.parts[0] and "实证" in r.parts[1] and "恩惠" in r.parts[2], r.parts
        assert not r.cached and len(b.calls) == 1, (r.cached, len(b.calls))
        sent = b.calls[0][-1]["content"]
        assert "[1]" in sent and "[3]" in sent, "原文没按段编号发出去，模型无从对齐"
        print(f"  [ok] 3 段对齐，1 次请求；发出去的原文带 [1]–[{len(PARAS)}] 编号")

        print("2) 缓存：同一篇第二次 0 次请求；换模型不复用")
        r2 = translate.translate_article(PARAS, backend=b, **kw)
        assert r2.ok and r2.cached and len(b.calls) == 1, (r2.cached, len(b.calls))
        b2 = be(GOOD)
        translate.translate_article(PARAS, backend=b2, **{**kw, "model": "别的模型"})
        assert len(b2.calls) == 1, "换模型不该命中缓存"
        print("  [ok] 缓存命中 0 请求，换模型重发 1 次")

        print("3) 段数不符：降级为整段展示，不写缓存、不硬塞")
        short = "[1] 第一段译文。\n\n[2] 第二段译文。"
        b3 = be(short)
        r3 = translate.translate_article(PARAS, backend=b3, **{**kw, "day": "2026-12-19"})
        assert not r3.ok and r3.kind == "E_FORMAT", r3
        assert "应有 3 段" in r3.message and "2 段" in r3.message, r3.message
        assert r3.whole == short and not r3.parts, "降级时该保留全文、不该塞进任何一段"
        again = be(short)
        translate.translate_article(PARAS, backend=again, **{**kw, "day": "2026-12-19"})
        assert len(again.calls) == 1, "格式失败被写进了缓存，下一次就永远拿不到好译文"
        print(f"  [ok] {r3.message[:34]}…；不写缓存，下次仍真发")

        print("4) 完全没打段号：一样降级，不猜")
        blob = "当研究者设计研究时，必须确保假设连贯。基础打好后团队进入实证阶段。她从不把谈话当恩惠。"
        b4 = be(blob)
        r4 = translate.translate_article(PARAS, backend=b4, **{**kw, "day": "2026-12-20"})
        assert not r4.ok and r4.kind == "E_FORMAT" and r4.whole == blob, r4
        print("  [ok] 无段号 → E_FORMAT，整段文本只放在 whole 里")

        print("5) 空正文 / 返回英文 各自可辨")
        b5 = be("")
        r5 = translate.translate_article(PARAS, backend=b5, **{**kw, "day": "2026-12-21"})
        assert not r5.ok and r5.kind == KIND_EMPTY, r5
        b6 = be("[1] Researchers design a study.\n[2] Then they collect data.\n[3] She never did.")
        r6 = translate.translate_article(PARAS, backend=b6, **{**kw, "day": "2026-12-21"})
        assert not r6.ok and r6.kind == "E_NOT_CHINESE", r6
        print("  [ok] 空正文 → E_EMPTY；英文 → E_NOT_CHINESE")

        print("6) 429 不写缓存，下次仍真发")
        quota = LLMError(
            KIND_QUOTA, "被限流", raw="429 Too Many Requests", retryable=True
        )
        b7 = FakeBackend([quota, GOOD])
        # network_retries=0：这一轮不重试，先看「失败不写缓存」这条
        r7 = translate.translate_article(
            PARAS, backend=b7, **{**kw, "day": "2026-12-22", "network_retries": 0}
        )
        assert not r7.ok and "限流" in r7.message, r7
        r8 = translate.translate_article(PARAS, backend=b7, **{**kw, "day": "2026-12-22"})
        assert r8.ok and len(b7.calls) == 2, (r8, len(b7.calls))
        print("  [ok] 第一次 429 给原因，第二次真发成功")

        print("7) 空列表不请求；只写 translate，不碰 records / usage")
        empty = translate.translate_article([], backend=be(GOOD), **kw)
        assert not empty.ok and empty.kind == "E_EMPTY", empty
        assert not (Path(tmp) / "records").exists(), "翻译不该创建 records"
        assert not (Path(tmp) / "usage").exists(), "翻译不该碰用量"
        saved = json.loads((cache_root / "2026-12-18.json").read_text(encoding="utf-8"))
        assert len(saved) == 2, f"按段键与整篇键各一条，实际 {len(saved)}"
        print("  [ok] 目录干净；同一文件里整篇键与逐段键互不命中")

        print("8) 单段文章：模型不打段号也收（[1] 可有可无）")
        b9 = be("这是一段单独的中文译文。")
        r9 = translate.translate_article(
            ["A single paragraph."], backend=b9, **{**kw, "day": "2026-12-23"}
        )
        assert r9.ok and r9.parts == ["这是一段单独的中文译文。"], r9
        print("  [ok] 单段不强制 [1]")

        print("9) 长文的等待预算随篇幅放大（固定 30 秒会让长文必然超时）")
        long_paras = [
            " ".join(["word"] * 100) + f" sentence {i}." for i in range(6)
        ]  # 6 段 × 101 词 ≈ 606 词
        budget = translate.article_timeout(long_paras)
        assert budget > translate.DEFAULT_TIMEOUT, f"长文预算没放大：{budget}"
        assert budget <= translate.ARTICLE_TIMEOUT_MAX, f"预算超过上限：{budget}"
        too_long = translate.article_timeout([" ".join(["word"] * 2000)])
        assert too_long == translate.ARTICLE_TIMEOUT_MAX, f"超长文该封顶：{too_long}"
        short = translate.article_timeout(["a few words only"])
        assert short == translate.DEFAULT_TIMEOUT, f"短文不该被放大：{short}"

        named = "\n\n".join(f"[{i}] 第{i}段译文。" for i in range(1, 7))
        b10 = be(named)
        r10 = translate.translate_article(
            long_paras, backend=b10, **{**kw, "day": "2026-12-24"}
        )
        assert r10.ok and len(r10.parts) == 6, r10
        assert b10.timeouts and b10.timeouts[0] == budget, (
            f"发请求用的超时 {b10.timeouts} 与预算 {budget} 不一致"
        )
        print(f"  [ok] 606 词预算 {budget:.0f}s（短文档 30s、上限 {translate.ARTICLE_TIMEOUT_MAX:.0f}s），"
              f"请求确实带的是这个值")

        print("10) 分篇：按篇并发、顺序不乱、单篇失败只影响自己")
        groups = [
            ["Part one has two sentences here. It keeps them short."],
            ["Part two is its own short text.", "And it has a second paragraph."],
            ["Part three closes the batch."],
        ]

        class SlowBackend(FakeBackend):
            """每个请求睡一会儿，并记录「同时有几个 request 在飞」。"""

            def __init__(self, reply, *, delay=0.15, boom=None):
                super().__init__([reply])
                self.delay = delay
                self.lock = threading.Lock()
                self.active = 0
                self.peak = 0
                self.seen: list[str] = []
                self.boom = boom

            def chat(self, messages, *, timeout=60.0, on_delta=None):
                with self.lock:
                    self.active += 1
                    self.peak = max(self.peak, self.active)
                try:
                    self.seen.append(messages[-1]["content"])
                    time.sleep(self.delay)
                    if self.boom and self.boom in messages[-1]["content"]:
                        raise LLMError(KIND_TIMEOUT, "超时了", retryable=False)
                    return ChatResult(
                        text=self.script[0], backend=self.name, model="fake-model"
                    )
                finally:
                    with self.lock:
                        self.active -= 1

        def numbered(n: int) -> str:
            return "\n\n".join(f"[{i}] 第{i}段译文。" for i in range(1, n + 1))

        slow = SlowBackend(numbered(2))
        t0 = time.perf_counter()
        got = translate.translate_parts(
            groups, backend=slow, **{**kw, "day": "2026-12-25"}
        )
        cost = time.perf_counter() - t0
        assert len(got) == 3 and all(r.ok for r in got), got
        assert got[1].parts == ["第1段译文。", "第2段译文。"], got[1].parts
        assert slow.peak >= 2, f"三个请求没并发起来（峰值 {slow.peak}）"
        assert cost < 0.15 * 3, f"总耗时 {cost:.2f}s 接近串行，说明没并发"
        assert len(slow.seen) == 3, f"应发 3 个请求（每篇一个），实际 {len(slow.seen)}"
        for mark in ("Part one", "Part two", "Part three"):
            hits = [s for s in slow.seen if mark in s]
            assert len(hits) == 1, f"{mark} 出现在 {len(hits)} 个请求里，应按篇各发一次"
        print(f"  [ok] 3 篇 3 请求，并发峰值 {slow.peak}，总耗时 {cost:.2f}s（串行需 0.45s）")

        boom = SlowBackend(numbered(1), boom="Part two")
        partial = translate.translate_parts(
            groups, backend=boom, **{**kw, "day": "2026-12-26"}
        )
        assert [r.ok for r in partial] == [True, False, True], [r.ok for r in partial]
        assert "没有回应" in partial[1].message, partial[1].message
        print("  [ok] 第 2 篇超时，第 1、3 篇照常返回（失败按篇隔离）")

        sequential = SlowBackend(numbered(1), delay=0.05)
        translate.translate_parts(
            groups, backend=sequential, max_workers=1, **{**kw, "day": "2026-12-27"}
        )
        assert sequential.peak == 1, f"max_workers=1 时不该并发（峰值 {sequential.peak}）"
        print("  [ok] max_workers=1 退化成顺序发（峰值 1）")

        print("11) 模型自作主张加粗：译文里的 ** 要被抹掉（缓存里的也抹）")
        bold = "[1] **转型**需要**连贯**战略。\n\n[2] 不要**武断**决定。\n\n[3] 让**多元**视角进来。"
        b11 = be(bold)
        r11 = translate.translate_article(PARAS, backend=b11, **{**kw, "day": "2026-12-28"})
        assert r11.ok, r11
        assert not any("*" in p for p in r11.parts), r11.parts
        assert "**转型**" not in "".join(r11.parts) and "转型" in r11.parts[0], r11.parts
        again11 = translate.translate_article(
            PARAS, backend=be(GOOD), **{**kw, "day": "2026-12-28"}
        )
        assert again11.cached and not any("*" in p for p in again11.parts), again11.parts
        print("  [ok] 三个粗体词都还原成纯文字；缓存读回来也没有星号")

    print("\n全部通过：整篇一次翻对齐、降级、缓存、隔离都符合 04 §15.9")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
