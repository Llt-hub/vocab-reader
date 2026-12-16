"""阶段 1 第 6 步验收：模型候选清单（models.toml）+ 横评。

同样用本地假服务器，不发真实请求、不需要 key。
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import candidates, config, sweep
from src.models import GenParams, VocabPack

KEY = "sk-sweep-SECRET-999"

FULL = (
    "The librarian offered a casual suggestion. She assured me that multiple attempts "
    "would help, and I calculated the cost of a lasting habit. It was a genuine "
    "treasure, not a distant hope, and it felt meaningful to me."
)
WORDS = ["casual", "assured", "multiple", "calculated",
         "lasting", "genuine", "treasure", "distant", "meaningful"]


def write_toml(text: str) -> Path:
    path = Path(tempfile.mkdtemp()) / "models.toml"
    path.write_text(text, encoding="utf-8")
    return path


class Server:
    """按请求体里的 model 字段决定返回什么。"""

    def __init__(self) -> None:
        self.seen: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self._send(200, {"data": []})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                model = str(body.get("model", ""))
                outer.seen.append(model)
                if model == "boom-model":
                    self._send(500, {"error": "server exploded"})
                elif model == "ghost-model":
                    self._send(404, {"error": "model not found"})
                else:
                    self._send(200, {"model": model, "choices": [
                        {"message": {"content": FULL}, "finish_reason": "stop"}],
                        "usage": {"total_tokens": 210}})

            def _send(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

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


def main() -> int:
    print("1) 正常清单：字段读取与继承")
    path = write_toml("""
[[model]]
label = "A 模型"
model = "model-a"
note = "注释"

[[model]]
label = "B 模型"
model = "model-b"
max_tokens = 2048
temperature = 0.6
""")
    specs = candidates.load_candidates(path)
    assert len(specs) == 2 and specs[0].note == "注释"
    base = config.LLMConfig(backend=config.BACKEND_OPENAI, base_url="https://x.cn/v1",
                            model="default", api_key=KEY, max_tokens=1024, temperature=0.8)
    a = specs[0].to_config(base)
    b = specs[1].to_config(base)
    assert a.model == "model-a" and a.max_tokens == 1024 and a.temperature == 0.8, a
    assert b.max_tokens == 2048 and b.temperature == 0.6, b
    assert b.base_url == "https://x.cn/v1"
    print("  [ok] 未填的项继承基础配置，填了的覆盖")

    print("2) 清单的三种坏情况都给人话")
    cases = [
        ("[[model]]\nlabel = \"没模型\"\n", "缺 model"),
        ("[[model]]\nlabel = \"重名\"\nmodel = \"m1\"\n\n[[model]]\nlabel = \"重名\"\nmodel = \"m2\"\n", "重复"),
        ("[[model]]\nlabel = \"x\"\nmodel = \"m\"\nmax_tokens = \"很多\"\n", "不是数字"),
    ]
    for text, hint in cases:
        try:
            candidates.load_candidates(write_toml(text))
        except candidates.CandidateError as exc:
            assert hint in str(exc), str(exc)
            print(f"  [ok] {hint}：{str(exc)[:40]}…")
        else:
            raise AssertionError(f"{hint} 应当报 CandidateError")

    try:
        candidates.load_candidates(Path(tempfile.mkdtemp()) / "nope.toml")
    except candidates.CandidateError as exc:
        assert "models.toml" in str(exc)
        print("  [ok] 文件不存在时提示先建清单")

    print("3) 横评：一个正常 + 一个 500 + 一个 404，互相不拖垮")
    with Server() as srv:
        path = write_toml(f"""
[[model]]
label = "正常模型"
model = "good-model"

[[model]]
label = "崩的模型"
model = "boom-model"

[[model]]
label = "不存在的模型"
model = "ghost-model"
""")
        specs = candidates.load_candidates(path)
        base = config.LLMConfig(backend=config.BACKEND_OPENAI, base_url=srv.base_url,
                                model="ignored", api_key=KEY, max_tokens=1024, temperature=0.8)
        pack = VocabPack(words=WORDS, batch_date="2026-12-16", source="paste")
        params = GenParams(level="AUTO", genre="说明")
        rows = sweep.sweep(pack, params, specs, base, repeats=1, max_attempts=2, timeout=5)

        assert len(rows) == 3, [r.label for r in rows]
        good = next(r for r in rows if r.label == "正常模型")
        boom = next(r for r in rows if r.label == "崩的模型")
        ghost = next(r for r in rows if r.label == "不存在的模型")
        assert good.ok and good.final_rate == 1.0 and good.total_tokens == 210
        assert not boom.ok and "E_SERVER" in boom.error
        assert not ghost.ok and "E_NOT_FOUND" in ghost.error
        assert set(srv.seen) >= {"good-model", "boom-model", "ghost-model"}
        print(f"  [ok] 正常 {good.final_rate:.0%} / 崩 {boom.error.split()[0]} / 404 {ghost.error.split()[0]}")

    print("4) 失败行不写脏覆盖率，报告如实标错；正文随报告一起给出")
    md = sweep.render_markdown(rows, words=WORDS, params=params)
    assert "正常模型" in md and "崩的模型" in md and "E_SERVER" in md
    assert "参数：level=AUTO" in md and "min_coverage" in md
    assert "## 正文（每个模型第 1 次）" in md and "librarian" in md
    assert md.count("### 正常模型") == 1, "正文附录应只出现一次"
    print("  [ok] markdown 含三类行、参数说明与正文附录")

    print("5) 汇总：按模型聚合，失败的不算进平均")
    summary = sweep.summarize(rows)
    by_label = {s["label"]: s for s in summary}
    assert by_label["正常模型"]["ok_runs"] == 1 and by_label["崩的模型"]["ok_runs"] == 0
    assert by_label["崩的模型"]["final_rate"] == 0.0
    print("  [ok] 好模型 ok_runs=1，坏模型 ok_runs=0 且错误被收集")

    print("6) repeats 生效且逐次编号")
    with Server() as srv:
        path = write_toml('[[model]]\nlabel = "正常模型"\nmodel = "good-model"\n')
        specs = candidates.load_candidates(path)
        base = config.LLMConfig(backend=config.BACKEND_OPENAI, base_url=srv.base_url,
                                model="ignored", api_key=KEY, max_tokens=1024, temperature=0.8)
        pack = VocabPack(words=["casual", "meaningful"], batch_date="2026-12-16", source="paste")
        rows2 = sweep.run(pack, GenParams(), specs, base, repeats=3, max_attempts=1, timeout=5)
        assert [r.repeat for r in rows2] == [1, 2, 3], [r.repeat for r in rows2]
        print("  [ok] 跑了 3 次，repeat 编号 1/2/3")

    print("7) 多家 provider：按名字取地址与密钥，互不串台")
    with Server() as a, Server() as b:
        providers = {
            "甲家": config.Provider(name="甲家", base_url=a.base_url, api_key="sk-jia"),
            "乙家": config.Provider(name="乙家", base_url=b.base_url, api_key="sk-yi"),
        }
        path = write_toml("""
[[model]]
label = "甲家的模型"
model = "m-a"
provider = "甲家"

[[model]]
label = "乙家的模型"
model = "m-b"
provider = "乙家"
""")
        specs = candidates.load_candidates(path)
        pack = VocabPack(words=["casual", "meaningful"], batch_date="2026-12-16", source="paste")
        base = config.LLMConfig(backend=config.BACKEND_OPENAI, base_url="http://unused.invalid/v1",
                                model="ignored", api_key="sk-base", max_tokens=1024, temperature=0.8)
        rows3 = sweep.sweep(pack, GenParams(), specs, base, providers=providers,
                            repeats=1, max_attempts=1, timeout=5)
        assert all(r.ok for r in rows3), [r.error for r in rows3]
        assert a.seen == ["m-a"], a.seen
        assert b.seen == ["m-b"], b.seen
        # 各自用了自己的密钥
        print("  [ok] 甲家只收到 m-a、乙家只收到 m-b，地址没有串")

    print("8) 引用未配置的 provider：给人话错误并指出已配哪些")
    spec = candidates.ModelSpec(label="野模型", model="m", provider="没这家")
    try:
        spec.to_config(
            config.LLMConfig(backend=config.BACKEND_OPENAI, base_url="https://x.cn/v1",
                             model="m", api_key=KEY),
            {"有这家": config.Provider(name="有这家", base_url="https://y.cn/v1", api_key="k")},
        )
    except candidates.CandidateError as exc:
        assert "没这家" in str(exc) and "有这家" in str(exc)
        print(f"  [ok] {str(exc)[:34]}…")
    else:
        raise AssertionError("未配置的 provider 应当报 CandidateError")

    print("9) secrets 里的 [provider.*] 能被读出来，缺字段会指名字")
    secret_dir = Path(tempfile.mkdtemp())
    ok_file = secret_dir / "secrets_ok.toml"
    ok_file.write_text(
        '[llm]\nbackend="openai_compat"\n'
        '[provider.deepseek]\nbase_url="https://api.deepseek.com/v1"\napi_key="sk-ds"\n'
        '[provider.kimi]\nbase_url="https://api.moonshot.cn/v1"\napi_key="sk-kimi"\n',
        encoding="utf-8",
    )
    got = config.load_providers(ok_file)
    assert set(got) == {"deepseek", "kimi"} and got["kimi"].api_key == "sk-kimi"
    print(f"  [ok] 读到 {len(got)} 家：{'、'.join(sorted(got))}")

    bad_file = secret_dir / "secrets_bad.toml"
    bad_file.write_text('[provider.deepseek]\napi_key="sk-ds"\n', encoding="utf-8")
    try:
        config.load_providers(bad_file)
    except config.ConfigError as exc:
        assert "deepseek" in str(exc) and "base_url" in str(exc)
        print(f"  [ok] 有 key 没地址时点名：{str(exc)[:30]}…")
    else:
        raise AssertionError("有 api_key 却缺 base_url 应当报 ConfigError")

    print("10) 空 api_key 的段落视为「还没填」，静默跳过而不是报错")
    empty_file = secret_dir / "secrets_empty.toml"
    empty_file.write_text(
        '[provider.deepseek]\nbase_url="https://api.deepseek.com/v1"\napi_key="sk-ds"\n'
        '[provider.minimax]\nbase_url="https://api.minimax.cn/v1"\napi_key=""\n',
        encoding="utf-8",
    )
    got = config.load_providers(empty_file)
    assert set(got) == {"deepseek"}, got
    print(f"  [ok] 只启用已填 key 的：{'、'.join(sorted(got))}；minimax 被跳过")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
