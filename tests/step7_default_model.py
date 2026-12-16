"""阶段 1 第 7 步验收：默认模型。

目标：`python -m src.cli --words "..."` 不带任何参数就能出文章。
全部离线，用临时 secrets.toml，不发真实请求。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import cli, config

KEY = "sk-default-SECRET-777"

SECRETS = f"""
[llm]
provider = "deepseek"
backend = "openai_compat"
timeout = 60

[provider.deepseek]
base_url = "https://api.deepseek.com/v1"
api_key = "{KEY}"
model = "deepseek-flash"

[provider.qwen]
base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
api_key = "{KEY}"
model = "qwen3.8-flash"
"""


def write(text: str) -> Path:
    path = Path(tempfile.mkdtemp()) / "secrets.toml"
    path.write_text(text, encoding="utf-8")
    return path


def main() -> int:
    print("0) 速度/稳度开关：thinking 落到 reasoning_effort")
    fast = SECRETS.replace('model = "deepseek-flash"\n', 'model = "deepseek-flash"\nthinking = false\n')
    cfg = config.load_config(write(fast))
    assert cfg.thinking is False and cfg.reasoning_effort == "none", cfg.reasoning_effort
    assert config.thinking_label(cfg) == "快速（不开思考）", config.thinking_label(cfg)
    print(f"  [ok] thinking=false → reasoning_effort=none → {config.thinking_label(cfg)}")

    stable = SECRETS.replace('model = "deepseek-flash"\n', 'model = "deepseek-flash"\nthinking = true\n')
    cfg = config.load_config(write(stable))
    assert cfg.thinking is True and cfg.reasoning_effort == "", repr(cfg.reasoning_effort)
    assert config.thinking_label(cfg) == "更稳（开思考）", config.thinking_label(cfg)
    print(f"  [ok] thinking=true → 不发该字段 → {config.thinking_label(cfg)}")

    both = SECRETS.replace(
        'model = "deepseek-flash"\n',
        'model = "deepseek-flash"\nthinking = false\nreasoning_effort = "low"\n',
    )
    cfg = config.load_config(write(both))
    assert cfg.reasoning_effort == "low", "显式 reasoning_effort 应优先于开关"
    print("  [ok] 两个都写时以 reasoning_effort 为准（精细值不被开关悄悄覆盖）")

    for bad in ('thinking = "也许"', "thinking = 2"):
        try:
            config.load_config(write(SECRETS.replace('model = "deepseek-flash"\n',
                                                     f'model = "deepseek-flash"\n{bad}\n')))
        except config.ConfigError as exc:
            assert "true 或 false" in str(exc), exc
        else:
            raise AssertionError(f"{bad} 应当报错")
    print("  [ok] 开关写错值（也许 / 2）明确报错，不会当成 True")

    print("1) [llm] provider 指向某家：地址/密钥/模型自动补齐")
    path = write(SECRETS)
    cfg = config.load_config(path)
    assert cfg.base_url == "https://api.deepseek.com/v1", cfg.base_url
    assert cfg.api_key == KEY
    assert cfg.model == "deepseek-flash", cfg.model
    assert cfg.provider == "deepseek"
    print(f"  [ok] {cfg.provider} / {cfg.model} / {cfg.base_url}")

    print("2) [llm] 里自己写了 model 时，以 [llm] 为准")
    text = SECRETS.replace('provider = "deepseek"', 'provider = "deepseek"\nmodel = "deepseek-v4-pro"')
    cfg = config.load_config(write(text))
    assert cfg.model == "deepseek-v4-pro", cfg.model
    print(f"  [ok] 仍用 [llm] 的 {cfg.model}")

    print("3) provider 段落里没有 model、[llm] 也没有：明确报「没指定模型」")
    text = SECRETS.replace('model = "deepseek-flash"\n', "")
    try:
        config.load_config(write(text))
    except config.ConfigError as exc:
        assert "模型" in str(exc) or "model" in str(exc).lower(), exc
        print(f"  [ok] {exc}")
    else:
        raise AssertionError("应当报配置错误")

    print("4) provider 名字写错：点名并列出已配的几家（不回显密钥）")
    text = SECRETS.replace('provider = "deepseek"', 'provider = "deepsek"')
    try:
        config.load_config(write(text))
    except config.ConfigError as exc:
        msg = str(exc)
        assert "deepsek" in msg and "deepseek" in msg and KEY not in msg, msg
        print(f"  [ok] {msg}")
    else:
        raise AssertionError("应当报配置错误")

    print("5) provider 段落填了名字但 api_key 是空的：提示「空段落会被跳过」")
    text = SECRETS.replace(f'api_key = "{KEY}"\nmodel = "deepseek-flash"', 'api_key = ""\nmodel = "deepseek-flash"', 1)
    try:
        config.load_config(write(text))
    except config.ConfigError as exc:
        msg = str(exc)
        assert "跳过" in msg or "api_key" in msg, msg
        print(f"  [ok] {msg}")
    else:
        raise AssertionError("应当报配置错误")

    print("6) auto 后端：配了可用密钥走真实接口")
    assert cli._auto_backend() in (config.BACKEND_OPENAI, config.BACKEND_DEMO)
    print(f"  [ok] 本机判定为 {cli._auto_backend()}")
    assert cli._auto_backend(provider="qwen") == config.BACKEND_OPENAI
    print("  [ok] 指定 --provider 时强制走真实接口")

    print("7) 什么都不配时退回离线示例，且不报错")
    empty = write("[llm]\nbackend = \"auto\"\n")
    cfg = config.load_config(empty, require_model=False, require_transport=False)
    assert not cfg.base_url and not cfg.api_key
    print("  [ok] 空配置可读出，auto 会走 demo_static")

    print("8) 命令行 --provider 覆盖 [llm] 的默认家")
    cfg = config.load_config(write(SECRETS))
    config.apply_provider(cfg, config.load_providers(write(SECRETS)), "qwen")
    assert cfg.model == "qwen3.8-flash" and cfg.provider == "qwen", cfg.model
    print(f"  [ok] 覆盖为 {cfg.provider} / {cfg.model}")

    print("9) 刚复制完模板、还没填 key：不报错，auto 退回离线示例")
    # 这是陌生人第一次运行的状态：provider 指着一家人人都有的名字，但那一家的 api_key 还是空的
    template = """
[llm]
provider = "deepseek"
backend = "auto"

[provider.deepseek]
base_url = "https://api.deepseek.com/v1"
api_key = ""
model = "deepseek-flash"
"""
    path = write(template)
    cfg = config.load_config(
        path, require_model=False, require_transport=False, skip_missing_provider=True
    )
    assert not cfg.base_url and not cfg.api_key and cfg.backend == "auto", cfg
    print("  [ok] skip_missing_provider 时把它当成还没配，返回空地址而不是抛错")

    saved = config.paths.SECRETS_FILE
    config.paths.SECRETS_FILE = path
    try:
        assert cli._auto_backend() == config.BACKEND_DEMO
        print("  [ok] auto 判定为 demo_static（不会一上来就 traceback）")
    finally:
        config.paths.SECRETS_FILE = saved

    print("10) 环境变量直接给地址与密钥时，优先于 [llm] provider 指向的空段落")
    text = template
    saved_env = {k: __import__("os").environ.get(k) for k in ("VOCAB_READER_BASE_URL", "VOCAB_READER_API_KEY")}
    __import__("os").environ["VOCAB_READER_BASE_URL"] = "https://example.invalid/v1"
    __import__("os").environ["VOCAB_READER_API_KEY"] = KEY
    try:
        cfg = config.load_config(path, require_transport=True, require_model=False)
        assert cfg.base_url == "https://example.invalid/v1" and cfg.api_key == KEY, cfg
        assert KEY not in str(cfg.model)
        print("  [ok] env 赢过 [provider.deepseek] 的空 key，不必为了试一家去改文件")
    finally:
        for k, v in saved_env.items():
            if v is None:
                __import__("os").environ.pop(k, None)
            else:
                __import__("os").environ[k] = v

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
