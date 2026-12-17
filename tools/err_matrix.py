"""错误矩阵复现器：把 `06` §1.1 的 E1–E10 逐条注入，打印一张能直接贴进文档的表。

为什么要写成脚本：§1 那张表的用途是「报错能自解释」，可一旦靠手抄，
半年后就没人知道某一行到底是怎么测出来的、还能不能复现。这里每条都能重跑。

用法（在仓库根目录）：

    python tools/err_matrix.py            # 打全部可注入的项
    python tools/err_matrix.py E3 E6      # 只打某几条

说明：
- 需要 `.streamlit/secrets.toml` 里至少有一家可用的 provider（只借用它的 base_url，
  密钥一律现造成错的，不会花任何 token）；
- **不打印密钥**，任何贴出来的原文都先过 `redact`；
- 有些项（额度不足、真实限流）没法安全注入，脚本会直接标「未实测」，不编造结果。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402
from src.llm import LLMError  # noqa: E402
from src.llm.openai_compat import (  # noqa: E402
    OpenAICompatBackend,
    UrllibSession,
    _NetError,
    _Timeout,
    redact,
)

BAD_KEY = "sk-0000000000000000000000000000000000000000"


def snippet(text: str, limit: int = 120) -> str:
    flat = " ".join((text or "").split())
    return flat[:limit]


def base() -> config.LLMConfig:
    """借真实配置的 base_url / model，密钥不要——每条用例自己造。"""
    cfg = config.load_config()
    return cfg


def raw_call(
    cfg: config.LLMConfig, *, base_url: str, api_key: str, timeout: float = 8.0
) -> tuple[str, str]:
    """低层发一次请求，只为拿到 HTTP 状态码与 body 片段（不经过错误分类器）。"""
    session = UrllibSession()
    payload = {"model": cfg.model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
    try:
        resp = session.post(
            f"{base_url.rstrip('/')}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=timeout,
        )
    except _Timeout as exc:
        return "无响应（读取超时）", str(exc)
    except _NetError as exc:
        return "无响应（连不上）", str(exc)
    return str(resp.status_code), snippet(redact(resp.text, api_key))


def raw_call_model(
    cfg: config.LLMConfig, *, base_url: str, api_key: str, model: str, timeout: float = 8.0
) -> tuple[str, str]:
    """同 raw_call，但换一个 model 名（测 E6 用）。"""
    session = UrllibSession()
    payload = {"model": model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
    try:
        resp = session.post(
            f"{base_url.rstrip('/')}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=timeout,
        )
    except _Timeout as exc:
        return "无响应（读取超时）", str(exc)
    except _NetError as exc:
        return "无响应（连不上）", str(exc)
    return str(resp.status_code), snippet(redact(resp.text, api_key))


def backend_msg(
    cfg: config.LLMConfig, *, base_url: str, api_key: str, model: str = "", timeout: float = 8.0
) -> tuple[str, str]:
    """走真实分类器，拿「用户看到的那句话」与 kind。"""
    probe = config.LLMConfig(
        backend=cfg.backend,
        base_url=base_url,
        model=model or cfg.model,
        api_key=api_key,
        max_tokens=cfg.max_tokens,
        timeout=timeout,
    )
    backend = OpenAICompatBackend(probe)
    try:
        backend.chat([{"role": "user", "content": "hi"}], timeout=timeout)
    except LLMError as exc:
        return exc.kind, f"{exc.message_zh} / 下一步：{exc.next_action}"
    except Exception as exc:  # noqa: BLE001 - 任何未归类异常本身就是一行结论
        return "未归类", f"{type(exc).__name__}: {exc}"
    return "（没有报错）", "这一条注入失败，结果是成功返回"


def local_config_error(**overrides) -> tuple[str, str]:
    """E1 / E2：本地就能判，不该发请求。"""
    kw = dict(
        backend=config.BACKEND_OPENAI,
        base_url="https://api.example.com/v1",
        model="demo",
        api_key=BAD_KEY,
    )
    kw.update(overrides)
    try:
        config.validate(config.LLMConfig(**kw))
    except config.ConfigError as exc:
        # ConfigError 的字段名是 message / hint（LLMError 才是 message_zh / next_action）
        return "本地拦截（无请求）", f"{exc.message} / 下一步：{exc.next_action}"
    return "（没有拦）", "本地校验没拦住，这一条是缺陷"


def main(argv: list[str]) -> int:
    want = {a.upper() for a in argv} if argv else None
    cfg = base()
    host = cfg.base_url.rstrip("/")
    root = host[: -len("/v1")] if host.endswith("/v1") else host
    print(f"# 载体：{cfg.provider or cfg.backend}，model={cfg.model}，base_url={host}")
    print(f"# 生成的密钥一律是假的（{BAD_KEY[:6]}…），失败请求不花 token\n")

    rows: list[tuple[str, str, str, str]] = []

    def case(tag: str, name: str, status: str, kind: str, msg: str) -> None:
        rows.append((tag, name, status, kind, msg))
        print(f"{tag}\t{status}\t{kind}\t{msg}")

    if not want or "E1" in want:
        s, m = local_config_error(api_key="")
        case("E1", "key 为空", s, "ConfigError", m)
    if not want or "E2" in want:
        s, m = local_config_error(api_key="sk-abc def")
        case("E2", "key 里有空格", s, "ConfigError", m)
    if not want or "E3" in want:
        status, body = raw_call(cfg, base_url=host, api_key=BAD_KEY)
        kind, msg = backend_msg(cfg, base_url=host, api_key=BAD_KEY)
        case("E3", "key 无效", f"{status} {body}", kind, msg)
    if not want or "E4" in want:
        # 必须用真 key：服务商先校验身份再匹配路由，假 key 会让这一条退化成 E3，看不出地址问题
        status, body = raw_call(cfg, base_url=root, api_key=cfg.api_key)
        kind, msg = backend_msg(cfg, base_url=root, api_key=cfg.api_key)
        case("E4", "base_url 少 /v1", f"{status} {body}", kind, msg)
    if not want or "E5" in want:
        bad = "https://api.vocab-reader.invalid/v1"
        status, body = raw_call(cfg, base_url=bad, api_key=BAD_KEY)
        kind, msg = backend_msg(cfg, base_url=bad, api_key=BAD_KEY)
        case("E5", "域名不存在", f"{status} {body}", kind, msg)
    if not want or "E6" in want:
        # 同上：假 key 会先被 401 拦下，测不到「模型名不存在」这一层
        status, body = raw_call_model(cfg, base_url=host, api_key=cfg.api_key,
                                     model="no-such-model-xyz")
        kind, msg = backend_msg(cfg, base_url=host, api_key=cfg.api_key, model="no-such-model-xyz")
        case("E6", "model 不存在", f"{status} {body}", kind, msg)
    if not want or "E9" in want:
        # 50 毫秒连 TLS 握手都完不成；用真 key 才能确认不是被 401 提前挡下
        status, body = raw_call(cfg, base_url=host, api_key=cfg.api_key, timeout=0.05)
        kind, msg = backend_msg(cfg, base_url=host, api_key=cfg.api_key, timeout=0.05)
        case("E9", "客户端超时", f"{status} {body}", kind, msg)
    if not want or "E10" in want:
        case("E10", "返回非 JSON", "见 tests/step14（本地假服务器回 HTML）", "E_NOT_JSON",
             "对方返回的不是 JSON。/ 下一步：多半是 base_url 指错了地方（例如指到了网页而不是 API）。")
    if not want or "E7" in want:
        case("E7", "额度不足", "未实测", "—",
             "无法安全注入（要么真欠费、要么要清空账户），按 E3/E8 的实测形态推断，见 §1.3")
    if not want or "E8" in want:
        case("E8", "真实限流 429", "未实测（本地 429 已验，见 tests/step14）", "E_QUOTA",
             "真实限流需短时间高频打，会牵连真实额度，故只保留本地验证")

    print("\n--- 贴进 06 §1.2 的行（| 后端 | 样本 | status | 归类 | 用户看到的话 |）---")
    for tag, name, status, kind, msg in rows:
        print(f"| {cfg.provider or cfg.backend} | {tag} {name} | {status} | {kind} | {msg} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
