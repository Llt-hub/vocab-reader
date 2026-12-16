"""Prompt 渲染（04 §7）。

档位是「篇幅 + 句法要求」的预设名，不是新的级别系统：难度仍由 GenParams.level 决定（04 §14.8）。
改动本文件必须同时提升 PROMPT_VERSION，否则旧缓存会被当成新结果。
"""

from __future__ import annotations

from .models import GenParams, VocabPack

PROMPT_VERSION = "1"

PRESETS: dict[str, dict] = {
    "basic": {
        "length": (150, 200),
        "syntax": "以简单句为主，避免长句与多层嵌套",
        "floor": None,
    },
    "standard": {
        "length": (220, 300),
        "syntax": "每段至少包含一个复合句",
        "floor": 0.03,
    },
    "advanced": {
        "length": (320, 450),
        "syntax": "每段至少包含两个复合句，适度使用非谓语结构与插入语",
        "floor": 0.12,
    },
}
DEFAULT_PRESET = "standard"

LEVEL_LABEL = {"CET4": "四级（CET4）", "CET6": "六级（CET6）"}

SYSTEM = (
    "你是一位为中文母语学习者撰写英语阅读材料的作者。\n"
    "硬约束：\n"
    "1. 每个目标词都必须以给定形式或它的正常屈折变化出现在正文中，至少一次；\n"
    "2. 不得用近义词替换目标词，不得改变词性来回避它；\n"
    "3. 行文自然，不为了塞词而堆砌；\n"
    "4. 只输出英文正文，不输出标题、小标题、编号、注释或任何中文解释；\n"
    "5. 不使用 Markdown 标记，不使用列表，使用连续段落。"
)


def _length(params: GenParams, preset: str) -> tuple[int, int]:
    lo, hi = PRESETS[preset]["length"]
    lo = params.length_min or lo
    hi = params.length_max or hi
    return (lo, hi) if lo <= hi else (hi, lo)


def _word_list(pack: VocabPack) -> str:
    return "\n".join(f"{i}. {w}" for i, w in enumerate(pack.words, 1))


def _requirements(pack: VocabPack, params: GenParams, preset: str) -> list[str]:
    cfg = PRESETS[preset]
    lo, hi = _length(params, preset)
    label = LEVEL_LABEL.get(params.level, params.level)
    lines = [
        f"难度：面向中国大学英语{label}水平的读者，词汇与句式都应落在该范围内。",
        f"文体：{params.genre}。",
        f"篇幅：{lo}–{hi} 词。",
        f"句法：{cfg['syntax']}。",
    ]
    if cfg["floor"]:
        lines.append(
            f"词汇：目标词应占全文约 {cfg['floor']:.0%} 以上；"
            "其余部分同样使用该水平的词汇，不要用初中级常用词填充。"
        )
    return lines


def build(pack: VocabPack, params: GenParams, *, preset: str = DEFAULT_PRESET) -> list[dict]:
    if preset not in PRESETS:
        raise ValueError(f"未知档位：{preset!r}，可用：{'、'.join(PRESETS)}")
    if not pack.words:
        raise ValueError("词表为空，无法生成 prompt。")

    user = "\n".join([
        f"目标词（共 {len(pack.words)} 个）",
        _word_list(pack),
        "",
        "写作要求",
        *_requirements(pack, params, preset),
        "",
        f"请写一篇包含以上全部 {len(pack.words)} 个目标词的英语短文。",
    ])
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user},
    ]


def build_repair(
    pack: VocabPack,
    params: GenParams,
    article: str,
    missing: list[str],
    *,
    preset: str = DEFAULT_PRESET,
) -> list[dict]:
    """局部修复：只补缺失词所在的句子，其余尽量不动。

    修完必须重新整体校验——模型可能顺手改了别处（04 §7.2 第 4 条）。
    """
    if not missing:
        raise ValueError("没有缺失词，不需要修复。")

    user = "\n".join([
        "下面这篇文章漏用了这些目标词：",
        "、".join(missing),
        "",
        "请只修改必须修改的句子或段落，让上述词以给定形式或正常屈折变化出现；",
        "其余内容尽量保持原样，不要重写全文。",
        "",
        "输出要求",
        *_requirements(pack, params, preset),
        "只输出修改后的完整正文。",
        "",
        "原文",
        article.strip(),
    ])
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user},
    ]
