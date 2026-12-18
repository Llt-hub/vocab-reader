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
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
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
# 整篇一次翻的格式契约改了就得改这个版本号：老缓存是"按段一次"，不能混用
ARTICLE_PROMPT_VERSION = "1"
DEFAULT_TIMEOUT = 30.0
DEFAULT_NETWORK_RETRIES = 1
BACKOFF_BASE = 0.8

# 整篇一次翻的等待预算要跟着篇幅长：实测千问 200 词约 22 秒、591 词约 74 秒，
# 固定的 30 秒会让「最需要整篇连贯」的长文必然超时失败（06 §2.24）。
# 公式偏保守（0.13 秒/词 + 15 秒底），上限 180 秒——再长就不是「等一下」而是该改用法了。
ARTICLE_TIMEOUT_BASE = 15.0
ARTICLE_TIMEOUT_PER_WORD = 0.13
ARTICLE_TIMEOUT_MAX = 180.0

# 只要出现一个汉字就认为"确实译成中文了"；不要求整段全中文——专有名词、缩写、代码片段允许保留原样
_CJK = re.compile(r"[\u4e00-\u9fff]")
# 整篇模式要求模型用 [1] [2] … 标段号；这里只认这个格式，认不出就降级，绝不猜
_NUMBERED = re.compile(r"\[\s*(\d{1,3})\s*\]")

SYSTEM = (
    "你是英译中译者。把用户给的一段英文译成简体中文。"
    "要求：忠实原意、不增删内容、不解释、不加注；人名地名与术语保留通行译法或原文；"
    "只输出译文本身，不要任何前后缀。"
)

SYSTEM_ARTICLE = (
    "你是英译中译者。用户会给一篇英文短文，段落之间用空行分开。"
    "请**逐段**译成简体中文，一段对应一段，不许合并、不许拆分。"
    "输出格式：每段译文前加方括号段号，例如「[1] 第一段译文」换行「[2] 第二段译文」。"
    "要求：忠实原意、不增删内容、不解释、不加注；段数必须与原文一致；"
    "术语与代词按全文语境统一（同一人物、同一概念前后用同一个说法）。"
    "只输出带段号的译文，不要任何开场白或结尾说明。"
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


@dataclass(slots=True)
class ArticleTranslation:
    """整篇一次翻的结果。

    `ok` 为真时 `parts` 与原文段落一一对应；为假时 `parts` 为空，`message` 说明原因，
    `whole` 可能带着模型返回的整段文本（**没对齐**，只能整块展示，绝不硬塞进某一段）。
    """

    ok: bool
    parts: list[str] = field(default_factory=list)
    whole: str = ""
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


# 千问这类模型会自作主张给关键词加粗（实测一篇里十来个目标词的译文被包成 **转型**），
# 而界面用 st.caption 渲染，多出来的星号会露成「****多元视角」。译文只要纯文字。
_MD_BOLD = re.compile(r"\*{2,}|_{2,}")


def _clean(text: str) -> str:
    """去掉译文里自带的 Markdown 粗体记号，别让它漏到界面上（06 §2.25）。"""
    return _MD_BOLD.sub("", text or "").strip()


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
            return Translation(ok=True, text=_clean(hit), cached=True)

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
        out = _clean(out)
        if use_cache:
            _write_cache(key, out, today, cache_root)
        return Translation(ok=True, text=out)

    # 走到这里一定带着最后一次异常（循环内每条失败路径都会赋值或直接返回）
    message, kind = _describe(last) if last is not None else ("翻译失败：未知原因", "")
    return Translation(ok=False, message=message, kind=kind)


def article_cache_key(paragraphs: list[str], *, provider: str, model: str) -> str:
    """整篇的缓存键带 `article` 标记：和逐段键同处一个文件，但永远不互相命中。"""
    payload = "\n\x00".join(
        (
            ARTICLE_PROMPT_VERSION,
            "article",
            provider,
            model,
            "\n\n".join(p.strip() for p in paragraphs),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _split_numbered(text: str, expected: int) -> list[str] | None:
    """把「[1] … [2] …」拆回按段的列表。段号不全、有重复、有空段，一律返回 None。"""
    parts: dict[int, str] = {}
    pieces = _NUMBERED.split(text)
    # split 后形如 ['前言废料', '1', '第一段', '2', '第二段', ...]
    for index in range(1, len(pieces) - 1, 2):
        try:
            number = int(pieces[index])
        except (TypeError, ValueError):
            return None
        body = pieces[index + 1].strip()
        if not body or number in parts:
            return None
        parts[number] = body
    if sorted(parts) != list(range(1, expected + 1)):
        return None
    return [parts[i] for i in range(1, expected + 1)]


def article_timeout(paragraphs: list[str], *, floor: float = DEFAULT_TIMEOUT) -> float:
    """整篇一次翻的等待预算：按词数线性放大，最少沿用调用方给的 `floor`。

    为什么不能用一个固定值：短文（200 词）实测 22 秒、长文（591 词）74 秒，
    固定 30 秒会让长文必然超时——而长文恰恰是「整篇一次翻」最该顶上去的场景
    （逐段翻时跨段指代会悬空）。
    """
    words = sum(len((p or "").split()) for p in paragraphs)
    auto = ARTICLE_TIMEOUT_BASE + ARTICLE_TIMEOUT_PER_WORD * words
    return min(ARTICLE_TIMEOUT_MAX, max(float(floor), auto))


def translate_article(
    paragraphs: list[str],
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
) -> ArticleTranslation:
    """一次请求译完整篇，返回与段落一一对应的译文（04 §15.9）。

    为什么整篇要一次请求：段与段之间的代词、承接词、术语只有看到全文才定得下来；
    逐段请求虽然便宜，但「她」「它们」会悬空。

    为什么仍然不塞进生成请求：文章会被「补轮」重写，译文会随旧稿作废；而且中文里夹的
    英文词会让覆盖率虚高。翻译只读已经定稿的正文。

    永不抛异常。模型没按 `[n]` 标段（或段数对不上）时，`ok=False` + `whole` 带原文，
    由界面整块展示并说明「没按段返回」——**绝不把整段文本硬塞进某一段**。
    """
    texts = [(p or "").strip() for p in paragraphs]
    texts = [p for p in texts if p]
    if not texts:
        return ArticleTranslation(ok=False, message="翻译失败：这段文章是空的", kind="E_EMPTY")

    today = day or date.today().isoformat()
    key = article_cache_key(texts, provider=provider, model=model)

    if use_cache:
        hit = _read_cache(today, cache_root).get(key)
        if hit:
            try:
                saved = json.loads(hit)
            except ValueError:
                saved = None
            if isinstance(saved, list) and len(saved) == len(texts):
                return ArticleTranslation(
                    ok=True, parts=[_clean(str(x)) for x in saved], cached=True
                )

    # 只有一段时不必强制段号：模型常常直接给一段译文，硬要 [1] 反而容易失败
    body_lines = [
        f"[{i}] {p}" for i, p in enumerate(texts, start=1)
    ]
    messages = [
        {"role": "system", "content": SYSTEM_ARTICLE},
        {"role": "user", "content": "\n\n".join(body_lines)},
    ]

    last: LLMError | None = None
    budget = article_timeout(texts, floor=timeout)
    for attempt in range(max(0, network_retries) + 1):
        try:
            result = backend.chat(messages, timeout=budget)
        except LLMError as exc:
            last = exc
            if not exc.retryable or attempt >= network_retries:
                break
            sleep(BACKOFF_BASE * (2**attempt))
            continue
        except Exception as exc:
            return ArticleTranslation(
                ok=False, message=f"翻译失败：意外的错误（{_clip(str(exc))}）", kind="E_INTERNAL"
            )

        out = (result.text or "").strip()
        if not out:
            return ArticleTranslation(
                ok=False, message="翻译失败：模型返回了空内容", kind=KIND_EMPTY
            )
        if not _CJK.search(out):
            return ArticleTranslation(
                ok=False, message="翻译失败：返回的不是中文", kind="E_NOT_CHINESE", whole=out
            )

        parts = _split_numbered(out, len(texts))
        if parts is None and len(texts) == 1:
            parts = [out]  # 单段：整段就是译文
        if parts is None:
            got = len(set(_NUMBERED.findall(out)))
            return ArticleTranslation(
                ok=False,
                message=(
                    f"翻译失败：这次没按段返回（应有 {len(texts)} 段，带段号的只有 {got} 段）"
                    "——整篇译文放在下面，没有硬塞进某一段"
                ),
                kind="E_FORMAT",
                whole=out,
            )
        if not all(_CJK.search(p) for p in parts):
            return ArticleTranslation(
                ok=False, message="翻译失败：有几段不是中文", kind="E_NOT_CHINESE", whole=out
            )

        parts = [_clean(p) for p in parts]
        if use_cache:
            _write_cache(key, json.dumps(parts, ensure_ascii=False), today, cache_root)
        return ArticleTranslation(ok=True, parts=parts)

    message, kind = _describe(last) if last is not None else ("翻译失败：未知原因", "")
    return ArticleTranslation(ok=False, message=message, kind=kind)


def translate_parts(
    parts: list[list[str]],
    *,
    backend: LLMBackend,
    provider: str = "",
    model: str = "",
    max_workers: int = 3,
    on_done: Callable[[int, int, ArticleTranslation], None] | None = None,
    **kwargs,
) -> list[ArticleTranslation]:
    """分篇文章：每篇各自一次请求，并发发出（04 §15.10）。

    为什么不再合成一次：分篇的每一篇是各自词表的独立短文，跨篇指代不存在；
    合起来翻只省了一次 HTTP 往返，代价却是等待等于各篇之和（实测 591 词 74 秒），
    而且一次格式不对就整篇全空。按篇发既短又能按篇降级。

    并发上限默认 3：再多只是同时打同一个 key，容易撞限流（429 已按可重试处理，
    但用户要多等一轮退避）。`max_workers=1` 就是顺序发，环境不稳时可以用它。

    顺序与 `parts` 一一对应，谁失败只影响自己：`ok=False` 的那篇由界面给一句原因，
    它下面的细线仍在，用户还能单段点开。
    """
    jobs = [list(p) for p in parts]
    results: list[ArticleTranslation | None] = [None] * len(jobs)
    if not jobs:
        return []

    total = len(jobs)
    workers = max(1, min(int(max_workers or 1), total))

    def one(index: int) -> None:
        try:
            results[index] = translate_article(
                jobs[index], backend=backend, provider=provider, model=model, **kwargs
            )
        except Exception as exc:  # translate_article 自己不会抛，这里是最后一道保险
            results[index] = ArticleTranslation(
                ok=False,
                message=f"翻译失败：意外的错误（{_clip(str(exc))}）",
                kind="E_INTERNAL",
            )

    if workers == 1:
        for index in range(total):
            one(index)
            if on_done:
                on_done(index, total, results[index])
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(one, i): i for i in range(total)}
            # 谁先回来谁先报进度：界面靠这个显示「第 2/3 篇」
            for future in as_completed(futures):
                index = futures[future]
                future.result()  # one() 自己吞掉了异常，这里只是等它落地
                if on_done:
                    on_done(index, total, results[index])

    return [r if r is not None else ArticleTranslation(
        ok=False, message="翻译失败：这一篇没有返回结果", kind="E_INTERNAL"
    ) for r in results]
