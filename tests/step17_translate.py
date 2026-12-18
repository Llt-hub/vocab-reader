"""中文翻译验收（04 §15）：按段独立调用、缓存、失败给原因、不抛异常。

全部离线，不发一次真实请求：用假后端把「成功 / 限流 / 超时 / 空正文 / 返回英文 / 缓存命中」六种情况各走一遍。

验七件事：
- 成功：汉字译文返回、不抛异常；
- 缓存：同一段第二次调用 **0 次**请求（这是 04 §15.7 第一条判据）；
- 键区分：换模型不复用译文；空段落不进缓存；
- 失败不缓存：429 之后重试仍然真的发请求，而不是拿到一份「翻不出来」的缓存；
- 失败给原因：429 / 超时 / 空正文 / 返回英文，四种 message 各自可辨；
- 重试：retryable 的错误按 network_retries 重试，不可重试的一次就停；
- 隔离：翻译不碰 records、不碰 usage，只写 data/translate（用临时目录顶替）。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import translate  # noqa: E402
from src.llm.base import ChatResult, LLMError  # noqa: E402
from src.llm.openai_compat import (  # noqa: E402
    KIND_EMPTY,
    KIND_QUOTA,
    KIND_TIMEOUT,
)

PARA = (
    "When researchers design a new study, they must first ensure that their "
    "hypothesis is coherent and logically sound."
)


class FakeBackend:
    """按脚本返回：每次调用取一条，取完就一直重复最后一条。"""

    name = "fake"

    def __init__(self, script: list[object]) -> None:
        self.script = list(script)
        self.calls: list[list[dict]] = []

    def chat(self, messages, *, timeout=60.0, on_delta=None) -> ChatResult:
        self.calls.append(messages)
        item = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if isinstance(item, Exception):
            raise item
        return ChatResult(text=str(item), backend=self.name, model="fake-model")

    def probe(self):  # 协议要求，测试里用不到
        raise NotImplementedError


def ok_backend(text: str = "当研究者设计一项新研究时，他们必须先确保假设是连贯且逻辑自洽的。"):
    return FakeBackend([text])


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        cache_root = Path(tmp) / "translate"
        kw = dict(provider="qwen", model="qwen3.8-flash", cache_root=cache_root, day="2026-12-18")

        # ---- 1. 成功 + 缓存命中只发一次请求 ----
        be = ok_backend()
        r1 = translate.translate_paragraph(PARA, backend=be, **kw)
        assert r1.ok and "研究者" in r1.text, r1
        assert not r1.cached and len(be.calls) == 1, (r1.cached, len(be.calls))
        r2 = translate.translate_paragraph(PARA, backend=be, **kw)
        assert r2.ok and r2.cached, r2
        assert len(be.calls) == 1, f"命中缓存后不该再发请求，实际 {len(be.calls)} 次"
        assert (cache_root / "2026-12-18.json").exists()
        print("  [ok] 首译 1 次请求、再点 0 次请求（缓存命中）")

        # ---- 2. 缓存键区分模型与 prompt 版本 ----
        other = ok_backend("研究者在设计新研究时，先要确认假设自洽。")
        r3 = translate.translate_paragraph(
            PARA, backend=other, provider="qwen", model="别的模型", cache_root=cache_root,
            day="2026-12-18",
        )
        assert r3.ok and not r3.cached and len(other.calls) == 1, r3
        k1 = translate.cache_key(PARA, provider="qwen", model="a")
        k2 = translate.cache_key(PARA, provider="qwen", model="b")
        k3 = translate.cache_key(PARA + " ", provider="qwen", model="a")
        assert k1 != k2, "换模型必须换键"
        assert k1 == k3, "首尾空白不该产生不同键"
        print("  [ok] 换模型不复用译文，首尾空白不影响键")

        # ---- 3. 空段落直接判失败，不发请求 ----
        empty_be = ok_backend()
        r4 = translate.translate_paragraph("   \n ", backend=empty_be, **kw)
        assert not r4.ok and "空" in r4.message and not empty_be.calls, r4
        print("  [ok] 空段落不发请求，直接给原因")

        # ---- 4. 限流：给得出原因，且不写缓存 ----
        quota_be = FakeBackend([LLMError(KIND_QUOTA, "被限流或额度不足（HTTP 429）。", retryable=True)])
        day = "2026-12-19"
        r5 = translate.translate_paragraph(PARA, backend=quota_be, cache_root=cache_root, day=day,
                                           provider="qwen", model="qwen3.8-flash")
        assert not r5.ok and "限流" in r5.message, r5
        assert r5.kind == KIND_QUOTA, r5.kind
        cache_file = cache_root / f"{day}.json"
        assert not cache_file.exists() or translate.cache_key(
            PARA, provider="qwen", model="qwen3.8-flash"
        ) not in cache_file.read_text(encoding="utf-8"), "失败不该进缓存"
        # 再点一次仍然真的发请求（缓存没有把这次失败钉死）
        r6 = translate.translate_paragraph(PARA, backend=quota_be, cache_root=cache_root, day=day,
                                           provider="qwen", model="qwen3.8-flash")
        assert not r6.ok and len(quota_be.calls) >= 2, len(quota_be.calls)
        print("  [ok] 429 给出「限流」原因，不写缓存，下次仍会重试")

        # ---- 5. 超时：可重试的按次数重试后才放弃 ----
        to_be = FakeBackend([LLMError(KIND_TIMEOUT, "请求超时。", retryable=True)])
        r7 = translate.translate_paragraph(PARA, backend=to_be, cache_root=cache_root,
                                           day="2026-12-20", provider="qwen", model="m",
                                           network_retries=2, sleep=lambda _s: None)
        assert not r7.ok and "没有回应" in r7.message, r7
        assert len(to_be.calls) == 3, f"retryable 错误应重试到 1+2 次，实际 {len(to_be.calls)}"
        print("  [ok] 超时重试 1+2 次后放弃，提示「30 秒没有回应」")

        # 不可重试的错误一次就停
        auth_be = FakeBackend([LLMError("E_AUTH", "密钥无效。", retryable=False)])
        n_auth = len(auth_be.calls)
        translate.translate_paragraph(PARA, backend=auth_be, cache_root=cache_root,
                                      day="2026-12-20", provider="qwen", model="m",
                                      sleep=lambda _s: None)
        assert len(auth_be.calls) == n_auth + 1, len(auth_be.calls)
        print("  [ok] 密钥类错误不重试，一次就停")

        # ---- 6. 空正文 / 返回英文：能判断，但原因不可知 ----
        r8 = translate.translate_paragraph(PARA, backend=ok_backend("   "), cache_root=cache_root,
                                           day="2026-12-21", provider="qwen", model="m")
        assert not r8.ok and "空内容" in r8.message and r8.kind == KIND_EMPTY, r8
        r9 = translate.translate_paragraph(
            PARA,
            backend=ok_backend("When researchers design a new study, they first make sure it is coherent."),
            cache_root=cache_root, day="2026-12-21", provider="qwen", model="m",
        )
        assert not r9.ok and "不是中文" in r9.message, r9
        print("  [ok] 空正文与「返回英文」各自给出可辨的提示")

        # ---- 7. 译文只落 data/translate，不碰 records / usage ----
        txt = (cache_root / "2026-12-18.json").read_text(encoding="utf-8")
        assert "研究者" in txt
        assert not (Path(tmp) / "records").exists(), "翻译不该创建 records 目录"
        assert not (Path(tmp) / "usage").exists(), "翻译不该碰用量"
        print("  [ok] 只写 translate 缓存，不碰 records / usage")

        # ---- 8. 后端抛出非 LLMError 的意外，也不往上抛 ----
        class Boom:
            name = "boom"

            def chat(self, messages, *, timeout=60.0, on_delta=None):
                raise RuntimeError("协议实现写错了")

            def probe(self):
                raise NotImplementedError

        r10 = translate.translate_paragraph(PARA, backend=Boom(), cache_root=cache_root,
                                            day="2026-12-22", provider="qwen", model="m")
        assert not r10.ok and "意外的错误" in r10.message, r10
        print("  [ok] 非 LLMError 的意外被兜住，仍然只返回一句话")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
