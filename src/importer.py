"""把用户粘进来的一段笔记，解析成词表（03 §4.2、04 §5）。

真实的输入长得像这样：

    1. abandon 放弃
    2) ABANDON
    abandon（放弃）
    abandon - v. 放弃
    give up 放弃
    naive、lasting; genuine

规则很简单，但**丢掉的东西必须能被说出来**：每条被丢的行/词都带原因和行号，
不做静默过滤。宁可让用户看到"这一行我当成词组放弃了"，也不要悄悄少给几个词——
少给的词不会进 prompt，最后只会表现为"覆盖率挺好，但我要的词没出现"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .lexicon import normalize_token

# 英文词形：以字母开头，可含撇号与连字符（don't / well-known）
_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019\-]*")
# 行号前缀：1. / 1) / 1、/ (1) / （1） / [1]
_INDEX = re.compile(r"^\s*(?:[\(（\[]\s*\d+\s*[\)）\]]|\d+\s*[\.\)、．:])\s*")
_INLINE_INDEX = re.compile(r"\d+\s*[\.\)、．]\s*")
_SEPARATORS = re.compile(r"[,，、;；\t]+")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_MAX_LEN = 45

# 音标：从词典 App / 网页复制下来的词条几乎都带它，形如
#   ambiguous /æmˈbɪgjuəs/adj. 模糊不清的
#   abandon [əˈbændən] v. 放弃
# 斜杠或方括号里那些字母会被 _WORD 当成"第二个英文单词"，整行就被判成词组丢掉了。
# 所以先把音标剥掉再找词。常见 IPA 字符（含重音与长音符号）都收在这里。
_IPA_CHARS = "ɪʊəɜɔɒæʌθðʃʒŋɑɡɛɹɾɐɘɵʉɨʏœːˈˌˑʰʲˠʷ"
_IPA = re.compile(f"[{_IPA_CHARS}]")
# 斜杠包起来的音标：/.../（不含换行，长度设上限免得吃掉正常文本里的斜杠）
_SLASH_PHONETIC = re.compile(r"/[^/\n]{1,40}/")
# 括号包起来的一段（圆括号、方括号、全角括号都算）
_BRACKETED = re.compile(r"[\[\(（]([^\]\)）\n]{1,40})[\]\)）]")

# 词条行的头：一个单词，紧跟一段音标（斜杠或方括号）。
# 课本与背词 App 的词条行长这样：
#   automotive /ˌɔːtəˈmɒtɪv/ a. connected with vehicles which are driven by engines 汽车的
# 剥掉音标之后，行里还剩「connected / with / vehicles ...」七八个英文词，整行被判成词组丢掉——
# 词是真的在行首，却被释义连累。认出「单词 + 音标」这个头，就只取那个词，后面整段释义不用管。
_PHONETIC_HEAD = re.compile(
    r"^([A-Za-z][A-Za-z'\u2019\-]*)\s*(?:/[^/\n]{1,40}/|\[[^\]\n]{1,40}\])"
)

# 词性标注，出现在释义里不该被当成目标词（v. n. adj. ...）
_POS = {
    "v", "vt", "vi", "n", "adj", "adv", "prep", "conj", "pron", "num",
    "art", "aux", "phr", "abbr", "pl", "sing", "abbr.",
}


@dataclass(slots=True)
class Dropped:
    raw: str
    reason: str
    line: int

    def describe(self) -> str:
        return f"第 {self.line} 行「{self.raw}」：{self.reason}"


def _is_word(token: str) -> tuple[bool, str]:
    """返回 (能不能当目标词, 不能的原因)。"""
    if len(token) > _MAX_LEN:
        return False, f"太长（超过 {_MAX_LEN} 个字符），像句子不像单词"
    if not _WORD.fullmatch(token):
        return False, "不是英文单词"
    if not re.search(r"[A-Za-z]", token):
        return False, "不是英文单词"
    return True, ""


def _strip_phonetic(line: str) -> str:
    """把音标从一行里剥掉，返回"只剩单词与释义"的文本。

    三种写法都见过：
    - `/æmˈbɪgjuəs/`：斜杠包起来，最常见；
    - `[əˈbændən]`、`(əˈbændən)`：方括号或圆括号包起来；
    - 干脆没有分隔符，`abandon əˈbændən`：最后兜底，删掉含音标字符的整段。

    括号里带中文的（`abandon（放弃）`、`（adj. 模糊的）`）**不动**——那是释义，
    后面靠"中文不参与取词"和词性表处理，剥掉反而会让释义消失。
    """
    line = _SLASH_PHONETIC.sub(" ", line)

    def _drop_bracket(match: re.Match[str]) -> str:
        inner = match.group(1)
        if _CJK.search(inner):
            return match.group(0)          # （放弃）这类是释义，保留
        if _IPA.search(inner) or not re.search(r"[A-Za-z]", inner):
            return " "                     # [əˈbændən] 与 [5] 这类是音标/序号，扔掉
        return match.group(0)              # (v.) / (also: ...) 交给后面的词性规则

    line = _BRACKETED.sub(_drop_bracket, line)
    # 兜底：没有括号也没有斜杠的音标，按空白切段后整段删掉
    return " ".join(piece for piece in line.split(" ") if not _IPA.search(piece))


def parse_pasted(text: str) -> tuple[list[str], list[Dropped]]:
    """解析粘贴文本，返回 (词表, 被丢掉的条目)。词表保序去重。"""
    words: list[str] = []
    dropped: list[Dropped] = []
    seen: set[str] = set()

    for lineno, raw_line in enumerate((text or "").splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        body = _INDEX.sub("", line)
        # 行内的序号（"abandon 2. lasting"）也去掉，只是排版噪音
        body = _INLINE_INDEX.sub(" ", body)
        # 「单词 + 音标」开头的词条行：只认行首那个词，后面的英文释义不参与取词。
        # 必须在剥音标之前做——剥完音标，「/.../」这条线索就没了（06 §2.47）。
        head = _PHONETIC_HEAD.match(body)
        if head and not _CJK.search(head.group(1)):
            body = head.group(1)
        # 音标先剥掉，否则斜杠里的字母会被当成"第二个单词"，整行被判成词组
        body = _strip_phonetic(body)

        words_before = len(words)
        pending: list[Dropped] = []

        # 逗号/顿号/分号分隔，通常一行里塞好几个词
        for segment in (s.strip() for s in _SEPARATORS.split(body)):
            if not segment:
                continue
            tokens = _WORD.findall(segment)
            # 去掉词性标记：它们是释义的一部分，不是用户要背的词
            candidates = [t for t in tokens if normalize_token(t) not in _POS]

            # 项目符号在 OCR 里常常被读成单个字母：△ → D、○ → O、□ → A。
            # 手写笔记几乎每行都以这种符号打头，于是「D guild n. 同一工作」成了两个英文词，
            # 整行被判成词组丢掉——实测一张 10 个目标词的笔记只活下来 1 个（06 §2.40）。
            # 只剥**段首**的单字母，剥完必须还有词：单字母本身当不了目标词，
            # 而「a good habit」这种真词组剥掉 a 之后仍有两个词，照样会被下面的规则挡掉。
            while len(candidates) > 1 and len(candidates[0]) == 1:
                candidates = candidates[1:]

            if not candidates:
                if _CJK.search(segment):
                    pending.append(Dropped(segment, "只有中文，没有英文单词", lineno))
                else:
                    pending.append(Dropped(segment, "没解析出英文单词", lineno))
                continue

            if len(candidates) > 1:
                # 同一段里出现两个以上英文词，多半是词组（give up / take off）。
                # 词组暂不支持：checker 与 prompt 都按单词工作，硬塞会变成永远命中不了的词。
                pending.append(
                    Dropped(segment, f"像词组（{' '.join(candidates)}），暂只支持单个单词", lineno)
                )
                continue

            ok, why = _is_word(candidates[0])
            if not ok:
                pending.append(Dropped(segment, why, lineno))
                continue

            word = normalize_token(candidates[0])
            if not word:
                pending.append(Dropped(segment, "清洗后为空", lineno))
                continue
            if word in seen:
                pending.append(Dropped(segment, f"重复（前面已收过 {word}）", lineno))
                continue
            seen.add(word)
            words.append(word)

        # 这一行既然已经收到词了，同行的纯中文片段就是释义（"模糊不清的，模棱两可的"），
        # 不是"被丢弃的单词"——报出来只会让用户以为漏了一堆词。
        got_word = len(words) > words_before
        dropped.extend(
            d for d in pending
            if not (got_word and d.reason.startswith("只有中文"))
        )

    return words, dropped


def describe_dropped(dropped: list[Dropped], limit: int = 8) -> str:
    """把丢弃清单压成一段能直接打印的话；太多时只列前 limit 条。"""
    if not dropped:
        return ""
    head = [d.describe() for d in dropped[:limit]]
    more = f"（另有 {len(dropped) - limit} 条未列出）" if len(dropped) > limit else ""
    return "；".join(head) + more
