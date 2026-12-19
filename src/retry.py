"""生成主循环：一次生成 + 覆盖率不足时的局部修复重试（04 §6.4、§7.2）。

两类重试必须分开：
- 网络/限流：指数退避，**不改 prompt**；
- 覆盖率不足：走 build_repair 带缺失词，**每轮重新整体校验**。
混在一起会在限流时白白改 prompt，既慢又掩盖真实问题。
"""

from __future__ import annotations

import time
from typing import Callable

from . import checker, prompt_builder
from .llm.base import ChatResult, DeltaCallback, LLMBackend, LLMError
from .models import GenOutcome, GenParams, VocabPack

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_NETWORK_RETRIES = 2
BACKOFF_BASE = 1.0

# 开思考时单次请求要留够时间：实测 17 词一篇输出 5693 token（大半是思考链）、耗时 56 秒，
# 60 秒的默认值刚好卡在边界上，长一点就必超时（06 §2.49 第一次跑就是这么挂的 E_TIMEOUT）。
# 8192 上限、按 100 token/s 的实测吞吐估，最坏约 80 秒，180 秒留了两倍余量。
THINK_TIMEOUT = 180.0

RoundCallback = Callable[[int, str], None]


def _chat(
    backend: LLMBackend,
    messages: list[dict],
    *,
    timeout: float,
    network_retries: int,
    sleep: Callable[[float], None],
    on_delta: DeltaCallback | None = None,
) -> ChatResult:
    last: LLMError | None = None
    for i in range(network_retries + 1):
        try:
            return backend.chat(messages, timeout=timeout, on_delta=on_delta)
        except LLMError as exc:
            if not exc.retryable or i >= network_retries:
                raise
            last = exc
            sleep(BACKOFF_BASE * (2 ** i))
    raise last  # 理论上到不了，只为让类型收得住


def generate(
    pack: VocabPack,
    params: GenParams,
    backend: LLMBackend,
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    timeout: float = 60.0,
    network_retries: int = DEFAULT_NETWORK_RETRIES,
    sleep: Callable[[float], None] = time.sleep,
    on_delta: DeltaCallback | None = None,
    on_round: RoundCallback | None = None,
) -> GenOutcome:
    """on_delta 收正文增量（流式），on_round 每轮开始时通知一次 (第几轮, draft/repair)。

    两者都只为界面服务，不影响判定逻辑；传 None 就是原来的整段返回。
    """
    if not pack.words:
        raise ValueError("词表为空，无法生成。")
    if max_attempts < 1:
        raise ValueError("max_attempts 至少为 1。")

    if on_round:
        on_round(1, "draft")
    result = _chat(
        backend,
        prompt_builder.build(pack, params),
        timeout=timeout,
        network_retries=network_retries,
        sleep=sleep,
        on_delta=on_delta,
    )
    text = result.text
    report = checker.coverage(text, pack)
    history: list[dict] = [
        {
            "attempt": 1,
            "kind": "draft",
            "rate": report.rate,
            "missed": list(report.miss),
            "finish_reason": result.finish_reason,
            "truncated": result.truncated,
            "usage": dict(result.usage),
        }
    ]
    attempts = 1
    while report.rate < params.min_coverage and report.miss and attempts < max_attempts:
        attempts += 1
        if on_round:
            on_round(attempts, "repair")
        result = _chat(
            backend,
            prompt_builder.build_repair(pack, params, text, report.miss),
            timeout=timeout,
            network_retries=network_retries,
            sleep=sleep,
            on_delta=on_delta,
        )
        text = result.text
        report = checker.coverage(text, pack)
        history.append(
            {
                "attempt": attempts,
                "kind": "repair",
                "rate": report.rate,
                "missed": list(report.miss),
                "finish_reason": result.finish_reason,
                "truncated": result.truncated,
                "usage": dict(result.usage),
            }
        )

    return GenOutcome(
        article=text,
        report=report,
        attempts=attempts,
        history=history,
        model=result.model or backend.name,
        backend=result.backend or backend.name,
        truncated_rounds=sum(1 for h in history if h.get("truncated")),
    )
