"""逐个校验 models.toml 里的模型标识是否真的可用。

每个候选只发一次极短请求（几个 token），用来在正式横评前把写错的模型名挑出来。
用法：python tools/check_models.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import candidates, config
from src.llm import LLMError, OpenAICompatBackend


def main() -> int:
    specs = candidates.load_candidates()
    providers = config.load_providers()
    base = config.load_config(require_model=False, require_transport=False)
    base.backend = config.BACKEND_OPENAI

    ok = bad = skipped = 0
    for spec in specs:
        if spec.provider and spec.provider not in providers:
            print(f"跳过  {spec.label}：没有配置 [provider.{spec.provider}]")
            skipped += 1
            continue
        try:
            cfg = spec.to_config(base, providers)
        except Exception as exc:
            print(f"配置  {spec.label}：{exc}")
            bad += 1
            continue

        backend = OpenAICompatBackend(cfg)
        try:
            result = backend.chat(
                [{"role": "user", "content": "Reply with exactly: ok"}], timeout=40
            )
        except LLMError as exc:
            print(f"失败  {spec.label}  [{exc.kind}] {exc.message_zh}")
            raw = (exc.raw or "").replace("\n", " ")[:120]
            if raw:
                print(f"      原文：{raw}")
            bad += 1
            continue
        print(f"可以  {spec.label}  → {result.model}（{len(result.text)} 字）")
        ok += 1

    print(f"\n可用 {ok}，失败 {bad}，跳过 {skipped}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
