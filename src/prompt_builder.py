"""Prompt 渲染（04 §7、§14.4）。

优先级：文章合理 > 目标词覆盖 > 篇幅 > 水平。水平是可选约束，不是前提。
改动本文件必须同时提升 PROMPT_VERSION，否则旧缓存会被当成新结果。
"""

from __future__ import annotations

from .models import GenParams, VocabPack

PROMPT_VERSION = "7"

# 请求末尾的一句道谢。不承担任何约束功能，也**不能**替代上面那些硬约束：
# 它只是把「请你写」说成「请你写，谢谢」——对模型客气一点，不指望它因此更听话。
# 位置刻意放在指令段末尾：补轮时消息最后是待修的原文，道谢不能贴在原文后面，
# 否则模型可能把「谢谢」当成正文的一部分。代价只有 2–3 个 token，按单价折不到
# 0.00001 元，落在耗时噪声里（docs/06 §2.10）。
THANKS = "谢谢。"

LEVEL_LABEL = {
    "AUTO": "",
    "CET4": "四级（CET4）",
    "CET6": "六级（CET6）",
}

# 不设上限、只留一个下限：上限会逼模型压缩内容，而下限只在目标词很少时起作用。
# 实测（docs/06 §2.4）不写上限时 20 个词自然落在 307–445 词；5 个词可能掉到 160 词，
# 一篇短文容纳不下几个语境，记词效果就弱了，所以要有个地板。
# V0.7.17：句长约束全局化之后地板被吃掉了——同一批 10 个词，评论 226→163、说明 221→156，
# 句数没少、每句变短，总量就下来了。地板从 150 抬到 200，并写明「补细节而不是注水」，
# 否则模型会用重复观点把字数堆回来。
LENGTH_HINT = (
    "不设字数上限，以讲清一件事为准；但篇幅太短会让目标词缺少语境，所以不少于约 200 词；"
    "不够长时先补具体细节、例子或因果，不要靠重复观点、堆形容词凑字数，也不要写成提纲"
)

SYSTEM = (
    "你是一位为中文母语学习者撰写英语阅读材料的作者。\n"
    "第一原则：读起来必须像一篇正常人写的短文——主题明确、逻辑连贯、衔接自然。\n"
    "宁可少用一个目标词，也不要为了塞词写出别扭的句子、生硬的段落或不合常理的场景。\n"
    "硬约束：\n"
    "1. 目标词要用在该词常见、自然的搭配里，不改变词性来回避它；\n"
    "2. 若某个目标词确实无法自然融入，宁可不写它，也不要硬塞；\n"
    "3. 只输出英文正文，不输出标题、小标题、编号、注释或任何中文解释；\n"
    "4. 不使用 Markdown 标记，不使用列表，使用连续段落。"
)


def _word_list(pack: VocabPack) -> str:
    return "\n".join(f"{i}. {w}" for i, w in enumerate(pack.words, 1))


# 文体不能只给一个词（V0.7.13）：只写「文体：对话」，模型很容易写成带引号的叙述；
# 只写「叙事」也常滑回议论文。每个文体给一句「写成什么样」，并顺手把段落说清——
# 段落数不只为了好看：界面上的逐段翻译与细线都按段来，一大段就等于只有一个看点。
GENRE_FALLBACK = "读起来要像一个正常人写的短文：主题明确、分段自然。"

# 句长约束原本只写在「叙事」下面（V0.7.13 为了压住示例的 25 词长句），
# 结果另外四种文体放任自流：实测同一批 10 个词，议论平均句长 21.8、说明 20.1、评论 18.8，
# 各自都出现 28–32 词的长句，而叙事是 13.8 / 最长 18。读感差异几乎全来自句子长度，
# 所以从 V0.7.16 起把它提到公共要求里，对所有文体生效。
SENTENCE_HINT = (
    "句子：以 12–22 词为主，长句里最多一个从句，别把三件事塞进一句。"
)

GENRE_HINTS = {
    "说明": (
        "讲清一个概念、做法或现象：先给结论，再给依据与例子；"
        "分成 2–4 个自然段，每段 2–5 句；不要写成个人故事，也不要堆论文式名词。"
    ),
    "叙事": (
        "讲一件具体的事：有明确的人物、地点和起因，经过里有一个小转折，结尾落在一个具体结果上；"
        "用过去时叙述；分成 2–4 个自然段，每段 2–5 句；不要写成议论文。"
    ),
    "议论": (
        "提出一个明确观点并用理由支撑：先亮观点，再给 2–3 条理由或反例，最后回到观点；"
        "分成 2–4 个自然段，每段 2–5 句；不要用故事代替论证。"
    ),
    "评论": (
        "针对一个具体的作品、产品或事件发表看法：先说对象是什么，再评价好在哪、差在哪；"
        "语气像一篇报刊短评；分成 2–4 个自然段，每段 2–5 句。"
    ),
    "对话": (
        "写成两个人之间的对话，一句一行，格式为「Name: ...」；对话要真的推进"
        "（出现分歧、追问、让步或结论），不要用旁白替他们总结。"
    ),
}


def _length_line(params: GenParams) -> str:
    lo, hi = params.length_min, params.length_max
    if lo and hi:
        return f"篇幅：{min(lo, hi)}–{max(lo, hi)} 词。"
    return f"篇幅：{LENGTH_HINT}。"


def _requirements(pack: VocabPack, params: GenParams) -> list[str]:
    lines = [
        f"主题：从这些词义能自然共存的方向选，不要为凑词编造场景。",
        f"文体：{params.genre}——{GENRE_HINTS.get(params.genre, GENRE_FALLBACK)}",
        SENTENCE_HINT,
        _length_line(params),
        "覆盖：尽量让每个目标词至少出现一次；做不到就少用，并以句子自然为先。",
    ]
    label = LEVEL_LABEL.get(params.level, params.level)
    if label:
        lines.append(
            f"水平：整体词汇与句式接近中国大学英语{label}阅读，"
            "但不得以牺牲自然度为代价——自然度与水平冲突时，选自然。"
        )
    return lines


def build(pack: VocabPack, params: GenParams) -> list[dict]:
    if not pack.words:
        raise ValueError("词表为空，无法生成 prompt。")

    user = "\n".join([
        f"目标词（共 {len(pack.words)} 个）",
        _word_list(pack),
        "",
        "写作要求",
        *_requirements(pack, params),
        "",
        "请写一篇能自然容纳以上目标词的英语短文。先想清楚要讲什么，再动笔。",
        THANKS,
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
) -> list[dict]:
    """局部修复：只补缺失词所在的句子，其余尽量不动。

    允许模型放弃个别无法自然融入的词——合理性优先于覆盖率。
    修完必须重新整体校验，模型可能顺手改了别处（04 §7.2）。
    """
    if not missing:
        raise ValueError("没有缺失词，不需要修复。")

    user = "\n".join([
        "下面这篇文章漏用了这些目标词：",
        "、".join(missing),
        "",
        "请只修改必须修改的句子或段落，让上述词以常见自然的方式出现；",
        "其余内容尽量保持原样，不要重写全文。",
        "如果某个词确实无法自然加入，放弃它，不要为此写坏句子。",
        "",
        "写作要求",
        *_requirements(pack, params),
        "",
        f"只输出修改后的完整正文。{THANKS}",
        "",
        "原文",
        article.strip(),
    ])
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user},
    ]
