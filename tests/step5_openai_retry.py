"""阶段 1 第 5 步验收：openai_compat 后端 + retry 闭环。

用本地假服务器验证请求形状、鉴权头、错误映射、密钥不外泄、网络重试与覆盖率重试。
不发任何真实请求，不需要 API key。
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, retry
from src.llm import LLMError, OpenAICompatBackend
from src.models import GenParams, VocabPack

KEY = "sk-test-SECRET-123456"

FULL = (
    "The librarian offered a casual suggestion. She assured me that multiple attempts "
    "would help, and I calculated the cost of a lasting habit. It was a genuine "
    "treasure, not a distant hope, and it felt meaningful to me."
)
PARTIAL = "The librarian offered a casual suggestion. It felt meaningful to me."


def article(words: list[str]) -> str:
    return " ".join(f"The report mentions {w} clearly." for w in words)


class Server:
    def __init__(self) -> None:
        self.chat_plan: list[tuple[int, dict]] = []
        self.models_response: tuple[int, dict] = (200, {"data": []})
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # 静音
                pass

            def _send(self, status: int, payload: dict) -> None:
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append(
                    {"path": self.path, "auth": self.headers.get("Authorization"), "body": body}
                )
                if not self.path.endswith("/chat/completions"):
                    self._send(404, {"error": "no route"})
                    return
                if len(outer.chat_plan) > 1:
                    status, payload = outer.chat_plan.pop(0)
                else:
                    status, payload = outer.chat_plan[0]
                self._send(status, payload)

            def do_GET(self):
                outer.requests.append(
                    {"path": self.path, "auth": self.headers.get("Authorization")}
                )
                self._send(*outer.models_response)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def ok(text: str) -> tuple[int, dict]:
    return 200, {
        "model": "fake-model-0613",
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"total_tokens": 123},
    }


def make_backend(srv: Server) -> OpenAICompatBackend:
    cfg = config.LLMConfig(
        backend=config.BACKEND_OPENAI, base_url=srv.base_url, model="fake-model", api_key=KEY
    )
    return OpenAICompatBackend(cfg)


def main() -> int:
    print("1) 请求形状与鉴权头")
    with Server() as srv:
        srv.chat_plan = [ok("Hello there.")]
        backend = make_backend(srv)
        result = backend.chat([{"role": "user", "content": "hi"}], timeout=5)
        req = srv.requests[0]
        assert req["path"] == "/v1/chat/completions", req["path"]
        assert req["auth"] == f"Bearer {KEY}", req["auth"]
        assert req["body"]["model"] == "fake-model" and req["body"]["stream"] is False
        assert result.text == "Hello there." and result.model == "fake-model-0613"
        assert result.backend == "openai_compat"
        print(f"  [ok] POST /v1/chat/completions，Bearer 头正确，正文 {result.text!r}")

    print("2) 401：密钥类错误不重试，且消息里不含密钥")
    with Server() as srv:
        srv.chat_plan = [(401, {"error": {"message": f"Invalid key: {KEY}"}})]
        try:
            make_backend(srv).chat([{"role": "user", "content": "hi"}], timeout=5)
        except LLMError as exc:
            assert exc.kind == "E_AUTH" and not exc.retryable, (exc.kind, exc.retryable)
            assert KEY not in str(exc) and KEY not in exc.raw, "密钥出现在了错误信息里"
            print(f"  [ok] {exc.kind}，retryable=False，密钥已打码")
        else:
            raise AssertionError("401 应当抛 LLMError")

    print("3) 404 / 429 / 500 的归类与可重试性")
    cases = [(404, "E_NOT_FOUND", False), (429, "E_QUOTA", True), (500, "E_SERVER", True)]
    for status, kind, retryable in cases:
        with Server() as srv:
            srv.chat_plan = [(status, {"error": "x"})]
            try:
                make_backend(srv).chat([{"role": "user", "content": "hi"}], timeout=5)
            except LLMError as exc:
                assert (exc.kind, exc.retryable) == (kind, retryable), (exc.kind, exc.retryable)
                print(f"  [ok] HTTP {status} → {exc.kind}，retryable={exc.retryable}")
            else:
                raise AssertionError(f"{status} 应当抛错")

    print("4) 返回空正文、非 JSON、结构不对都明确报错")
    with Server() as srv:
        srv.chat_plan = [(200, {"choices": [{"message": {"content": "   "}}]})]
        try:
            make_backend(srv).chat([{"role": "user", "content": "hi"}], timeout=5)
        except LLMError as exc:
            assert exc.kind == "E_EMPTY"
            print(f"  [ok] 空正文 → {exc.kind}")
    with Server() as srv:
        srv.chat_plan = [(200, {"unexpected": True})]
        try:
            make_backend(srv).chat([{"role": "user", "content": "hi"}], timeout=5)
        except LLMError as exc:
            assert exc.kind == "E_SHAPE"
            print(f"  [ok] 结构不符 → {exc.kind}")

    print("5) 探活：/models 可用")
    with Server() as srv:
        srv.chat_plan = [ok("x")]
        d = make_backend(srv).probe()
        assert d.ok and "连接正常" in d.message_zh
        assert srv.requests[0]["path"] == "/v1/models"
        print(f"  [ok] {d.describe()}")

    print("6) 探活：/models 不可用时降级为最小 chat")
    with Server() as srv:
        srv.models_response = (404, {"error": "no"})
        srv.chat_plan = [ok("x")]
        d = make_backend(srv).probe()
        assert d.ok and "最小请求" in d.message_zh, d.describe()
        assert any("chat/completions" in r["path"] for r in srv.requests)
        print(f"  [ok] {d.describe()}")

    print("7) 网络重试：500 一次后成功，不修改 prompt")
    with Server() as srv:
        srv.chat_plan = [(500, {"error": "boom"}), ok("Recovered.")]
        pack = VocabPack(words=["casual", "assured", "multiple", "calculated",
                               "lasting", "genuine", "treasure", "distant", "meaningful"], batch_date="2026-12-16", source="paste")
        params = GenParams(level="AUTO", genre="说明")
        outcome = retry.generate(
            pack, params, make_backend(srv), max_attempts=1, timeout=5,
            network_retries=2, sleep=lambda s: None,
        )
        assert outcome.article == "Recovered.", outcome.article
        chat_reqs = [r for r in srv.requests if "chat/completions" in r["path"]]
        assert len(chat_reqs) == 2
        assert chat_reqs[0]["body"]["messages"] == chat_reqs[1]["body"]["messages"], "网络重试不应改 prompt"
        print("  [ok] 第 2 次成功，两次请求的 messages 完全一致")

    print("8) 覆盖率重试：第一轮漏词，第二轮补上")
    with Server() as srv:
        srv.chat_plan = [(200, {"choices": [{"message": {"content": PARTIAL}}]}), ok(FULL)]
        pack = VocabPack(words=["casual", "assured", "multiple", "calculated",
                               "lasting", "genuine", "treasure", "distant", "meaningful"],
                         batch_date="2026-12-16", source="paste")
        params = GenParams(level="AUTO", genre="说明", min_coverage=0.9)
        outcome = retry.generate(pack, params, make_backend(srv), max_attempts=3, timeout=5,
                                 network_retries=0, sleep=lambda s: None)
        assert outcome.attempts == 2, outcome.attempts
        assert outcome.report.rate == 1.0 and not outcome.report.miss
        assert [h["kind"] for h in outcome.history] == ["draft", "repair"]
        second = [r for r in srv.requests if "chat/completions" in r["path"]][1]
        assert "漏用了这些目标词" in second["body"]["messages"][1]["content"]
        print(f"  [ok] attempts=2，history={[h['rate'] for h in outcome.history]}，第二轮带缺失词")

    print("9) 达标即停：覆盖率够就不再请求")
    with Server() as srv:
        srv.chat_plan = [ok(FULL)]
        pack = VocabPack(words=["casual", "assured"], batch_date="2026-12-16", source="paste")
        params = GenParams(level="AUTO", genre="说明", min_coverage=0.5)
        outcome = retry.generate(pack, params, make_backend(srv), max_attempts=3, timeout=5,
                                 network_retries=0, sleep=lambda s: None)
        chat_reqs = [r for r in srv.requests if "chat/completions" in r["path"]]
        assert outcome.attempts == 1 and len(chat_reqs) == 1
        print("  [ok] 一轮达标，未触发修复")

    print("10) 用尽轮数不抛错，如实报告缺失")
    with Server() as srv:
        srv.chat_plan = [(200, {"choices": [{"message": {"content": PARTIAL}}]})]
        pack = VocabPack(words=["casual", "assured", "multiple", "genuine"],
                         batch_date="2026-12-16", source="paste")
        params = GenParams(level="AUTO", genre="说明", min_coverage=0.9)
        outcome = retry.generate(pack, params, make_backend(srv), max_attempts=2, timeout=5,
                                 network_retries=0, sleep=lambda s: None)
        assert outcome.attempts == 2 and outcome.report.miss
        print(f"  [ok] attempts=2，仍缺 {outcome.report.miss}，未抛异常")

    print("11) 边界：空词表、max_attempts<1")
    for call in (
        lambda: retry.generate(VocabPack(words=[], batch_date="d", source="paste"),
                               GenParams(), make_backend(Server())),
        lambda: retry.generate(VocabPack(words=["a"], batch_date="d", source="paste"),
                               GenParams(), make_backend(Server()), max_attempts=0),
    ):
        try:
            call()
        except ValueError:
            pass
        else:
            raise AssertionError("应当报 ValueError")
    print("  [ok] 都明确报 ValueError")

    print("12) max_tokens / temperature：默认发安全上限，显式配了按值，填 0 不发送")
    with Server() as srv:
        srv.chat_plan = [ok("fine.")]
        make_backend(srv).chat([{"role": "user", "content": "hi"}], timeout=5)
        body = [r for r in srv.requests if "chat/completions" in r["path"]][0]["body"]
        # 默认显式给上限：思考型模型不传会被平台默认值截断，正文返回空
        assert body.get("max_tokens") == config.LLMConfig().max_tokens, body
        assert "temperature" not in body, body
        print(f"  [ok] 默认发送 max_tokens={body['max_tokens']}，不发送 temperature")

    with Server() as srv:
        srv.chat_plan = [ok("fine.")]
        cfg = config.LLMConfig(
            backend=config.BACKEND_OPENAI, base_url=srv.base_url, model="m",
            api_key=KEY, max_tokens=0, temperature=None,
        )
        OpenAICompatBackend(cfg).chat([{"role": "user", "content": "hi"}], timeout=5)
        body = [r for r in srv.requests if "chat/completions" in r["path"]][0]["body"]
        assert "max_tokens" not in body and "temperature" not in body, body
        print("  [ok] 显式填 0 / None 时请求体里没有这两个字段（避免平台 400）")

    with Server() as srv:
        srv.chat_plan = [ok("fine.")]
        cfg = config.LLMConfig(
            backend=config.BACKEND_OPENAI, base_url=srv.base_url, model="m",
            api_key=KEY, max_tokens=1024, temperature=0.8,
        )
        OpenAICompatBackend(cfg).chat([{"role": "user", "content": "hi"}], timeout=5)
        body = [r for r in srv.requests if "chat/completions" in r["path"]][0]["body"]
        assert body["max_tokens"] == 1024 and body["temperature"] == 0.8, body
        print("  [ok] 配置后按值写入请求体")

    print("13) finish_reason=length：标记截断但不阻断，覆盖率照常算")
    with Server() as srv:
        srv.chat_plan = [(200, {"model": "m", "choices": [
            {"message": {"content": "The librarian offered a casual"}, "finish_reason": "length"}]})]
        pack = VocabPack(words=["casual", "genuine"], batch_date="d", source="paste")
        params = GenParams(level="AUTO", genre="说明", min_coverage=0.9)
        outcome = retry.generate(pack, params, make_backend(srv), max_attempts=3, timeout=5,
                                 network_retries=0, sleep=lambda s: None)
        assert outcome.attempts == 3, outcome.attempts
        assert outcome.truncated and outcome.truncated_rounds == 3
        assert all(h["finish_reason"] == "length" for h in outcome.history)
        print(f"  [ok] truncated_rounds={outcome.truncated_rounds}，未抛异常，覆盖率 {outcome.report.rate:.0%}")

    print("14) 正常结束不误报截断")
    with Server() as srv:
        srv.chat_plan = [(200, {"model": "m", "choices": [
            {"message": {"content": FULL}, "finish_reason": "stop"}]})]
        pack = VocabPack(words=["casual"], batch_date="d", source="paste")
        outcome = retry.generate(pack, GenParams(), make_backend(srv), max_attempts=2, timeout=5,
                                 network_retries=0, sleep=lambda s: None)
        assert not outcome.truncated
        print("  [ok] finish_reason=stop → truncated=False")

    print("15) HTTP 200 但没有 choices：算可重试的抖动，不冒充配置错误")
    with Server() as srv:
        srv.chat_plan = [
            (200, {"model": "m", "choices": []}),
            (200, {"model": "m", "choices": [{"message": {"content": FULL}, "finish_reason": "stop"}]}),
        ]
        pack = VocabPack(words=["casual"], batch_date="d", source="paste")
        outcome = retry.generate(pack, GenParams(), make_backend(srv), max_attempts=2, timeout=5,
                                 network_retries=2, sleep=lambda s: None)
        assert outcome.attempts == 1 and outcome.report.rate == 1.0, outcome.attempts
        print("  [ok] 空 choices 自动重发一次后成功，未被当成 base_url 配错")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
