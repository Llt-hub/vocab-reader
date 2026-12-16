"""OpenAI 兼容后端（04 §6.2）。

只依赖最小公共约定：POST {base_url}/chat/completions、choices[0].message.content。
不假设厂商特性，不内置价目表，不打印密钥。
"""

from __future__ import annotations

import json
from typing import Any

import requests

from .. import config
from .base import ChatResult, DeltaCallback, Diagnosis, LLMError

KIND_TIMEOUT = "E_TIMEOUT"
KIND_NET = "E_NET"
KIND_AUTH = "E_AUTH"
KIND_NOT_FOUND = "E_NOT_FOUND"
KIND_QUOTA = "E_QUOTA"
KIND_BAD_REQUEST = "E_BAD_REQUEST"
KIND_SERVER = "E_SERVER"
KIND_NOT_JSON = "E_NOT_JSON"
KIND_SHAPE = "E_SHAPE"
KIND_EMPTY = "E_EMPTY"


def redact(text: str, secret: str) -> str:
    """任何要展示或落盘的文本，先过一遍这个。密钥不得出现在错误信息里（02 §1.3）。"""
    if not secret:
        return text
    return text.replace(secret, "***")


def _snippet(text: str, secret: str, limit: int = 200) -> str:
    return redact(" ".join((text or "").split()), secret)[:limit]


class OpenAICompatBackend:
    name = config.BACKEND_OPENAI

    def __init__(self, cfg: config.LLMConfig, *, session: requests.Session | None = None) -> None:
        self.cfg = cfg
        self.base_url = cfg.base_url.rstrip("/")
        self.model = cfg.model
        self.timeout = cfg.timeout
        self.session = session or requests.Session()
        # 有的平台不认 stream_options（会 400）。第一次遇到就把它关掉，别让整次生成失败。
        self.stream_usage = True

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }

    def _http_error(self, resp: requests.Response) -> LLMError:
        code = resp.status_code
        body = _snippet(resp.text, self.cfg.api_key)
        if code in (401, 403):
            return LLMError(
                KIND_AUTH,
                f"密钥无效或没有权限（HTTP {code}）。",
                f"重新去控制台复制一次 api_key；确认 {self.base_url} 与这个 key 是同一家服务商。",
                raw=body,
            )
        if code == 404:
            return LLMError(
                KIND_NOT_FOUND,
                f"地址或模型名不存在（HTTP 404）。",
                f"检查 base_url 是否要带 /v1，以及 model 是否为 {self.model!r}；"
                "有的服务商把「模型不存在」也报成 404。",
                raw=body,
            )
        if code == 429:
            return LLMError(
                KIND_QUOTA,
                "被限流或额度不足（HTTP 429）。",
                "先看服务商控制台的余额与限流记录；等一会儿再试，或换一个模型。",
                raw=body,
                retryable=True,
            )
        if code == 400:
            return LLMError(
                KIND_BAD_REQUEST,
                f"请求被拒绝（HTTP 400）。",
                "常见原因是模型名不对、该模型不支持当前参数，或内容触发了审核。",
                raw=body,
            )
        if code >= 500:
            return LLMError(
                KIND_SERVER,
                f"服务端故障（HTTP {code}）。",
                "这是对方的问题，不是你的配置。稍后重试；持续失败就去服务商状态页看。",
                raw=body,
                retryable=True,
            )
        return LLMError(
            KIND_SERVER,
            f"未识别的 HTTP {code}。",
            "把下面的原文连同服务商名、状态码一起搜索，或提 issue。",
            raw=body,
        )

    def _post(self, path: str, payload: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            resp = self.session.post(url, json=payload, headers=self._headers, timeout=timeout)
        except requests.Timeout as exc:
            raise LLMError(
                KIND_TIMEOUT,
                f"请求超时（{timeout:.0f} 秒）。",
                "网络慢或模型响应慢，可调大 timeout 再试；长文章更容易超时。",
                raw=str(exc),
                retryable=True,
            ) from exc
        except requests.RequestException as exc:
            raise LLMError(
                KIND_NET,
                f"连不上 {self.base_url}。",
                "检查网络、代理与 base_url 拼写；公司网络可能拦了 api 域名。",
                raw=str(exc),
                retryable=True,
            ) from exc

        if resp.status_code >= 400:
            raise self._http_error(resp)

        try:
            return resp.json()
        except ValueError as exc:
            raise LLMError(
                KIND_NOT_JSON,
                "对方返回的不是 JSON。",
                "多半是 base_url 指错了地方（例如指到了网页而不是 API）。",
                raw=_snippet(resp.text, self.cfg.api_key),
            ) from exc

    def chat(
        self,
        messages: list[dict],
        *,
        timeout: float = 0.0,
        on_delta: DeltaCallback | None = None,
    ) -> ChatResult:
        payload: dict[str, Any] = {"model": self.model, "messages": messages, "stream": False}
        # 只发用户显式配过的项：有的平台对多余参数直接 400
        if self.cfg.max_tokens:
            payload["max_tokens"] = self.cfg.max_tokens
        if self.cfg.temperature is not None:
            payload["temperature"] = self.cfg.temperature
        # 思考链档位：不填就不发，交给平台默认。实测这是耗时的大头（占 8–10 秒）。
        if self.cfg.reasoning_effort:
            payload["reasoning_effort"] = self.cfg.reasoning_effort
        timeout = timeout or self.timeout

        if on_delta is not None:
            try:
                return self._chat_stream(payload, timeout=timeout, on_delta=on_delta)
            except LLMError as exc:
                # 400 可能是 stream_options 引起的，而这时还没吐出任何正文，重发一次是安全的
                if exc.kind == KIND_BAD_REQUEST and self.stream_usage:
                    self.stream_usage = False
                    return self._chat_stream(payload, timeout=timeout, on_delta=on_delta)
                raise

        data = self._post("/chat/completions", payload, timeout=timeout)

        choices = data.get("choices")
        if not choices:
            # HTTP 200 但没有 choices：MiniMax 等平台在瞬时拥塞时这么回。属于一次性抖动，
            # 直接重发同一条请求通常就正常，所以标成可重试，别当成配置错误让人去改 base_url。
            raise LLMError(
                KIND_SHAPE,
                "对方返回 200 但没有 choices 内容。",
                "多半是平台瞬时抖动，重发一次通常就好；连续几次都这样就查服务商状态页。",
                raw=_snippet(str(data), self.cfg.api_key),
                retryable=True,
            )

        choice = choices[0]
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            raise LLMError(
                KIND_SHAPE,
                "返回结构不符合 chat/completions 约定。",
                "确认 base_url 指向的是 OpenAI 兼容接口，而不是别的服务。",
                raw=_snippet(str(data), self.cfg.api_key),
            )
        text = message.get("content")

        if not isinstance(text, str) or not text.strip():
            reasoning = message.get("reasoning_content") or ""
            finish = str(choice.get("finish_reason") or "")
            raise LLMError(
                KIND_EMPTY,
                "对方返回了空正文。",
                f"本次 max_tokens={self.cfg.max_tokens}，finish_reason={finish or '空'}。"
                "该模型默认开启思考链，思考 token 会吃掉 max_tokens——把它调大（8192 起）再试。",
                raw=f"思考内容 {len(reasoning)} 字；{_snippet(str(data), self.cfg.api_key)}",
                retryable=True,
            )

        return ChatResult(
            text=text.strip(),
            backend=self.name,
            model=str(data.get("model") or self.model),
            usage=data.get("usage") if isinstance(data.get("usage"), dict) else {},
            finish_reason=str(choice.get("finish_reason") or ""),
        )

    def _chat_stream(
        self, payload: dict[str, Any], *, timeout: float, on_delta: DeltaCallback
    ) -> ChatResult:
        """流式生成：边收边回调，最后仍然返回完整正文。

        只认 SSE 的 `data: {...}` 行；`[DONE]` 结束。思考链（reasoning_content）不回调，
        否则屏幕上会先滚一大段中文提纲——用户要的是文章，不是草稿。
        """
        body = dict(payload, stream=True)
        if self.stream_usage:
            body["stream_options"] = {"include_usage": True}

        try:
            resp = self.session.post(
                f"{self.base_url}/chat/completions",
                json=body,
                headers=self._headers,
                timeout=(min(timeout, 15.0), timeout),
                stream=True,
            )
        except requests.Timeout as exc:
            raise LLMError(
                KIND_TIMEOUT,
                f"请求超时（{timeout:.0f} 秒）。",
                "网络慢或模型响应慢，可调大 timeout 再试；长文章更容易超时。",
                raw=str(exc),
                retryable=True,
            ) from exc
        except requests.RequestException as exc:
            raise LLMError(
                KIND_NET,
                f"连不上 {self.base_url}。",
                "检查网络、代理与 base_url 拼写；公司网络可能拦了 api 域名。",
                raw=str(exc),
                retryable=True,
            ) from exc

        if resp.status_code >= 400:
            raise self._http_error(resp)

        parts: list[str] = []
        usage: dict[str, Any] = {}
        model = ""
        finish = ""
        try:
            for raw in resp.iter_lines():
                if not raw:
                    continue
                line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else raw.strip()
                if not line.startswith("data:"):
                    continue  # 注释行、event: 行、心跳
                chunk_text = line[5:].strip()
                if chunk_text == "[DONE]":
                    break
                try:
                    chunk = json.loads(chunk_text)
                except ValueError:
                    continue
                if chunk.get("model"):
                    model = str(chunk["model"])
                if isinstance(chunk.get("usage"), dict):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    if not isinstance(choice, dict):
                        continue
                    if choice.get("finish_reason"):
                        finish = str(choice["finish_reason"])
                    delta = choice.get("delta") or {}
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        parts.append(piece)
                        on_delta(piece)
        finally:
            resp.close()

        text = "".join(parts).strip()
        if not text:
            hint = (
                "finish_reason=length，说明思考链把 max_tokens 用光了"
                if finish == "length"
                else "finish_reason 不是 length，更像是平台不支持 stream 或触发了内容审核"
            )
            raise LLMError(
                KIND_EMPTY,
                "流式返回里没有正文。",
                f"本次 max_tokens={self.cfg.max_tokens}，{hint}。"
                "先把它调到 8192 重试；若确认不是这个原因，再用 --no-stream 对比一次。",
                raw=f"收到 {len(parts)} 段、finish_reason={finish or '空'}",
                retryable=True,
            )

        return ChatResult(
            text=text,
            backend=self.name,
            model=model or self.model,
            usage=usage,
            finish_reason=finish,
        )

    def probe(self) -> Diagnosis:
        """GET /models 探活，几乎不耗 tokens；不支持该端点时降级为一次极短 chat（04 §6.3）。"""
        try:
            resp = self.session.get(
                f"{self.base_url}/models",
                headers=self._headers,
                timeout=min(self.timeout, 15.0),
            )
        except requests.RequestException as exc:
            return Diagnosis(
                ok=False,
                kind=KIND_NET,
                message_zh=f"连不上 {self.base_url}。",
                next_action="检查网络与 base_url 拼写。",
                raw=str(exc),
            )

        if resp.status_code == 200:
            return Diagnosis(ok=True, message_zh=f"连接正常：{self.base_url}（{self.model}）")
        if resp.status_code in (404, 405, 501):
            return self._probe_by_chat()
        err = self._http_error(resp)
        return Diagnosis(ok=False, kind=err.kind, message_zh=err.message_zh,
                         next_action=err.next_action, raw=err.raw)

    def _probe_by_chat(self) -> Diagnosis:
        try:
            data = self._post(
                "/chat/completions",
                {"model": self.model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1},
                timeout=min(self.timeout, 20.0),
            )
        except LLMError as exc:
            return Diagnosis(ok=False, kind=exc.kind, message_zh=exc.message_zh,
                             next_action=exc.next_action, raw=exc.raw)
        if "choices" not in data:
            return Diagnosis(
                ok=False,
                kind=KIND_SHAPE,
                message_zh="这个地址不像 OpenAI 兼容接口。",
                next_action="base_url 通常需要以 /v1 结尾，参考服务商文档。",
            )
        return Diagnosis(ok=True, message_zh=f"连接正常（/models 不可用，已用最小请求验证）：{self.model}")
