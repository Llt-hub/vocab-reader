"""中文翻译：按段揭示，一次点击 = 一段 = 一次独立请求（04 §15）。

三条硬约束（写在这里是因为它们最容易被"顺手优化"掉）：

1. **绝不抛异常**。翻译是锦上添花，失败只让那一行显示原因，不能把页面打红、更不能阻断正文。
2. **绝不进生成链路**。不读 `record.usage`、不改 `record` 字段、不参与 `checker` 的覆盖率统计。
   中文里保留英文词是模型的常态，一旦掺进覆盖率统计，缺失词就再也发现不了。
3. **失败不写缓存**。一次 429 若被缓存，这一段会被永久钉成「翻不出来」。

缓存键 = 段落原文 + provider + model + `TRANSLATE_PROMPT_VERSION` 的 sha256 前 16 位；
按天分文件（`data/translate/<日期>.json`），与 `data/records/`、`data/usage/` 同一套约定。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from . import paths
from .llm.base import LLMBackend, LLMError
from .llm.openai_compat import (
    KIND_AUTH,
    KIND_BAD_REQUEST,
    KIND_EMPTY,
    KIND_NET,
    KIND_NOT_FOUND,
    KIND_QUOTA,
    KIND_SERVER,
    KIND_TIMEOUT,
)

TRANSLATE_PROMPT_VERSION = "1"
DEFAULT_TIMEOUT = 30.0
DEFAULT_NETWORK_RETRIES = 1
BACKOFF_BASE = 0.8

# 只要出现一个汉字就认为"确实译成中文了"；不要求整段全中文——专有名词、缩写、代码片段允许保留原样
_CJK = re.compile(r"[\u4e00-\u9fff]")

SYSTEM = (
    "你是英译中译者。把用户给的一段英文译成简体中文。"
    "要求：忠实原意、不增删内容、不解释、不加注；人名地名与术语保留通行译法或原文；"
    "只输出译文本身，不要任何前后缀。"
)


@dataclass(slots=True)
class Translation:
    """一次翻译的结果。`ok` 为假时 `text` 为空、`message` 是给人看的一句话。"""

    ok: bool
    text: str = ""
    message: str = ""
    kind: str = ""
    cached: bool = False

    def __bool__(self) -> bool:
        return self.ok


def cache_key(paragraph: str, *, provider: str, model: str) -> str:
    payload = "\n\x00".join(
        (TRANSLATE_PROMPT_VERSION, provider, model, paragraph.strip())
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _cache_file(day: str, root: Path | None = None) -> Path:
    folder = Path(root) if root is not None else paths.TRANSLATE_DIR
    return folder / f"{day}.json"


def _read_cache(day: str, root: Path | None = None) -> dict[str, str]:
    path = _cache_file(day, root)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # 缓存坏了就当没有：翻译失败的成本远低于让人看不到译文
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}


def _write_cache(key: str, text: str, day: str, root: Path | None = None) -> None:
    data = _read_cache(day, root)
    data[key] = text
    path = _cache_file(day, root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass  # 只读文件系统（某些托管容器）不该让一次成功的翻译变成失败


def _cause(kind: str) -> str:
    """把后端错误类别翻成一句人话。没见过的类别走兜底，不猜原因。"""
    return {
        KIND_AUTH: "密钥无效或没有权限",
        KIND_QUOTA: "被限流或额度不足，稍后再点",
        KIND_TIMEOUT: "30 秒没有回应",
        KIND_NET: "连不上服务（网络）",
        KIND_NOT_FOUND: "接口或模型名不可用（HTTP 404）",
        KIND_BAD_REQUEST: "请求被拒绝（参数或内容不合规）",
        KIND_SERVER: "服务端出错",
        KIND_EMPTY: "模型返回了空内容",
    }.get(kind, "翻译请求失败")


def _clip(text: str, limit: int = 120) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def _describe(exc: LLMError) -> tuple[str, str]:
    """(给人看的一句话, 错误类别)。原因是哪一档取决于传输层能给出什么，猜不出来的就不猜。"""
    cause = _cause(exc.kind)
    raw = _clip(exc.raw or "")
    message = f"翻译失败：{cause}"
    if raw and exc.kind not in (KIND_AUTH, KIND_QUOTA, KIND_TIMEOUT, KIND_NET):
        message += f"（{raw}）"
    return message, exc.kind


def translate_paragraph(
    text: str,
    *,
    backend: LLMBackend,
    provider: str = "",
    model: str = "",
    timeout: float = DEFAULT_TIMEOUT,
    network_retries: int = DEFAULT_NETWORK_RETRIES,
    sleep: Callable[[float], None] = time.sleep,
    use_cache: bool = True,
    cache_root: Path | None = None,
    day: str | None = None,
) -> Translation:
    """译一段英文。永不抛异常：出错时返回 `Translation(ok=False, message=...)`。

    `provider` / `model` 只用于缓存键——换模型就等于换一套译文，不复用。
    """
    paragraph = (text or "").strip()
    if not paragraph:
        return Translation(ok=False, message="翻译失败：这一段是空的", kind="E_EMPTY")

    today = day or date.today().isoformat()
    key = cache_key(paragraph, provider=provider, model=model)

    if use_cache:
        hit = _read_cache(today, cache_root).get(key)
        if hit:
            return Translation(ok=True, text=hit, cached=True)

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": paragraph},
    ]

    last: LLMError | None = None
    for attempt in range(max(0, network_retries) + 1):
        try:
            result = backend.chat(messages, timeout=timeout)
        except LLMError as exc:
            last = exc
            if not exc.retryable or attempt >= network_retries:
                break
            sleep(BACKOFF_BASE * (2**attempt))
            continue
        except Exception as exc:  # 后端之外的意外（例如协议实现写错），也别把页面打红
            return Translation(
                ok=False, message=f"翻译失败：意外的错误（{_clip(str(exc))}）", kind="E_INTERNAL"
            )

        out = (result.text or "").strip()
        if not out:
            return Translation(ok=False, message="翻译失败：模型返回了空内容", kind=KIND_EMPTY)
        if not _CJK.search(out):
            return Translation(
                ok=False, message="翻译失败：返回的不是中文", kind="E_NOT_CHINESE"
            )
        if use_cache:
            _write_cache(key, out, today, cache_root)
        return Translation(ok=True, text=out)

    # 走到这里一定带着最后一次异常（循环内每条失败路径都会赋值或直接返回）
    message, kind = _describe(last) if last is not None else ("翻译失败：未知原因", "")
    return Translation(ok=False, message=message, kind=kind)
