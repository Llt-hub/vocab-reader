"""阶段 1 第 1~2 步的验收脚本：不依赖网络与 UI。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import config, paths  # noqa: E402
from src.models import GenParams, GenRecord, VocabPack  # noqa: E402


def expect_error(fn, label: str) -> None:
    try:
        fn()
    except config.ConfigError as exc:
        print(f"  [ok] {label} → {exc.message}")
        return
    raise AssertionError(f"{label} 应当报 ConfigError，但没有报错")


def main() -> int:
    print("1) paths")
    paths.ensure_dirs()
    print(f"  ROOT = {paths.ROOT.name}")
    assert paths.ROOT.name == "vocab-reader"
    for d in (paths.DATA_DIR, paths.LEXICON_DIR, paths.VOCAB_DIR, paths.RECORDS_DIR):
        assert d.is_dir(), d
    print("  [ok] 目录就绪，且无硬编码盘符")

    print("2) models 往返")
    pack = VocabPack(words=["analyse", "abandon"], batch_date="2026-12-16", source="paste",
                     raw="analyse\nabandon", dropped=["the"])
    back = VocabPack.from_dict(pack.to_dict())
    assert back == pack
    params = GenParams.from_dict({"level": "CET6", "genre": "科普", "unknown_field": 1})
    assert params.level == "CET6" and not hasattr(params, "unknown_field")
    print("  [ok] VocabPack / GenParams 序列化与未知字段容错")

    # 难度只开放 CET4 / CET6：大小写与连字符写法归一，非法值直接拒绝
    assert GenParams(level="cet4").level == "CET4"
    assert GenParams(level=" CET-6 ").level == "CET6"
    try:
        GenParams(level="考研")
    except ValueError as exc:
        print(f"  [ok] 非法难度被拒 → {exc}")
    else:
        raise AssertionError("level='考研' 应当报 ValueError，但没有报错")

    print("3) config 校验")
    expect_error(lambda: config.validate(config.LLMConfig(base_url="", model="m", api_key="k")), "空 base_url")
    expect_error(
        lambda: config.validate(config.LLMConfig(base_url="api.deepseek.com/v1", model="m", api_key="k")),
        "缺 http 协议头",
    )
    expect_error(
        lambda: config.validate(
            config.LLMConfig(base_url="https://x.com/v1/chat/completions", model="m", api_key="k")
        ),
        "base_url 多带了路径",
    )
    expect_error(lambda: config.validate(config.LLMConfig(base_url="https://x.com/v1", model="", api_key="k")), "空 model")
    expect_error(lambda: config.validate(config.LLMConfig(base_url="https://x.com/v1", model="m", api_key="")), "空 api_key")
    expect_error(
        lambda: config.validate(config.LLMConfig(base_url="https://x.com/v1", model="m", api_key=" sk-abc ")),
        "api_key 带空格",
    )
    expect_error(lambda: config.validate(config.LLMConfig(backend="chatgpt", base_url="https://x.com/v1")), "未知 backend")

    ok = config.validate(config.LLMConfig(base_url="https://x.com/v1", model="m", api_key="sk-abc"))
    assert ok.describe() == "openai_compat | m"
    demo = config.validate(config.LLMConfig(backend=config.BACKEND_DEMO))
    assert demo.backend == "demo_static" and not demo.needs_key
    ollama = config.validate(config.LLMConfig(backend=config.BACKEND_OLLAMA, model="qwen2.5", api_key="k"))
    assert ollama.base_url == "http://localhost:11434"
    print("  [ok] 合法配置通过；demo_static 不需要密钥；ollama 自动补默认地址")

    print("4) 缺配置文件时的行为")
    missing = ROOT / "docs" / "__no_such_secrets__.toml"
    expect_error(lambda: config.load_config(missing), "配置文件不存在")
    print("  [ok] 不抛裸异常，给的是人话")

    print("5) GenRecord 往返")
    record = GenRecord(id="r1", ts="2026-12-16T10:00:00", pack=pack, params=params, article="A text.")
    assert GenRecord.from_dict(record.to_dict()).to_dict() == record.to_dict()
    print("  [ok] 生成记录可落盘可回读")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
