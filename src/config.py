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
    # 默认显式给 4096：2026-12 实测 DeepSeek / Kimi / MiniMax 默认均开思考链，
    # 不传这个字段时平台默认上限会被思考内容吃光，正文返回空（表现为 E_EMPTY，
    # 很容易被误判成模型不会写）。显式上限只在真用到时才计费，调大没有成本。
    # 填 0 表示不发送该字段，交给平台默认。
    max_tokens: int = 4096
    # None 表示不发送，用平台默认温度
    temperature: float | None = None

    @property
    def needs_key(self) -> bool:
        return self.backend in (BACKEND_OPENAI, BACKEND_OLLAMA)

    def describe(self) -> str:
        return f"{self.backend} | {self.model or '(未指定模型)'}"


@dataclass(slots=True)
class Provider:
    """一家服务商的地址与密钥。可以在 secrets.toml 里配多家，调用时按名字选。"""

    name: str
    base_url: str = ""
    api_key: str = ""
    max_tokens: int | None = None
    temperature: float | None = None


def load_providers(secrets_path: Path | None = None) -> dict[str, Provider]:
    """读 secrets.toml 里的 [provider.<名字>] 段。没配任何一家时返回空字典，不影响老配置。"""
    path = secrets_path or paths.SECRETS_FILE
    data = _read_toml(path)
    raw = data.get("provider", {}) if isinstance(data, dict) else {}
    if not isinstance(raw, dict):
        raise ConfigError(
            "[provider] 段写错了。",
            "写法是每家一个 [provider.名字] 段落，里面放 base_url 与 api_key。",
        )

    providers: dict[str, Provider] = {}
    for name, section in raw.items():
        if not isinstance(section, dict):
            raise ConfigError(
                f"[provider.{name}] 应当是一组键值。",
                f"写法：\n[provider.{name}]\nbase_url = \"https://...\"\napi_key = \"sk-...\"",
            )
        item = Provider(
            name=name,
            base_url=str(section.get("base_url", "")).strip(),
            api_key=str(section.get("api_key", "")).strip(),
        )
        # 空 key 视为「还没填」，整段跳过：这样五家的段落可以一直留在文件里，填一个用一 个
        if not item.api_key:
            continue
        if not item.base_url:
            raise ConfigError(
                f"[provider.{name}] 填了 api_key 但没有 base_url。",
                "补上这家服务商的接口地址，大多数以 /v1 结尾。",
            )
        for attr, cast in (("max_tokens", int), ("temperature", float)):
            value = section.get(attr)
            if value is None or value == "":
                continue
            try:
                setattr(item, attr, cast(value))
            except (TypeError, ValueError):
                raise ConfigError(
                    f"[provider.{name}] 的 {attr} 必须是数字。", f"当前值：{value!r}"
                ) from None
        providers[name] = item
    return providers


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


def load_config(
    secrets_path: Path | None = None,
    *,
    require_model: bool = True,
    require_transport: bool = True,
) -> LLMConfig:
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

    return validate(cfg, require_model=require_model, require_transport=require_transport)


def validate(
    cfg: LLMConfig, *, require_model: bool = True, require_transport: bool = True
) -> LLMConfig:
    """require_transport=False 时先不要求 base_url/api_key——它们的值可能来自
    别处（如 [provider.名字]）之后再填进来，用 provider 覆盖前不该先因为空值拒绝。"""
    if cfg.backend not in BACKENDS:
        raise ConfigError(
            f"不认识的 backend：{cfg.backend!r}",
            f"可选项只有：{'、'.join(BACKENDS)}。",
        )

    if cfg.backend == BACKEND_DEMO:
        return cfg

    if cfg.backend == BACKEND_OLLAMA and not cfg.base_url:
        cfg.base_url = DEFAULT_BASE_URLS[BACKEND_OLLAMA]

    if require_transport and not cfg.base_url:
        raise ConfigError(
            "还没有配置 base_url（大模型服务的接口地址）。",
            "例如 https://api.deepseek.com/v1；注意大多数服务需要带 /v1。",
        )
    if cfg.base_url and not cfg.base_url.startswith(("http://", "https://")):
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

    if require_transport and cfg.needs_key:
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
