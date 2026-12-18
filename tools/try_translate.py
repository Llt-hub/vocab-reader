"""英译中质量实测：拿现成文章的段落，用项目自己的后端翻一遍并记账。

用途是给「点段落看中文」这个功能定取舍：先确认 qwen3.8-flash 的英译中能不能读，
再决定值不值得接。不写进产品代码，只做一次性评估（结论记进 docs/06 §2.16）。

    python tools/try_translate.py                       # 默认取 examples / data/records 里的文章
    python tools/try_translate.py --provider qwen --model qwen3.8-flash
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import cli, config  # noqa: E402
from src.llm.base import LLMError  # noqa: E402

SYSTEM = (
    "你是英汉翻译。把用户给的英文段落译成简洁、通顺的现代汉语，"
    "保留原有的段落分隔；只输出译文，不要解释、不要加标题、不要保留英文原文。"
)


def pick_paragraphs(limit: int = 3, min_words: int = 40) -> list[tuple[str, str]]:
    """从落盘记录里挑几段够长的正文当样本。返回 [(来源, 段落)]。"""
    roots = [Path("data/records"), Path("examples")]
    out: list[tuple[str, str]] = []
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.glob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            for para in re.split(r"\n\s*\n", text):
                para = para.strip()
                if para.startswith(("#", "|", ">", "-", "*", "[")):
                    continue
                if len(para.split()) < min_words or "**" in para:
                    continue
                out.append((f"{root.name}/{path.name}", para))
                if len(out) >= limit:
                    return out
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="qwen")
    ap.add_argument("--model", default="qwen3.8-flash")
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    cfg = cli.resolve_config(config.BACKEND_OPENAI, provider=args.provider, model=args.model)
    backend = cli.build_backend(config.BACKEND_OPENAI, cfg)
    samples = pick_paragraphs(args.limit)
    if not samples:
        print("没找到可用样本：先跑一次生成，或把 examples/ 里的文章留下", file=sys.stderr)
        return 2

    rows = []
    for source, para in samples:
        t0 = time.time()
        try:
            res = backend.chat(
                [{"role": "system", "content": SYSTEM}, {"role": "user", "content": para}],
                timeout=90,
            )
        except LLMError as exc:
            rows.append({"来源": source, "英文": para, "错误": str(exc)})
            continue
        dt = time.time() - t0
        zh = res.text.strip()
        ratio = len(zh) / max(1, len(para))
        rows.append({
            "来源": source,
            "英文": para,
            "中文": zh,
            "耗时秒": round(dt, 1),
            "英文词数": len(para.split()),
            "中文长度比": round(ratio, 2),
            "usage": res.usage,
            "finish": res.finish_reason,
        })
        print(f"--- {source}（{len(para.split())} 词，{dt:.1f}s）---")
        print(zh)
        print()

    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写入 {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
