"""配置读取与校验。代码里不出现 provider 分支，模型名只存在于配置。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from . import paths
from ._toml import TOMLDecodeError, load

BACKEND_OPENAI = "openai_compat"
BACKEND_OLLAMA = "ollama"
BACKEND_DEMO = "demo_static"
# 「看配置自己决定」：配了可用的一家就走真实接口，什么都没配就用离线示例。
# 用处是让 `python -m src.cli --words "..."` 不带参数也能得到用户想要的结果，
# 同时保证 clone 下来还没填 key 的人不会一上来就报错。
BACKEND_AUTO = "auto"
BACKENDS = (BACKEND_OPENAI, BACKEND_OLLAMA, BACKEND_DEMO, BACKEND_AUTO)

ENV_MAP = {
    "VOCAB_READER_BACKEND": "backend",
    "VOCAB_READER_BASE_URL": "base_url",
    "VOCAB_READER_MODEL": "model",
    "VOCAB_READER_API_KEY": "api_key",
    "VOCAB_READER_PROVIDER": "provider",
    "VOCAB_READER_REASONING_EFFORT": "reasoning_effort",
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
    # 默认显式给 8192：2026-12 实测 DeepSeek / Kimi / MiniMax 默认均开思考链，
    # 不传这个字段时平台默认上限会被思考内容吃光，正文返回空（表现为 E_EMPTY，
    # 很容易被误判成模型不会写）。20 个目标词的一次生成，思考+正文实测要 2400–3000 token，
    # 8192 留足余量；显式上限只在真用到时才计费，调大没有成本。
    # 填 0 表示不发送该字段，交给平台默认。
    max_tokens: int = 8192
    # None 表示不发送，用平台默认温度
    temperature: float | None = None
    # 思考链档位。空字符串 = 不发这个字段，用平台默认（多数模型默认就开思考）。
    # DeepSeek 实测：none 时首字 1.7s / 整篇 4.1s，默认要 11.7s / 13.2s——耗时几乎全在思考上。
    reasoning_effort: str = ""
    # 给普通用户看的开关：False = 快（不发思考），True = 更稳（用平台默认，即开思考）。
    # None = 没表态，完全交给 reasoning_effort。显式写了 reasoning_effort 时以它为准。
    thinking: bool | None = None
    # 默认用哪一家。[llm] provider = "deepseek" 时，地址/密钥/模型从 [provider.deepseek] 取。
    # 这样用户不必在 [llm] 里重复抄一遍密钥，也避免两处不一致。
    provider: str = ""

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
    model: str = ""
    max_tokens: int | None = None
    temperature: float | None = None
    reasoning_effort: str = ""
    thinking: bool | None = None


def _to_bool(value: object, *, where: str) -> bool:
    """配置文件里的开关：真/假、1/0、yes/no 都认，别的值明确报错而不是当 True。"""
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "是", "开"):
        return True
    if text in ("0", "false", "no", "off", "否", "关"):
        return False
    raise ConfigError(f"{where} 只能是 true 或 false。", f"当前值：{value!r}")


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
            model=str(section.get("model", "")).strip(),
        )
        # 空 key 视为「还没填」，整段跳过：这样五家的段落可以一直留在文件里，填一个用一 个
        if not item.api_key:
            continue
        if not item.base_url:
            raise ConfigError(
                f"[provider.{name}] 填了 api_key 但没有 base_url。",
                "补上这家服务商的接口地址，大多数以 /v1 结尾。",
            )
        for attr, cast in (("max_tokens", int), ("temperature", float), ("reasoning_effort", str)):
            value = section.get(attr)
            if value is None or value == "":
                continue
            try:
                setattr(item, attr, cast(value) if cast is not str else str(value).strip())
            except (TypeError, ValueError):
                raise ConfigError(
                    f"[provider.{name}] 的 {attr} 必须是数字。", f"当前值：{value!r}"
                ) from None
        if section.get("thinking") is not None:
            item.thinking = _to_bool(section["thinking"], where=f"[provider.{name}] thinking")
        providers[name] = item
    return providers


def _read_toml(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            return load(f)
    except TOMLDecodeError as exc:
        raise ConfigError(
            f"配置文件格式有误：{path.name}",
            f"第 {getattr(exc, 'lineno', '?')} 行附近。请检查引号是否成对、是否漏了等号。",
        ) from exc


def load_config(
    secrets_path: Path | None = None,
    *,
    require_model: bool = True,
    require_transport: bool = True,
    skip_missing_provider: bool = False,
) -> LLMConfig:
    """require_transport=False 时先不要求 base_url/api_key（值可能来自 [provider.名字]）。

    skip_missing_provider=True 时，指定的 provider 段落还没填 key（或名字根本不存在）
    不再报错，而是当成「还没配」原样返回空地址——auto 判定用它，
    这样刚 clone 下来复制完模板就能直接跑离线示例。
    """
    path = secrets_path or paths.SECRETS_FILE
    data = _read_toml(path)
    section = data.get("llm", {}) if isinstance(data, dict) else {}

    cfg = LLMConfig(
        backend=str(section.get("backend", BACKEND_OPENAI)).strip(),
        base_url=str(section.get("base_url", "")).strip(),
        model=str(section.get("model", "")).strip(),
        api_key=str(section.get("api_key", "")).strip(),
        provider=str(section.get("provider", "")).strip(),
        reasoning_effort=str(section.get("reasoning_effort", "")).strip(),
    )
    if section.get("thinking") is not None:
        cfg.thinking = _to_bool(section["thinking"], where="[llm] thinking")
    if os.environ.get("VOCAB_READER_THINKING"):
        cfg.thinking = _to_bool(os.environ["VOCAB_READER_THINKING"], where="环境变量 VOCAB_READER_THINKING")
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

    # 指定了默认 provider：地址、密钥、模型都从那一家的段落取，[llm] 里不必重复抄
    # 环境变量里若已经直接给了 address/密钥（CI、临时试一家），那它就是最外层，
    # 不再去动 provider 段——否则「模板里 provider 指向一个空段落」会把 env 的配置顶掉。
    explicit_transport = bool(
        os.environ.get("VOCAB_READER_BASE_URL") or os.environ.get("VOCAB_READER_API_KEY")
    )
    if cfg.provider and not explicit_transport:
        # 但 [llm] 里明确写了的 model 优先：想临时换模型只改一行，不必去动 provider 段
        explicit_model = cfg.model
        providers = load_providers(path)
        if skip_missing_provider and cfg.provider not in providers:
            # 这家还没填 key（空 key 的段落会被跳过）：当成还没配，不拦
            cfg.provider = ""
        else:
            apply_provider(cfg, providers, cfg.provider)
            if explicit_model:
                cfg.model = explicit_model

    # env 是最外层：再盖一次，保证它赢过 provider 段里的同名项
    for env_key, field_name in ENV_MAP.items():
        value = os.environ.get(env_key)
        if value:
            setattr(cfg, field_name, value.strip())

    return validate(cfg, require_model=require_model, require_transport=require_transport)


def apply_provider(
    cfg: LLMConfig, providers: dict[str, Provider], name: str
) -> LLMConfig:
    """把某一家 provider 的地址/密钥/模型/可选参数盖到 cfg 上，返回同一个对象。

    `[llm] provider` 与命令行 `--provider` 都走这里，避免两套写法各自实现一遍。
    """
    picked = providers.get(name)
    if picked is None:
        known = "、".join(sorted(providers)) or "（一家都没配）"
        raise ConfigError(
            f"没有名为 {name!r} 的 provider 可用。已配的有：{known}",
            f"在 secrets.toml 加一段 [provider.{name}] 并填 base_url 与 api_key；"
            "若已经填了，检查 api_key 是否为空——空的段落会被当成「还没填」跳过。",
        )
    cfg.provider = name
    cfg.base_url = picked.base_url
    cfg.api_key = picked.api_key
    if picked.model:
        cfg.model = picked.model
    if picked.max_tokens is not None:
        cfg.max_tokens = picked.max_tokens
    if picked.temperature is not None:
        cfg.temperature = picked.temperature
    if picked.reasoning_effort:
        cfg.reasoning_effort = picked.reasoning_effort
    if picked.thinking is not None:
        cfg.thinking = picked.thinking
    return cfg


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

    # 用户层开关落到具体字段：thinking=false → 发 reasoning_effort="none"；
    # thinking=true → 不发该字段（平台默认，DeepSeek 即开思考）。
    # 显式写了 reasoning_effort 时以它为准，否则"精细值"会被开关悄悄覆盖，很难查。
    if not cfg.reasoning_effort and cfg.thinking is not None:
        cfg.reasoning_effort = "" if cfg.thinking else "none"

    return cfg


def thinking_label(cfg: LLMConfig) -> str:
    """给界面/命令行用的一句话：当前是快还是稳。"""
    if cfg.reasoning_effort == "none":
        return "快速（不开思考）"
    if cfg.reasoning_effort:
        return f"思考档位 {cfg.reasoning_effort}"
    return "更稳（开思考）"


def ensure_template() -> Path:
    """首次运行若缺配置，落一份模板，避免用户面对空目录无从下手。"""
    target = paths.SECRETS_EXAMPLE_FILE
    if target.exists():
        return target
    paths.ensure_dirs()
    target.parent.mkdir(parents=True, exist_ok=True)
    return target
