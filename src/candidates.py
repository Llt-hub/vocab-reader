"""模型候选清单（models.toml）的读取与配置派生。

清单只管“试哪些模型”，密钥与默认参数仍在 secrets.toml / 环境变量里。
这样清单可以进版本库、可以被别人改，也不会泄密钥。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import config, paths
from ._toml import TOMLDecodeError, load


@dataclass(slots=True)
class ModelSpec:
    label: str
    model: str = ""
    base_url: str = ""
    max_tokens: int | None = None
    temperature: float | None = None
    note: str = ""
    # 对应 secrets.toml 里 [provider.<名字>]；不填则用 [llm] 那一份
    provider: str = ""

    @property
    def key(self) -> str:
        """报告里用作行标识：优先 label，其次 model。"""
        return self.label or self.model

    def to_config(
        self, base: config.LLMConfig, providers: dict[str, config.Provider] | None = None
    ) -> config.LLMConfig:
        """在基础配置上叠加本候选的覆盖项；指定了 provider 就用那家的地址与密钥。"""
        providers = providers or {}
        base_url, api_key = base.base_url, base.api_key
        if self.provider:
            provider = providers.get(self.provider)
            if provider is None:
                known = "、".join(sorted(providers)) or "（一家都没配）"
                raise CandidateError(
                    f"候选 {self.label!r} 指定了 provider = {self.provider!r}，"
                    f"但 secrets.toml 里没有这一家。已配的有：{known}",
                    f"在 secrets.toml 加一段 [provider.{self.provider}]，"
                    "或把这条候选的 provider 改掉/删掉。",
                )
            base_url, api_key = provider.base_url, provider.api_key

        cfg = config.LLMConfig(
            backend=base.backend,
            base_url=self.base_url or base_url,
            model=self.model or base.model,
            api_key=api_key,
            timeout=base.timeout,
            max_tokens=self.max_tokens if self.max_tokens is not None else base.max_tokens,
            temperature=(
                self.temperature if self.temperature is not None else base.temperature
            ),
        )
        return config.validate(cfg, require_model=False)


class CandidateError(Exception):
    """清单文件本身有问题（缺失、格式坏、字段非法），与模型报错区分开。"""


def load_candidates(path: Path | None = None) -> list[ModelSpec]:
    target = path or paths.MODELS_FILE
    if not target.exists():
        raise CandidateError(
            f"没有找到模型清单：{target.name}。",
            "在项目根目录建一个 models.toml，内容形如 [[model]] 后跟 label 与 model。",
        )
    try:
        with target.open("rb") as f:
            data = load(f)
    except TOMLDecodeError as exc:
        raise CandidateError(
            f"清单格式有误：{target.name}",
            f"第 {getattr(exc, 'lineno', '?')} 行附近，检查引号是否成对。",
        ) from exc

    raw_items = data.get("model", [])
    if isinstance(raw_items, dict):  # 允许只写一个 [[model]] 时的容错
        raw_items = [raw_items]
    if not raw_items:
        raise CandidateError(
            f"{target.name} 里没有任何 [[model]] 段落。",
            "至少写一条：\n[[model]]\nlabel = \"DeepSeek V4 Flash\"\nmodel = \"deepseek-ai/DeepSeek-V4-Flash\"",
        )

    specs: list[ModelSpec] = []
    seen: set[str] = set()
    for i, item in enumerate(raw_items, 1):
        if not isinstance(item, dict):
            raise CandidateError(f"第 {i} 条 [[model]] 不是键值表。", "检查是否漏写了字段名。")
        spec = ModelSpec(
            label=str(item.get("label", "")).strip(),
            model=str(item.get("model", "")).strip(),
            base_url=str(item.get("base_url", "")).strip(),
            note=str(item.get("note", "")).strip(),
            provider=str(item.get("provider", "")).strip(),
        )
        if not spec.model:
            raise CandidateError(
                f"第 {i} 条 [[model]] 缺 model 字段。",
                "填服务商文档里的模型标识，例如 deepseek-ai/DeepSeek-V4-Flash。",
            )
        if not spec.label:
            spec.label = spec.model
        for attr, cast in (("max_tokens", int), ("temperature", float)):
            raw = item.get(attr)
            if raw is None or raw == "":
                continue
            try:
                setattr(spec, attr, cast(raw))
            except (TypeError, ValueError):
                raise CandidateError(
                    f"第 {i} 条 [[model]] 的 {attr} 不是数字：{raw!r}",
                    "要么删掉这一项继承 secrets.toml，要么填数字。",
                ) from None
        if spec.key in seen:
            raise CandidateError(
                f"清单里有重复的 label：{spec.key!r}。",
                "每个候选的 label 要唯一，否则结果表分不清谁是谁。",
            )
        seen.add(spec.key)
        specs.append(spec)
    return specs
