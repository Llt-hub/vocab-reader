"""跨模块共享的数据结构。下游只读 words / batch_date / source，其余字段入口私有。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SOURCE_PASTE = "paste"
SOURCE_CSV = "csv"
SOURCE_OCR = "ocr"
SOURCE_BOOK = "book"
SOURCE_MANUAL = "manual"


@dataclass(slots=True)
class VocabPack:
    words: list[str]
    batch_date: str
    source: str
    raw: str | None = None
    extras: dict[str, Any] = field(default_factory=dict)
    dropped: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VocabPack:
        return cls(
            words=list(data.get("words", [])),
            batch_date=data["batch_date"],
            source=data.get("source", SOURCE_MANUAL),
            raw=data.get("raw"),
            extras=dict(data.get("extras", {})),
            dropped=list(data.get("dropped", [])),
        )


@dataclass(slots=True)
class WordEntry:
    word: str
    lemma: str = ""
    pos: str = ""
    definition: str = ""

    @property
    def has_definition(self) -> bool:
        return bool(self.definition)


@dataclass(slots=True)
class GenParams:
    level: str = "CET6"
    genre: str = "科普"
    target_words: int | None = None
    min_coverage: float = 0.9
    mode: str = "A"
    length_min: int | None = None
    length_max: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GenParams:
        known = {f for f in cls.__slots__}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass(slots=True)
class CoverageReport:
    hit: list[str]
    miss: list[str]
    rate: float
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.rate >= 1.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class GenRecord:
    id: str
    ts: str
    pack: VocabPack
    params: GenParams
    article: str
    translation: str = ""
    coverage: float = 0.0
    missed: list[str] = field(default_factory=list)
    attempts: int = 1
    model: str = ""
    backend: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ts": self.ts,
            "pack": self.pack.to_dict(),
            "params": self.params.to_dict(),
            "article": self.article,
            "translation": self.translation,
            "coverage": self.coverage,
            "missed": list(self.missed),
            "attempts": self.attempts,
            "model": self.model,
            "backend": self.backend,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GenRecord:
        return cls(
            id=data["id"],
            ts=data["ts"],
            pack=VocabPack.from_dict(data["pack"]),
            params=GenParams.from_dict(data.get("params", {})),
            article=data.get("article", ""),
            translation=data.get("translation", ""),
            coverage=float(data.get("coverage", 0.0)),
            missed=list(data.get("missed", [])),
            attempts=int(data.get("attempts", 1)),
            model=data.get("model", ""),
            backend=data.get("backend", ""),
        )


RESULT_KNOWN = "known"
RESULT_UNKNOWN = "unknown"
CONTEXT_AFTER_READING = "after_reading"
CONTEXT_REVIEW = "review"


@dataclass(slots=True)
class ReviewEvent:
    word_id: str
    batch_id: str
    event_ts: str
    result: str
    context: str = CONTEXT_AFTER_READING

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
