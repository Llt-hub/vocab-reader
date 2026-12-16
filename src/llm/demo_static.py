"""离线示例后端：直接读 examples/，不发任何请求（03 §4.5、04 §6.2）。

返回的文章与用户这一批词无关，必须由调用方标注「离线示例，非本次生成」。
挑选策略：按与目标词的词形重合数排序，取最高的一篇；全不重合则取第一篇。
"""

from __future__ import annotations

import re
from pathlib import Path

from .. import paths
from ..lexicon import candidate_forms, normalize_token
from .base import ChatResult, Diagnosis, LLMError

WORDS_TAG = re.compile(r"<!--\s*words\s*:\s*(.+?)\s*-->", re.IGNORECASE | re.DOTALL)
NUMBERED = re.compile(r"^\s*\d+\.\s+(\S+)\s*$", re.MULTILINE)
SUFFIXES = (".md", ".markdown", ".txt")


class DemoStaticBackend:
    name = "demo_static"

    def __init__(self, examples_dir: Path | None = None) -> None:
        self.dir = examples_dir or paths.EXAMPLES_DIR
        self._cache: list[tuple[set[str], str, str]] | None = None

    def _load(self) -> list[tuple[set[str], str, str]]:
        if self._cache is not None:
            return self._cache
        items: list[tuple[set[str], str, str]] = []
        if self.dir.exists():
            for path in sorted(self.dir.iterdir()):
                if path.suffix.lower() not in SUFFIXES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                match = WORDS_TAG.search(text)
                words = set()
                if match:
                    words = {
                        normalize_token(w)
                        for w in re.split(r"[,\s]+", match.group(1))
                        if normalize_token(w)
                    }
                    text = WORDS_TAG.sub("", text)
                items.append((words, text.strip(), path.name))
        self._cache = items
        return items

    @staticmethod
    def _asked_words(messages: list[dict]) -> list[str]:
        for msg in reversed(messages):
            if msg.get("role") != "user":
                continue
            found = NUMBERED.findall(msg.get("content", ""))
            if found:
                return [normalize_token(w) for w in found if normalize_token(w)]
        return []

    def chat(
        self,
        messages: list[dict],
        *,
        timeout: float = 60.0,
        on_delta=None,
    ) -> ChatResult:
        # 离线示例没有"边生成边出字"这回事，忽略 on_delta，交给调用方一次性打印
        items = self._load()
        if not items:
            raise LLMError(
                "E_DEMO_EMPTY",
                f"离线示例目录里没有文章：{self.dir}",
                "放 1–3 篇英文短文（.md/.txt）进去，或用 --backend 指定真实后端。",
            )

        asked: set[str] = set()
        for word in self._asked_words(messages):
            asked |= candidate_forms(word)

        best = max(items, key=lambda it: len(asked & it[0]) if asked else 0)
        overlap = len(asked & best[0]) if asked else 0
        if asked and overlap == 0:
            best = items[0]

        return ChatResult(
            text=best[1],
            backend=self.name,
            model=f"offline-example:{best[2]}",
            usage={"offline": True, "overlap": overlap},
        )

    def probe(self) -> Diagnosis:
        items = self._load()
        if not items:
            return Diagnosis(
                ok=False,
                kind="E_DEMO_EMPTY",
                message_zh=f"离线示例目录为空：{self.dir}",
                next_action="放入 1–3 篇英文短文后再试。",
            )
        names = "、".join(name for _, _, name in items)
        return Diagnosis(ok=True, message_zh=f"离线示例可用（{len(items)} 篇）：{names}")
