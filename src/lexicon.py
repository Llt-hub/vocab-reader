"""词库加载、拼写校验与词形归一。

数据与代码分离：本模块不内置任何词库数据，数据缺失时降级为"不过滤"，
而不是把所有词判为非法——否则一次数据缺失就会让整个导入层丢词。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .models import WordEntry

_TOKEN_CLEAN = re.compile(r"^[^A-Za-z]+|[^A-Za-z]+$")
_SPLIT_HYPHEN = re.compile(r"[-\u2010-\u2015]")

IRREGULAR = {
    "am": "be", "is": "be", "are": "be", "was": "be", "were": "be", "been": "be", "being": "be",
    "has": "have", "had": "have", "having": "have",
    "does": "do", "did": "do", "done": "do", "doing": "do",
    "went": "go", "gone": "go", "goes": "go",
    "said": "say", "made": "make", "took": "take", "taken": "take",
    "came": "come", "saw": "see", "seen": "see", "knew": "know", "known": "know",
    "got": "get", "gotten": "get", "gave": "give", "given": "give",
    "found": "find", "thought": "think", "told": "tell", "became": "become",
    "left": "leave", "felt": "feel", "brought": "bring", "began": "begin", "begun": "begin",
    "kept": "keep", "held": "hold", "wrote": "write", "written": "write",
    "stood": "stand", "heard": "hear", "let": "let", "meant": "mean",
    "set": "set", "met": "meet", "ran": "run", "paid": "pay", "sat": "sit",
    "spoke": "speak", "spoken": "speak", "lay": "lie", "led": "lead",
    "grew": "grow", "grown": "grow", "lost": "lose", "fell": "fall", "fallen": "fall",
    "sent": "send", "built": "build", "understood": "understand", "drew": "draw",
    "drawn": "draw", "broke": "break", "broken": "break", "spent": "spend",
    "cut": "cut", "rose": "rise", "risen": "rise", "drove": "drive", "driven": "drive",
    "bought": "buy", "wore": "wear", "worn": "wear", "chose": "choose", "chosen": "choose",
    "children": "child", "men": "man", "women": "woman", "people": "person",
    "feet": "foot", "teeth": "tooth", "mice": "mouse", "data": "datum", "media": "medium",
}


def normalize_token(text: str) -> str:
    """只做小写与去首尾非字母字符；不做词形还原（那是 lemma 的职责）。"""
    return _TOKEN_CLEAN.sub("", text.strip().lower())


def _rule_candidates(word: str) -> list[str]:
    out: list[str] = []
    if word in IRREGULAR:
        out.append(IRREGULAR[word])
    if word.endswith("ies") and len(word) > 4:
        out += [word[:-3] + "y", word[:-1]]
    if word.endswith("ves") and len(word) > 4:
        out += [word[:-3] + "f", word[:-3] + "fe"]
    if word.endswith("es") and len(word) > 3:
        out += [word[:-2], word[:-1]]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 2:
        out.append(word[:-1])
    if word.endswith("ied") and len(word) > 4:
        out.append(word[:-3] + "y")
    if word.endswith("ed") and len(word) > 3:
        out += [word[:-2], word[:-1]]
        if len(word) > 4 and word[-3] == word[-4]:
            out.append(word[:-3])
    if word.endswith("ing") and len(word) > 4:
        base = word[:-3]
        out += [base, base + "e"]
        if len(base) > 2 and base[-1] == base[-2]:
            out.append(base[:-1])
    if word.endswith("ly") and len(word) > 4:
        out.append(word[:-2])
    out.append(word)
    seen: set[str] = set()
    return [w for w in out if w and not (w in seen or seen.add(w))]


def candidate_forms(word: str) -> set[str]:
    """一个词可能的等价形式（含原形），用于覆盖率匹配，不用于拼写校验。

    纯规则法：不读词库、不依赖 nltk 数据。宁可多给候选（覆盖率放宽），
    也不要少给（会产生假缺失，触发无意义的重试）。
    """
    key = normalize_token(word)
    if not key:
        return set()
    forms = {key}
    for part in _SPLIT_HYPHEN.split(key):
        part = normalize_token(part)
        if not part:
            continue
        forms.add(part)
        forms.update(f for f in _rule_candidates(part) if len(f) >= 3)
    return forms


class Lexicon:
    def __init__(self, entries: dict[str, WordEntry] | None = None, *, source: str = "none",
                 allow_nltk: bool = True) -> None:
        self._entries = entries or {}
        self.source = source
        self._lemmatizer = None
        self._nltk_ok = False
        if allow_nltk:
            self._init_nltk()

    def _init_nltk(self) -> None:
        try:
            import nltk
            from nltk.stem import WordNetLemmatizer

            nltk.data.find("corpora/wordnet")
            self._lemmatizer = WordNetLemmatizer()
            self._nltk_ok = True
        except Exception:
            self._nltk_ok = False

    @property
    def available(self) -> bool:
        return bool(self._entries)

    @property
    def lemma_engine(self) -> str:
        return "nltk" if self._nltk_ok else "rule"

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, word: str) -> bool:
        return self.is_word(word)

    def is_word(self, token: str) -> bool:
        word = normalize_token(token)
        if not word:
            return False
        if not self.available:
            return True
        return self._lookup(word) is not None

    def _lookup(self, word: str) -> WordEntry | None:
        if word in self._entries:
            return self._entries[word]
        for part in _SPLIT_HYPHEN.split(word):
            entry = self._entries.get(part)
            if entry is not None:
                return entry
        return None

    def get(self, word: str) -> WordEntry | None:
        return self._lookup(normalize_token(word))

    def define(self, word: str) -> str | None:
        entry = self.get(word)
        if entry is None or not entry.has_definition:
            return None
        return entry.definition

    def lemma(self, word: str) -> str:
        key = normalize_token(word)
        if not key:
            return ""
        if self._lookup(key) is not None:
            return self._entries[key].lemma if key in self._entries else key
        if self._nltk_ok and self.available:
            for pos in ("n", "v", "a", "r"):
                cand = self._lemmatizer.lemmatize(key, pos)
                if cand != key and self._entries.get(cand) is not None:
                    return cand
        for cand in _rule_candidates(key):
            if self._entries.get(cand) is not None:
                return cand
        return key


def _parse_entries(raw: object) -> dict[str, WordEntry]:
    entries: dict[str, WordEntry] = {}
    if not isinstance(raw, dict):
        return entries
    payload = raw.get("words") if isinstance(raw.get("words"), dict) else raw

    for key, value in payload.items():
        word = normalize_token(str(key))
        if not word:
            continue
        if isinstance(value, str):
            entries[word] = WordEntry(word=word, definition=value.strip())
            continue
        if isinstance(value, dict):
            entry = WordEntry(
                word=word,
                lemma=normalize_token(str(value.get("lemma", ""))) or word,
                pos=str(value.get("pos", "")).strip(),
                phonetic=str(value.get("phonetic", "")).strip(),
                definition=str(value.get("definition", value.get("translation", ""))).strip(),
            )
            for alias in value.get("aliases", []) or []:
                alias_word = normalize_token(str(alias))
                if alias_word:
                    entries.setdefault(alias_word, entry)
            entries[word] = entry
    return entries


# ---------- 考试标签：只读一个几十 KB 的索引，不动 lexicon.json ----------

EXAM_TAGS_FILE = "tags.json"
# 项目只做四六级，所以索引里只放这两个；ECDICT 还有 gk/zk/ky/toefl/ielts/gre，
# 要加就重跑 `tools/build_tags.py --keys cet4 cet6 ky`（词名进 JSON，体积线性涨）。
EXAM_KEYS = ("cet4", "cet6")
_TAGS_CACHE: dict[Path, dict[str, frozenset[str]] | None] = {}


def exam_tags(path: Path | None = None) -> dict[str, frozenset[str]] | None:
    """考试词表索引：`{"cet4": {词...}, "cet6": {词...}}`，没有这个文件就返回 None。

    单独一个文件、按需加载：`lexicon.json` 5.5 MB 是每个进程都要吃的，
    而「这批词里有几个六级词」只是一句提示，没理由让词库再多背 9 千个词名。
    查表一律小写比较（ECDICT 里 `China` 这类大写词条与粘贴框里的输入本来就是同一个人写的词）。
    """
    from . import paths as _paths

    target = path or (_paths.LEXICON_DIR / EXAM_TAGS_FILE)
    if target in _TAGS_CACHE:
        return _TAGS_CACHE[target]
    result: dict[str, frozenset[str]] | None = None
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = None
        if isinstance(raw, dict):
            built = {
                key: frozenset(str(w).strip().lower() for w in raw.get(key, []) if str(w).strip())
                for key in EXAM_KEYS
            }
            if any(built.values()):
                result = built
    _TAGS_CACHE[target] = result
    return result


def exam_tag_counts(words: list[str], tags: dict[str, frozenset[str]]) -> dict[str, int]:
    """一批词里各考试标签命中几个。

    只数「在表里」的，**不数「不在表里」**：词组库 58,185 词里有 43,255 个（74.3%）
    ECDICT 本来就没给考试标签，把「没标签」说成「不是六级词」就是错话。
    """
    seen = {normalize_token(w).lower() for w in words if normalize_token(w)}
    return {key: sum(1 for w in seen if w in tags.get(key, frozenset())) for key in tags}


# ---------- 词频排名：同样一份按需加载的索引 ----------

FREQ_FILE = "freq.json"
_FREQ_CACHE: dict[Path, dict[str, int] | None] = {}


def freq_ranks(path: Path | None = None) -> dict[str, int] | None:
    """词名（小写）→ 词频排名（越小越常用），没有这个文件就返回 None。

    实测 58,185 个词里 56,954 个有排名（97.9%），比考试标签的 25.7% 覆盖好得多，
    所以「这篇文章有多难」这件事，用词频当绝对刻度比用四六级标签靠得住。
    """
    from . import paths as _paths

    target = path or (_paths.LEXICON_DIR / FREQ_FILE)
    if target in _FREQ_CACHE:
        return _FREQ_CACHE[target]
    result: dict[str, int] | None = None
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = None
        if isinstance(raw, dict):
            words = raw.get("words")
            if isinstance(words, dict):
                built: dict[str, int] = {}
                for word, rank in words.items():
                    try:
                        value = int(rank)
                    except (TypeError, ValueError):
                        continue
                    if value > 0:
                        built[str(word).strip().lower()] = value
                if built:
                    result = built
    _FREQ_CACHE[target] = result
    return result


def load(path: Path | None = None, *, allow_nltk: bool = True) -> Lexicon:
    from . import paths as _paths

    target = path or _paths.LEXICON_FILE
    if not target.exists():
        return Lexicon(source="missing", allow_nltk=allow_nltk)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return Lexicon(source=f"unreadable:{target.name}", allow_nltk=allow_nltk)
    return Lexicon(_parse_entries(raw), source=str(target.name), allow_nltk=allow_nltk)


# ---------- 展示层：把一批词整理成四列 ----------

DASH = "—"


def _entry_for(word: str, lex: Lexicon) -> WordEntry | None:
    """只接受「确实就是这个拼写或它的原形」的条目。

    `Lexicon.get()` 会做连字符拆分（`well-known` 整体查不到时会拿到 `well`），
    在展示场景下那等于给用户一个错答案，宁可不显示。
    """
    key = normalize_token(word)
    entry = lex.get(key)
    if entry is None:
        return None
    if normalize_token(entry.word) == key or normalize_token(entry.lemma) == key:
        return entry
    return None


def display_rows(words: list[str], lex: Lexicon) -> list[dict[str, str]]:
    """一批词 → 「词形 / 音标 / 词性 / 中文释义」四列，顺序与传入一致。

    纯本地查表：不调模型、不改 prompt、不影响生成链路、不花 token。
    查不到的行照样保留并显示 `—`——「词典里没有这个词」本身就是用户要知道的信息，
    悄悄丢掉会让人以为漏了行。
    """
    rows: list[dict[str, str]] = []
    for word in words:
        entry = _entry_for(word, lex)
        if entry is None:
            rows.append({"词形": word, "音标": DASH, "词性": DASH, "中文释义": DASH})
            continue
        rows.append(
            {
                "词形": word,
                "音标": f"/{entry.phonetic}/" if entry.phonetic else DASH,
                "词性": entry.pos or DASH,
                "中文释义": entry.definition or DASH,
            }
        )
    return rows