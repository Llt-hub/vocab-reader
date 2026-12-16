"""配置读取与校验。代码里不出现 provider 分支，模型名只存在于配置。"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import paths

BACKEND_OPENAI = "openai_compat"
BACKEND_OLLAMA = "ollama"
BACKEND_DEMO = "demo_static"
BACKENDS = (BACKEND_OPENAI, BACKEND_OLLAMA, BACKEND_DEMO)

ENV_MAP = {
    "VOCAB_READER_BACKEND": "backend",
    "VOCAB_READER_BASE_URL": "base_url",
    "VOCAB_READER_MODEL": "model",
    "VOCAB_READER_API_KEY": "api_key",
}
DEFAULT_BASE_URLS = {
    BACKEND_OLLAMA: "http://localhost:11434",
}


class ConfigError(Exception):
    """配置问题的可读错误。message 直接面向用户，next_action 说明下一步做什么。"""

    def __init__(self, message: str, next_action: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.next_action = next_action

    def __str__(self) -> str:
        return f"{self.message} {self.next_action}".strip()


@dataclass(slots=True)
class LLMConfig:
    backend: str = BACKEND_OPENAI
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    timeout: float = 60.0
    # 0 表示不发送该字段，交给平台默认；非零才写进请求体
    max_tokens: int = 0
    # None 表示不发送，用平台默认温度
    temperature: float | None = None

    @property
    def needs_key(self) -> bool:
        return self.backend in (BACKEND_OPENAI, BACKEND_OLLAMA)

    def describe(self) -> str:
        return f"{self.backend} | {self.model or '(未指定模型)'}"


def _read_toml(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(
            f"配置文件格式有误：{path.name}",
            f"第 {getattr(exc, 'lineno', '?')} 行附近。请检查引号是否成对、是否漏了等号。",
        ) from exc


def load_config(secrets_path: Path | None = None, *, require_model: bool = True) -> LLMConfig:
    path = secrets_path or paths.SECRETS_FILE
    data = _read_toml(path)
    section = data.get("llm", {}) if isinstance(data, dict) else {}

    cfg = LLMConfig(
        backend=str(section.get("backend", BACKEND_OPENAI)).strip(),
        base_url=str(section.get("base_url", "")).strip(),
        model=str(section.get("model", "")).strip(),
        api_key=str(section.get("api_key", "")).strip(),
    )
    if "timeout" in section:
        try:
            cfg.timeout = float(section["timeout"])
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                "timeout 必须是数字（秒）。", f"当前值：{section['timeout']!r}"
            ) from exc

    for env_key, field_name in ENV_MAP.items():
        value = os.environ.get(env_key)
        if value:
            setattr(cfg, field_name, value.strip())

    # 可选数字项：配置文件与同名的 VOCAB_READER_* 环境变量都能设，环境变量优先
    for key, cast in (("max_tokens", int), ("temperature", float)):
        raw = os.environ.get(f"VOCAB_READER_{key.upper()}") or section.get(key)
        if raw is None or raw == "":
            continue
        try:
            setattr(cfg, key, cast(raw))
        except (TypeError, ValueError):
            raise ConfigError(
                f"{key} 必须是数字。", f"当前值：{raw!r}"
            ) from None

    return validate(cfg, require_model=require_model)


def validate(cfg: LLMConfig, *, require_model: bool = True) -> LLMConfig:
    if cfg.backend not in BACKENDS:
        raise ConfigError(
            f"不认识的 backend：{cfg.backend!r}",
            f"可选项只有：{'、'.join(BACKENDS)}。",
        )

    if cfg.backend == BACKEND_DEMO:
        return cfg

    if cfg.backend == BACKEND_OLLAMA and not cfg.base_url:
        cfg.base_url = DEFAULT_BASE_URLS[BACKEND_OLLAMA]

    if not cfg.base_url:
        raise ConfigError(
            "还没有配置 base_url（大模型服务的接口地址）。",
            "例如 https://api.deepseek.com/v1；注意大多数服务需要带 /v1。",
        )
    if not cfg.base_url.startswith(("http://", "https://")):
        raise ConfigError(
            f"base_url 必须带 http:// 或 https:// 开头，当前是 {cfg.base_url!r}。",
            "检查是否漏了协议头，或误把密钥粘到了这一项。",
        )
    if cfg.base_url.rstrip("/").endswith("/chat/completions"):
        raise ConfigError(
            "base_url 只需填到 /v1 这一层，不要带 /chat/completions。",
            "例如填 https://api.deepseek.com/v1。",
        )

    if require_model and not cfg.model:
        raise ConfigError("还没有填 model（模型名）。", "填服务商文档里的模型标识，例如 deepseek-chat。")

    if cfg.needs_key:
        if not cfg.api_key:
            raise ConfigError("还没有填 api_key。", "在服务商控制台创建 API Key 后粘贴到这里。")
        if cfg.api_key != cfg.api_key.strip() or "\n" in cfg.api_key or " " in cfg.api_key:
            raise ConfigError(
                "api_key 里含有空格或换行。",
                "复制时通常多带了空格或换行，请重新复制，只保留密钥本身。",
            )

    if cfg.timeout <= 0:
        raise ConfigError("timeout 必须大于 0。", f"当前值：{cfg.timeout}")

    if cfg.max_tokens < 0:
        raise ConfigError(
            "max_tokens 不能是负数。", "填 0 表示不发送该字段、用平台默认值。"
        )

    if cfg.temperature is not None and not 0 <= cfg.temperature <= 2:
        raise ConfigError(
            f"temperature 应在 0 到 2 之间，当前是 {cfg.temperature}。",
            "写文章一般用 0.7–0.9；不想指定就删掉这一项，用平台默认。",
        )

    return cfg


def ensure_template() -> Path:
    """首次运行若缺配置，落一份模板，避免用户面对空目录无从下手。"""
    target = paths.SECRETS_EXAMPLE_FILE
    if target.exists():
        return target
    paths.ensure_dirs()
    target.parent.mkdir(parents=True, exist_ok=True)
    return target
