"""后端抽象。错误一律抛 LLMError，带可读消息与下一步动作（04 §6.3）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

# 流式回调：每收到一小段正文就调一次。给 None 表示不要流式（横评、脚本场景都走这条）
DeltaCallback = Callable[[str], None]


@dataclass(slots=True)
class ChatResult:
    text: str
    backend: str = ""
    model: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    # "stop" 正常结束；"length" 表示被 max_tokens 截断。记录而不报错：截断可修，别让它看起来像生成质量问题
    finish_reason: str = ""

    @property
    def truncated(self) -> bool:
        return self.finish_reason == "length"


@dataclass(slots=True)
class Diagnosis:
    ok: bool
    kind: str = "ok"
    message_zh: str = ""
    next_action: str = ""
    raw: str = ""

    def describe(self) -> str:
        if self.ok:
            return self.message_zh or "连接正常"
        return f"{self.message_zh} {self.next_action}".strip()


class LLMError(Exception):
    def __init__(
        self,
        kind: str,
        message_zh: str,
        next_action: str = "",
        raw: str = "",
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(message_zh)
        self.kind = kind
        self.message_zh = message_zh
        self.next_action = next_action
        self.raw = raw
        # 只有网络层/限流这类"换一次可能就好了"的才置 True；配置类错误重试无意义（04 §6.4）
        self.retryable = retryable

    def __str__(self) -> str:
        return f"[{self.kind}] {self.message_zh} {self.next_action}".strip()


@runtime_checkable
class LLMBackend(Protocol):
    name: str

    def chat(
        self,
        messages: list[dict],
        *,
        timeout: float = 60.0,
        on_delta: DeltaCallback | None = None,
    ) -> ChatResult: ...

    def probe(self) -> Diagnosis: ...
