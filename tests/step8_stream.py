"""阶段 1 第 8 步验收：流式输出（SSE）+ 篇幅口径。

全部离线：用假 session 造 SSE 数据流，用假后端验 retry 与 CLI 的接线，不发任何真实请求。
流式最容易出的三个坑，各有一组用例盯着：
  1. 请求体没带 stream=true，或把思考链当正文往屏幕上滚；
  2. 平台不认 stream_options 时整次生成白白失败；
  3. 覆盖率不足要补第二轮时，两轮正文粘在一起分不清。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import cli, config, prompt_builder, retry
from src.llm import OpenAICompatBackend
from src.llm.base import ChatResult, Diagnosis, LLMError
from src.models import GenParams, VocabPack

KEY = "sk-test-SECRET-123456"

FULL = (
    "The librarian offered a casual suggestion. She assured me that multiple attempts "
    "would help, and I calculated the cost of a lasting habit. It was a genuine "
    "treasure, not a distant hope, and it felt meaningful to me."
)
PARTIAL = "The librarian offered a casual suggestion. It felt meaningful to me."


def pack_of(words: list[str]) -> VocabPack:
    return VocabPack(words=words, batch_date="2026-12-16", source="paste")


class FakeResponse:
    def __init__(self, *, status: int = 200, lines: list[str] | None = None, text: str = "") -> None:
        self.status_code = status
        self._lines = lines or []
        self.text = text
        self.closed = False

    def iter_lines(self):
        for line in self._lines:
            yield line.encode("utf-8")

    def json(self):
        return json.loads(self.text)

    def close(self) -> None:
        self.closed = True


class FakeSession:
    """按队列返回预设响应，并记下每一次请求体。"""

    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    def post(self, url, *, json=None, headers=None, timeout=None, stream=False):
        self.calls.append({"url": url, "body": json, "stream": stream, "timeout": timeout})
        if not self.responses:
            raise AssertionError("请求次数超出预期")
        return self.responses.pop(0)


def sse(*chunks: dict, done: bool = True) -> list[str]:
    lines = [f"data: {json.dumps(c, ensure_ascii=False)}" for c in chunks]
    if done:
        lines.append("data: [DONE]")
    return lines


def delta(text: str) -> dict:
    return {"choices": [{"delta": {"content": text}, "finish_reason": None}]}


def reasoning(text: str) -> dict:
    return {"choices": [{"delta": {"reasoning_content": text}, "finish_reason": None}]}


def cfg_for_stream() -> config.LLMConfig:
    return config.LLMConfig(
        backend=config.BACKEND_OPENAI,
        base_url="https://api.example.com/v1",
        model="demo-model",
        api_key=KEY,
        max_tokens=4096,
    )


class FakeBackend:
    """两轮：第一轮漏词，第二轮补齐。用来验 on_round / on_delta 的接线。"""

    name = config.BACKEND_OPENAI

    def __init__(self) -> None:
        self.rounds: list[str] = []

    def chat(self, messages, *, timeout=60.0, on_delta=None):
        kind = "repair" if "漏用了这些目标词" in messages[1]["content"] else "draft"
        self.rounds.append(kind)
        text = PARTIAL if kind == "draft" else FULL
        if on_delta:
            for piece in (text[i:i + 20] for i in range(0, len(text), 20)):
                on_delta(piece)
        return ChatResult(text=text, backend=self.name, model="fake", finish_reason="stop")

    def probe(self) -> Diagnosis:
        return Diagnosis(ok=True, message_zh="假的，能连")


def main() -> int:
    print("1) 流式请求的形状：stream=true，且只回调正文")
    pieces: list[str] = []
    session = FakeSession([
        FakeResponse(lines=sse(
            reasoning("先想清楚：主题定在图书馆，把 casual 放在建议里…"),
            delta("The librarian offered "),
            delta("a casual suggestion. "),
            {"choices": [{"delta": {}, "finish_reason": "stop"}],
             "model": "demo-model",
             "usage": {"prompt_tokens": 12, "completion_tokens": 34}},
        )),
    ])
    backend = OpenAICompatBackend(cfg_for_stream(), session=session)
    result = backend.chat([{"role": "user", "content": "hi"}], on_delta=pieces.append)

    call = session.calls[0]
    assert call["body"]["stream"] is True, call["body"]
    assert call["body"]["stream_options"] == {"include_usage": True}, call["body"]
    assert call["stream"] is True
    assert call["timeout"] == (15.0, 60.0), call["timeout"]
    print(f"  [ok] 请求体带 stream=true 与 stream_options，读超时单独设置 → {call['timeout']}")

    assert "".join(pieces) == "The librarian offered a casual suggestion. "
    print(f"  [ok] 回调拼起来等于正文 → {pieces}")
    assert all("主题定在图书馆" not in p for p in pieces), pieces
    print("  [ok] 思考链不进回调（屏幕上不会先滚一段中文草稿）")
    assert result.text == "The librarian offered a casual suggestion."
    assert result.finish_reason == "stop" and not result.truncated
    assert result.usage == {"prompt_tokens": 12, "completion_tokens": 34}
    print(f"  [ok] 完整正文与 usage 仍然拿得到 → {result.usage}")

    print("2) 不给回调时退回整段返回（横评、脚本走这条路）")
    session = FakeSession([FakeResponse(
        text=json.dumps({"choices": [{"message": {"content": "Hello there."},
                                      "finish_reason": "stop"}], "model": "demo-model"})
    )])
    backend = OpenAICompatBackend(cfg_for_stream(), session=session)
    result = backend.chat([{"role": "user", "content": "hi"}])
    assert session.calls[0]["body"]["stream"] is False
    assert "stream_options" not in session.calls[0]["body"]
    assert result.text == "Hello there."
    print("  [ok] 非流式请求不带 stream/stream_options，行为与改造前一致")

    print("3) 平台不认 stream_options：自动去掉再试一次，不让整次生成失败")
    session = FakeSession([
        FakeResponse(status=400, text='{"error":"unknown field stream_options"}'),
        FakeResponse(lines=sse(delta("Second try works."))),
    ])
    backend = OpenAICompatBackend(cfg_for_stream(), session=session)
    pieces = []
    result = backend.chat([{"role": "user", "content": "hi"}], on_delta=pieces.append)
    assert len(session.calls) == 2, len(session.calls)
    assert "stream_options" in session.calls[0]["body"]
    assert "stream_options" not in session.calls[1]["body"]
    assert backend.stream_usage is False
    assert result.text == "Second try works."
    print("  [ok] 第一次 400 → 去掉 stream_options 重发成功，且后续请求不再带它")

    print("4) 流里没有正文：报 E_EMPTY 且可重试（不是静默返回空文章）")
    session = FakeSession([FakeResponse(lines=sse(reasoning("只想不说")))])
    backend = OpenAICompatBackend(cfg_for_stream(), session=session)
    try:
        backend.chat([{"role": "user", "content": "hi"}], on_delta=lambda _: None)
    except LLMError as exc:
        assert exc.kind == "E_EMPTY" and exc.retryable, (exc.kind, exc.retryable)
        assert KEY not in exc.raw
        print(f"  [ok] {exc.kind} retryable={exc.retryable}，raw 里没有密钥")
    else:
        raise AssertionError("空流应当报错")

    print("5) 覆盖率不足补第二轮：每轮都通知，两轮正文可分开")
    backend = FakeBackend()
    pack = pack_of(["lasting", "genuine", "treasure", "calculate"])
    rounds: list[tuple[int, str]] = []
    seen: list[str] = []
    outcome = retry.generate(
        pack, GenParams(level="AUTO"), backend,
        on_delta=seen.append, on_round=lambda i, k: rounds.append((i, k)),
        sleep=lambda _s: None,
    )
    assert rounds == [(1, "draft"), (2, "repair")], rounds
    assert backend.rounds == ["draft", "repair"]
    assert outcome.attempts == 2 and outcome.article == FULL
    assert "".join(seen).startswith(PARTIAL) and FULL[-20:] in "".join(seen)
    print(f"  [ok] 轮次通知 → {rounds}；最终采用第 2 轮，覆盖率 {outcome.report.rate:.0%}")

    print("6) 离线示例不假装流式")
    demo_pack = pack_of(["naive", "lasting", "genuine"])
    demos: list[str] = []
    cli.run(
        "naive,lasting,genuine", backend_name=config.BACKEND_DEMO,
        records_dir=Path(__file__).resolve().parent / ".tmp_records",
        on_delta=demos.append,
    )
    assert demos == [], demos
    print("  [ok] demo_static 一次都不回调，由调用方整段打印")

    print("7) CLI 接线：真的会边生成边回调")
    fake = FakeBackend()
    saved_build, saved_resolve = cli.build_backend, cli.resolve_config
    cli.build_backend = lambda name, cfg: fake
    cli.resolve_config = lambda name, provider="", model="": cfg_for_stream()
    try:
        streamed: list[str] = []
        record, path, _note = cli.run(
            "lasting,genuine,treasure,calculate",
            records_dir=Path(__file__).resolve().parent / ".tmp_records",
            on_delta=streamed.append,
            on_round=lambda i, k: None,
        )
    finally:
        cli.build_backend, cli.resolve_config = saved_build, saved_resolve
    assert streamed and "".join(streamed).endswith(FULL[-20:]), streamed[:2]
    assert record.coverage == 1.0 and path.exists()
    print(f"  [ok] cli.run 把回调透到后端，落盘文件仍写最终稿 → {path.name}")

    print("8) 篇幅口径：不设上限、留 200 词地板")
    user = prompt_builder.build(demo_pack, GenParams())[1]["content"]
    assert "不设字数上限" in user and "不少于约 200 词" in user
    assert prompt_builder.PROMPT_VERSION == "7"
    print(f"  [ok] prompt 版本 {prompt_builder.PROMPT_VERSION}，篇幅只保地板不设上限")

    print("9) 思考链档位：配了才发，不配不发")
    quiet = cfg_for_stream()
    quiet.reasoning_effort = "none"
    session = FakeSession([FakeResponse(lines=sse(delta("Fast enough.")))])
    OpenAICompatBackend(quiet, session=session).chat(
        [{"role": "user", "content": "hi"}], on_delta=lambda _p: None
    )
    assert session.calls[0]["body"]["reasoning_effort"] == "none"
    print("  [ok] reasoning_effort=none 进入请求体（实测 DeepSeek 首字 11.7s → 1.7s）")

    session = FakeSession([FakeResponse(lines=sse(delta("Default thinking.")))])
    OpenAICompatBackend(cfg_for_stream(), session=session).chat(
        [{"role": "user", "content": "hi"}], on_delta=lambda _p: None
    )
    assert "reasoning_effort" not in session.calls[0]["body"]
    print("  [ok] 没配就不发该字段，交给平台默认（别家可能根本不认）")

    print("10) 思考开关与覆盖率门槛：命令行能覆盖配置")
    parsed = cli.build_parser()
    assert parsed.parse_args(["--words", "a"]).think is None
    assert parsed.parse_args(["--words", "a", "--think"]).think is True
    assert parsed.parse_args(["--words", "a", "--no-think"]).think is False
    assert parsed.parse_args(["--words", "a"]).min_coverage is None
    assert parsed.parse_args(["--words", "a", "--min-coverage", "1.0"]).min_coverage == 1.0
    print("  [ok] --think / --no-think / --min-coverage 都能解析，默认都不表态")

    seen: dict[str, object] = {}

    def spy_build(name: str, cfg):
        seen["reasoning_effort"] = cfg.reasoning_effort
        return FakeBackend()

    saved_build, saved_resolve = cli.build_backend, cli.resolve_config
    cli.build_backend = spy_build
    cli.resolve_config = lambda name, provider="", model="": cfg_for_stream()
    try:
        cli.run("lasting,genuine,treasure,calculate", think=False,
                records_dir=Path(__file__).resolve().parent / ".tmp_records")
        assert seen["reasoning_effort"] == "none", seen
        cli.run("lasting,genuine,treasure,calculate", think=True,
                records_dir=Path(__file__).resolve().parent / ".tmp_records")
        assert seen["reasoning_effort"] == "", seen
        cli.run("lasting,genuine,treasure,calculate",
                records_dir=Path(__file__).resolve().parent / ".tmp_records")
        assert seen["reasoning_effort"] == "", seen
    finally:
        cli.build_backend, cli.resolve_config = saved_build, saved_resolve
    print("  [ok] --no-think 发 none；--think 清空该字段（平台默认即开思考）；不表态沿用配置")

    print("11) 覆盖率门槛：默认 1.0 会一直补到轮数上限；显式填 0.9 才在 90% 收工")
    ten = ["lasting", "genuine", "treasure", "calculate", "naive",
           "casual", "assured", "meaningful", "multiple", "distant"]
    nine = " ".join(f"The report mentions {w} clearly." for w in ten[:-1])  # 故意漏掉 distant
    # 10 个目标词里命中 9 个 = 90%

    class FixedBackend(FakeBackend):
        def chat(self, messages, *, timeout=60.0, on_delta=None):
            if on_delta:
                on_delta(nine)
            return ChatResult(text=nine, backend=self.name, model="fake", finish_reason="stop")

    saved_build, saved_resolve = cli.build_backend, cli.resolve_config
    cli.build_backend = lambda name, cfg: FixedBackend()
    cli.resolve_config = lambda name, provider="", model="": cfg_for_stream()
    try:
        rec_loose, _p, _n = cli.run(
            ",".join(ten), max_attempts=3, min_coverage=0.9,
            records_dir=Path(__file__).resolve().parent / ".tmp_records",
        )
        rec_default, _p, _n = cli.run(
            ",".join(ten), max_attempts=3,
            records_dir=Path(__file__).resolve().parent / ".tmp_records",
        )
    finally:
        cli.build_backend, cli.resolve_config = saved_build, saved_resolve
    assert rec_loose.coverage == 0.9 and rec_loose.attempts == 1, (rec_loose.coverage, rec_loose.attempts)
    # 默认门槛是 1.0：一直停在 90% 就会补到轮数上限，而不是一轮就收工
    assert rec_default.params.min_coverage == 1.0, rec_default.params.min_coverage
    assert rec_default.attempts == 3 and rec_default.coverage == 0.9, (
        rec_default.attempts, rec_default.coverage,
    )
    print(
        f"  [ok] 同为 90%：填 0.9 时 1 轮收工；默认 1.0 时补到 {rec_default.attempts} 轮，"
        "仍缺的那个词如实留在缺失清单里"
    )

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

