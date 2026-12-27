"""把高亮命中导出成对账基准（Python 侧）。

口径与 App 侧 `app/src/highlight.ts` 完全一致：**只用规则法、不带词库**，
因为手机上生成正文时也不查 lemma（`lexicon.db` 有这一列，但第一版没接）。
两边都跑同一份 fixture，命中序列必须逐条相同。

用法（在仓库根）：
    .venv\\Scripts\\python.exe app\\scripts\\check_highlight.py
输出：app/scripts/fixtures/highlight.expect.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src import checker, lexicon  # noqa: E402

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "highlight.json"
OUT = HERE / "fixtures" / "highlight.expect.json"


def hits(text: str, words: list[str]) -> list[dict]:
    """命中序列：位置、原文 token、归属的目标词。

    `forms` 先排序再取第一个命中：Python 的 set 迭代顺序不固定，不排序的话
    同一个 token 命中多个目标词时两边结果可能不同（不是逻辑错，是没定序）。
    """
    owner: dict[str, str] = {}
    for w in words:
        for f in sorted(lexicon.candidate_forms(w)):
            owner.setdefault(f, w)

    out: list[dict] = []
    for m in checker._TOKEN.finditer(text):
        token = m.group(0)
        for f in sorted(lexicon.candidate_forms(token)):
            w = owner.get(f)
            if w:
                out.append({"start": m.start(), "token": token, "word": w})
                break
    return out


def main() -> int:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    result = hits(data["text"], data["words"])
    OUT.write_text(
        json.dumps({"hits": result}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"{len(result)} 处命中 → {OUT.relative_to(ROOT)}")
    for h in result:
        print(f"  {h['start']:>4}  {h['token']:<12} → {h['word']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
