"""阶段 1 第 14 步验收：传输层换成标准库 urllib 之后，行为一条都不能变。

为什么要换（06 §2.13）：命令行模式原先要 pip 装一个 `requests`，于是「只有 Python 也能跑」
这句话不成立。换成标准库后 3.11+ 的命令行模式第三方依赖为 0；界面模式仍要 streamlit，
那是它自己的依赖，与传输层无关。

换传输层最容易踩的四处，各有一组用例盯着：
  1. 又偷偷 import 了 requests（零依赖白改）；
  2. 4xx/5xx 在标准库里是异常而不是响应，错误归类全乱；
  3. `(连接超时, 读取超时)` 二元组在标准库里没有，超时与「连不上」被混成一种；
  4. 流式读不出来，或者把思考链当正文推给屏幕。

全部用本地假服务器，不发真实请求，不需要 API key。
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402
from src.llm import LLMError  # noqa: E402
from src.llm.openai_compat import OpenAICompatBackend, UrllibSession  # noqa: E402

KEY = "sk-test-SECRET-123456"


def cfg_for(base_url: str, *, timeout: float = 5.0) -> config.LLMConfig:
    return config.LLMConfig(
        backend=config.BACKEND_OPENAI,
        base_url=base_url,
        model="demo-model",
        api_key=KEY,
        max_tokens=2048,
        timeout=timeout,
    )


class Server:
    """一个可编程的小服务器：按 mode 决定这次请求怎么回。"""

    def __init__(self) -> None:
        self.mode = "json"
        self.payload: dict = {}
        self.status = 200
        self.delay = 0.0
        self.stream_lines: list[str] = []
        self.html = ""  # 非空时原样回这段 HTML（模拟网关/代理拦截页）
        self.seen: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):  # 静音
                pass

            def do_GET(self):
                outer.seen.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "ua": self.headers.get("User-Agent"),
                        "body": {},
                    }
                )
                data = json.dumps({"data": []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0) or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.seen.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "ua": self.headers.get("User-Agent"),
                        "body": body,
                    }
                )
                if outer.delay:
                    time.sleep(outer.delay)
                try:
                    if outer.mode == "stream":
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        for line in outer.stream_lines:
                            self.wfile.write((line + "\n\n").encode())
                            self.wfile.flush()
                        return
                    if outer.html:
                        data = outer.html.encode()
                        self.send_response(outer.status)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    data = json.dumps(outer.payload).encode()
                    self.send_response(outer.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except ConnectionError:
                    pass  # 客户端超时先走了，正常（Windows 抛 ConnectionAborted 而非 BrokenPipe）

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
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


def ok_body(text: str) -> dict:
    return {
        "model": "demo-model",
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"total_tokens": 42},
    }


def sse(chunks: list[dict]) -> list[str]:
    return [f"data: {json.dumps(c, ensure_ascii=False)}" for c in chunks] + ["data: [DONE]"]


def main() -> int:
    print("1) 传输层不再依赖第三方包：新解释器里 import 后端，requests 不应被拉进来")
    probe = (
        "import sys; sys.path.insert(0, r'%s');"
        "import src.cli, src.llm.openai_compat;"
        "print('requests' in sys.modules);"
        "print(any(m.split('.')[0] in {'requests','httpx','urllib3'} for m in sys.modules))"
        % ROOT
    )
    out = subprocess.run(
        [sys.executable, "-S", "-c", probe], capture_output=True, text=True, cwd=str(ROOT)
    )
    assert out.returncode == 0, out.stderr
    pulled_requests, pulled_any = out.stdout.split()
    assert pulled_requests == "False", "还在 import requests"
    assert pulled_any == "False", "还拉着别的 HTTP 第三方库"
    print("  [ok] 只有 -S（不加载 site-packages）也能 import 起整个命令行")

    print("2) 正常 JSON：走标准库也能拿到正文、usage，且带上了自己的 UA")
    with Server() as srv:
        srv.payload = ok_body("Hello there.")
        backend = OpenAICompatBackend(cfg_for(srv.base_url))
        assert isinstance(backend.session, UrllibSession), type(backend.session)
        result = backend.chat([{"role": "user", "content": "hi"}], timeout=5)
        assert result.text == "Hello there." and result.usage == {"total_tokens": 42}
        req = srv.seen[0]
        assert req["path"] == "/v1/chat/completions"
        assert req["auth"] == f"Bearer {KEY}"
        assert req["ua"] and "vocab-reader" in req["ua"], req["ua"]
        assert "Python-urllib" not in req["ua"], "默认 UA 会被部分平台 403"
        print(f"  [ok] 正文 {result.text!r}，UA={req['ua']}")

    print("3) 4xx/5xx 在标准库里是异常：错误归类必须和换之前完全一致")
    for status, kind, retryable in [
        (401, "E_AUTH", False),
        (404, "E_NOT_FOUND", False),
        (429, "E_QUOTA", True),
        (400, "E_BAD_REQUEST", False),
        (500, "E_SERVER", True),
    ]:
        with Server() as srv:
            srv.status = status
            srv.payload = {"error": {"message": f"oops {KEY}"}}
            try:
                OpenAICompatBackend(cfg_for(srv.base_url)).chat(
                    [{"role": "user", "content": "hi"}], timeout=5
                )
            except LLMError as exc:
                assert (exc.kind, exc.retryable) == (kind, retryable), (status, exc.kind)
                assert KEY not in exc.raw, "密钥出现在错误原文里"
                print(f"  [ok] HTTP {status} → {exc.kind}，retryable={retryable}，密钥已打码")
            else:
                raise AssertionError(f"{status} 应当抛 LLMError")

    print("4) 读取超时 → E_TIMEOUT，可重试（不是「连不上」）")
    with Server() as srv:
        srv.payload = ok_body("too late")
        srv.delay = 2.5
        try:
            OpenAICompatBackend(cfg_for(srv.base_url, timeout=0.8)).chat(
                [{"role": "user", "content": "hi"}], timeout=0.8
            )
        except LLMError as exc:
            assert exc.kind == "E_TIMEOUT" and exc.retryable, (exc.kind, exc.retryable)
            print(f"  [ok] {exc.kind}，retryable=True，文案：{exc.message_zh}")
        else:
            raise AssertionError("超时应当抛 E_TIMEOUT")

    print("5) 域名解析不出来 → E_NET，同样可重试；两类错误不混")
    # 不用「本机空端口」造连不上：Windows 上 SYN 可能被静默丢弃，那会命中超时分支，
    # 变成一条只在某些机器上通过的假测试。`.invalid` 是保留域名，解析必然失败。
    try:
        OpenAICompatBackend(cfg_for("http://vocab-reader.invalid/v1")).chat(
            [{"role": "user", "content": "hi"}], timeout=3
        )
    except LLMError as exc:
        assert exc.kind == "E_NET" and exc.retryable, (exc.kind, exc.retryable)
        assert "连不上" in exc.message_zh
        print(f"  [ok] {exc.kind}，文案：{exc.message_zh}")
    else:
        raise AssertionError("连不上应当抛 E_NET")

    print("6) 流式：SSE 一行一行读得出来，思考链不进回调")
    with Server() as srv:
        srv.mode = "stream"
        srv.stream_lines = sse(
            [
                {"choices": [{"delta": {"reasoning_content": "先想一个图书馆的场景…"}}]},
                {"choices": [{"delta": {"content": "The librarian "}}]},
                {"choices": [{"delta": {"content": "offered a casual suggestion."}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"total_tokens": 7}},
            ]
        )
        pieces: list[str] = []
        result = OpenAICompatBackend(cfg_for(srv.base_url)).chat(
            [{"role": "user", "content": "hi"}], on_delta=pieces.append
        )
        assert result.text == "The librarian offered a casual suggestion.", result.text
        assert "".join(pieces) == result.text, pieces
        assert all("图书馆" not in p for p in pieces), pieces
        assert result.finish_reason == "stop"
        assert srv.seen[0]["body"]["stream"] is True
        print(f"  [ok] 回调 {len(pieces)} 段拼成正文，思考链没上屏")

    print("7) 流里一个正文字都没有 → E_EMPTY（不是静默返回空文章）")
    with Server() as srv:
        srv.mode = "stream"
        srv.stream_lines = sse([{"choices": [{"delta": {"reasoning_content": "只想不说"}}]}])
        try:
            OpenAICompatBackend(cfg_for(srv.base_url)).chat(
                [{"role": "user", "content": "hi"}], on_delta=lambda _: None
            )
        except LLMError as exc:
            assert exc.kind == "E_EMPTY" and exc.retryable, (exc.kind, exc.retryable)
            print(f"  [ok] {exc.kind}，文案：{exc.message_zh}")
        else:
            raise AssertionError("空流应当报错")

    print("8) 探活也走标准库：/models 200 即报「连接正常」")
    with Server() as srv:
        srv.payload = {"data": []}
        diag = OpenAICompatBackend(cfg_for(srv.base_url)).probe()
        assert diag.ok and "连接正常" in diag.message_zh, diag.describe()
        print(f"  [ok] {diag.describe()}")

    print("9) 传了自定义会话就用自己的：测试替身不被覆盖")
    class NullSession:
        pass

    backend = OpenAICompatBackend(cfg_for("http://127.0.0.1:9/v1"), session=NullSession())
    assert isinstance(backend.session, NullSession)
    print("  [ok] session 注入仍然生效（step8 的假会话因此不用改）")

    print("10) 服务商自己说的话要传到用户眼前（06 §1.2 E6 实测的那句）")
    with Server() as srv:
        srv.status = 400
        srv.payload = {
            "error": {
                "message": "The supported API model names are deepseek-flash, but you passed "
                f"no-such-model-xyz. (request_id: abc) key={KEY}"
            }
        }
        try:
            OpenAICompatBackend(cfg_for(srv.base_url)).chat(
                [{"role": "user", "content": "hi"}], timeout=5
            )
        except LLMError as exc:
            assert exc.kind == "E_BAD_REQUEST"
            assert "服务商原话" in exc.next_action, exc.next_action
            assert "deepseek-flash" in exc.next_action, exc.next_action
            assert KEY not in exc.next_action and KEY not in exc.raw, "原话里的密钥没打码"
            print(f"  [ok] 提示里带上了服务商原话，且密钥已打码 → {exc.next_action.splitlines()[-1][:60]}…")
        else:
            raise AssertionError("400 应当抛 LLMError")

    print("11) body 不是 JSON 时，摘不出原话也不能崩")
    with Server() as srv:
        srv.status = 500
        srv.payload = {}  # 下面手动把响应改成 HTML
        srv.html = "<html><body>502 Bad Gateway</body></html>"
        try:
            OpenAICompatBackend(cfg_for(srv.base_url)).chat(
                [{"role": "user", "content": "hi"}], timeout=5
            )
        except LLMError as exc:
            assert exc.kind == "E_SERVER" and exc.retryable
            assert "服务商原话" not in exc.next_action, exc.next_action
            print(f"  [ok] {exc.kind}，没有硬塞一段「原话」进提示")
        else:
            raise AssertionError("500 应当抛 LLMError")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
