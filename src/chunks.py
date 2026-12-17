"""把一份词表按「每篇最多几个词」切成几篇（依据：`06` §2.11.6）。

为什么需要它：覆盖率不是被「词多」拖累的，是被「每句要挂几个目标词」拖累的。
50 个词塞进一篇 600 词的文章，平均每 12 个词就得出现一个目标词，句子只能拿来挂词，
读起来像物品清单；17 个词放进 350 词，平均每句一个，句子还有余量讲自己的事。
实测（deepseek-flash、关思考）：17 词/篇 5 次全部 100%、1 轮、0.19 分、堆词句 1.2；
同一批 50 词整篇 2/3 达标、0.81 分、堆词句 6.7。

切法是**均分**而不是「装满了再剩一点」：50 词、上限 17 时是 17/17/16，
避免出现「17/17/16 里最后那篇只剩 5 个词」这种一头沉——词太少的那篇会碎成几句寒暄。
同理，18 词不拆成 9/9，宁可一篇写完（每篇至少 12 词才值得拆）。
"""

from __future__ import annotations

# 每篇词数上限。15–20 是实测出来的窗口，取中间偏上：再少篇数就多，再多就开始堆词。
DEFAULT_CHUNK = 17
# 每篇的下限：低于 12 词的那篇会碎成几句寒暄（测过 10 词档，读起来像短讯）。
# 宁可让唯一的一篇略微超过上限，也不拆出一个 9 词的小片。
MIN_PART = 12


def plan_sizes(n: int, chunk_size: int = DEFAULT_CHUNK) -> list[int]:
    """n 个词按上限切，返回每篇几个词（按词表顺序）。

    chunk_size <= 0、或 n 不超过上限时，就是一篇——不分篇时调用方拿到的仍是原来的行为。
    若按上限拆出来的每篇不足 MIN_PART，就减少篇数（最差退回一篇），不硬拆。
    """
    if n <= 0:
        return []
    if chunk_size <= 0 or n <= chunk_size:
        return [n]
    # 篇数向上取整；篇数一多，单篇就短，所以往下退到"每篇至少 MIN_PART"为止
    parts = (n + chunk_size - 1) // chunk_size
    while parts > 1 and n / parts < MIN_PART:
        parts -= 1
    # 余数分给前几篇，保证「最多差一个词」
    base, extra = divmod(n, parts)
    return [base + 1] * extra + [base] * (parts - extra)


def split_words(words: list[str], chunk_size: int = DEFAULT_CHUNK) -> list[list[str]]:
    """按 plan_sizes 给出的长度切开词表。顺序保持原样，不重排、不去重。"""
    groups: list[list[str]] = []
    start = 0
    for size in plan_sizes(len(words), chunk_size):
        groups.append(list(words[start : start + size]))
        start += size
    return groups


def describe(groups: list[list[str]]) -> str:
    """给人看的一句话，例如「3 篇（17/17/16）」；只有一篇时返回空串，界面上就不提分篇。"""
    if len(groups) <= 1:
        return ""
    return f"{len(groups)} 篇（{'/'.join(str(len(g)) for g in groups)}）"
