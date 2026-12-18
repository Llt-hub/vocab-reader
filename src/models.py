"""跨模块共享的数据结构。下游只读 words / batch_date / source，其余字段入口私有。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SOURCE_PASTE = "paste"
SOURCE_CSV = "csv"
SOURCE_OCR = "ocr"
SOURCE_BOOK = "book"
SOURCE_MANUAL = "manual"

LEVEL_AUTO = "AUTO"
LEVEL_CET4 = "CET4"
LEVEL_CET6 = "CET6"
# AUTO = 只保证文章合理，不约束水平（默认档，见 04 §14.4）。
# 考研等其他档位等 prompt 模板与词库就绪后再加。
LEVELS = (LEVEL_AUTO, LEVEL_CET4, LEVEL_CET6)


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
    # 音标只在词典里有才填（真实词库里约两成没有），展示层的 `/.../` 由调用方加，
    # 这里存裸串，免得同一条数据在导出/测试里带上格式。
    phonetic: str = ""
    definition: str = ""

    @property
    def has_definition(self) -> bool:
        return bool(self.definition)


@dataclass(slots=True)
class GenParams:
    level: str = "AUTO"
    genre: str = "科普"
    target_words: int | None = None
    # 默认 1.0：用户要的是"我想背的词都出现"，0.9 那种"到 90% 就收工"会让人以为模型不行。
    # 代价是漏一个词就要多补一两轮（成本与耗时代价见 docs/06 §2.11）。
    min_coverage: float = 1.0
    mode: str = "A"
    length_min: int | None = None
    length_max: int | None = None

    def __post_init__(self) -> None:
        # 兼容 cet4 / CET-4 / " cet6 " 等写法，统一成 CET4 / CET6；非法值直接报错，不静默兜底。
        raw = self.level
        if raw is None:
            raise ValueError(f"难度不能为空。当前只支持 {'、'.join(LEVELS)}。")
        normalized = str(raw).strip().upper().replace("-", "").replace(" ", "")
        # 空白与 none/auto/不限 都视为"不约束水平"
        if normalized in ("", "NONE", "AUTO", "ANY", "不限"):
            normalized = LEVEL_AUTO
        if normalized not in LEVELS:
            raise ValueError(
                f"不支持的难度：{raw!r}。当前只支持 {'、'.join(LEVELS)}，"
                "考研等其他档位后续开放。"
            )
        self.level = normalized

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
class GenOutcome:
    """一次生成（可能含多轮修复）的结果。history 每轮一条，便于事后看退化过程。"""

    article: str
    report: "CoverageReport"
    attempts: int = 1
    history: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""
    backend: str = ""
    # 有几轮被 max_tokens 截断过。只记录不阻断：截断是参数问题，不是模型质量问题
    truncated_rounds: int = 0

    @property
    def truncated(self) -> bool:
        return self.truncated_rounds > 0

    @property
    def passed(self) -> bool:
        return not self.report.miss

    def to_dict(self) -> dict[str, Any]:
        return {
            "article": self.article,
            "report": self.report.to_dict(),
            "attempts": self.attempts,
            "history": list(self.history),
            "model": self.model,
            "backend": self.backend,
            "truncated_rounds": self.truncated_rounds,
        }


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
    # 被 max_tokens 截断的轮数；>0 时界面要给一句"建议调大 max_tokens"
    truncated_rounds: int = 0
    # 本次的速度/稳度档位（例如「快速（不开思考）」），只用于展示与回看
    mode: str = ""
    # 分篇生成时每篇一条；只生成一篇时为空列表（旧记录也没有这个字段，读进来当空）
    # 每项：{"index", "words", "article", "coverage", "missed", "attempts"}
    parts: list[dict[str, Any]] = field(default_factory=list)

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
            "truncated_rounds": self.truncated_rounds,
            "mode": self.mode,
            "parts": [dict(p) for p in self.parts],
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
            truncated_rounds=int(data.get("truncated_rounds", 0)),
            mode=data.get("mode", ""),
            parts=[dict(p) for p in data.get("parts", [])],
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
