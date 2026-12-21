"""vocab-reader 的 Streamlit 单页界面。

用法：`streamlit run app.py`

设计原则（与命令行保持一致，不在页面里另起一套逻辑）：
- 生成全部走 `cli.run()`，页面只负责收集参数、显示进度、展示结果；
- 页面能显示的信息不比命令行少：丢弃清单、覆盖率、缺失词、轮数、耗时、落盘路径；
- 生成过程中的正文是**边收边显示**的（复用 `highlight.StreamHighlighter`），
  思考链不显示——它只是模型在打草稿，给人看只会让人以为文章跑偏了。
"""

from __future__ import annotations

import html
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st
from streamlit import runtime

from src import (browser_store, chunks, cli, candidates, config, difficulty, export_ui, highlight, hosted,
                 importer, lexicon, ocr, paths, pricing, progress, records, schedule, study,
                 translate)

# 实测的「一篇大概多少钱」（元/篇，20 个词上下、含补轮）：(快速档, 开思考档)，None = 这一档没实测。
# 只有 qwen3.8-flash 两档在同一批 17 词上量过（06 §2.49：0.0013 / 0.0158），其余都只量过开思考（06 §2.1）。
# **它只用来给量级，不参与计价**（真记账看 token，pricing.py）。
# 为什么必须分开：思考链能吃掉大半 token，同一个模型换档差 12 倍；只报一个 0.008 而不说档位，
# 等于把贵 12 倍的那个价当成默认价——公共站默认「快速（不开思考）」。
MEASURED_PER_ARTICLE = {
    "deepseek-flash": (None, 0.006),
    "deepseek-v4-pro": (None, 0.038),
    "kimi-k3": (None, 0.218),
    "kimi-k3.1-pro": (None, 0.174),
    "glm-5.3-flash": (None, 0.0094),
    "glm-5.4": (None, 0.042),
    # 0.0082（06 §2.1，20 词）与 0.0158（06 §2.49，17 词）都是开思考，差 2 倍是因为思考链长度
    # 本身不稳定；对外统一用同批对照量到的 0.0158（09 §0 的「约 0.016」）。
    "qwen3.8-flash": (0.0013, 0.0158),
    "qwen3.7-plus": (None, 0.022),
    "deepseek-ai/DeepSeek-V4-Flash": (None, 0.0024),
    "Qwen/Qwen3-8B": (0.0, 0.0),
}


def _relaunch_in_streamlit() -> None:
    """裸跑时（`python app.py`，PyCharm 的「运行当前文件」就是这样）自动改用 streamlit 起服务。

    不这么做的话，脚本会在没有脚本运行上下文的环境里执行一遍：页面一个都不渲染，
    控制台刷一屏 `missing ScriptRunContext!`，退出码还是 0——看起来像"运行成功但没界面"，
    很容易被误判成代码坏了。
    """
    if runtime.exists() or os.environ.get("VOCAB_READER_NO_RELAUNCH"):
        return
    here = Path(__file__).resolve()
    print("检测到直接运行 python app.py：正在用 `streamlit run` 启动，浏览器稍后自动打开…")
    print("（下次也可以直接在终端执行：streamlit run app.py）")
    try:
        subprocess.run(
            [sys.executable, "-m", "streamlit", "run", str(here)],
            cwd=str(here.parent),
            check=False,
        )
    except KeyboardInterrupt:  # Ctrl+C 关服务属于正常退出
        pass
    raise SystemExit(0)

LEVEL_OPTIONS = {
    "不设水平（只看文章是否合理）": "AUTO",
    "四级（CET4）": "CET4",
    "六级（CET6）": "CET6",
}
# 默认叙事（V0.7.13）：第一次来的人要的是「我看懂了，这工具能用」，
# 不是「这像六级阅读」。说明排第二，专门留给想要考试味的人。
GENRE_OPTIONS = ["叙事", "说明", "议论", "评论", "对话"]
GENRE_HELP = (
    "叙事＝讲一件具体的事（最好懂，默认）；说明＝讲清一个概念或做法（最像考试阅读）；"
    "议论＝亮观点给理由；评论＝对某个作品/事件发议论；对话＝两个人一问一答"
)

SAMPLE = "ambiguous, coherent, empirical, feasible, legitimate, compensate"


# ---------- 配置相关 ----------

def _secrets_raw() -> dict:
    """平台给的那份配置，拼成一个统一的字典。

    两个来源，谁先谁后都行：Streamlit Community Cloud 给 `st.secrets`，
    魔搭创空间这类平台给环境变量（`VOCAB_READER_*`）。本机用户填的是
    `.streamlit/secrets.toml`，走 `config` 的老路径，三者不互相干扰。
    """
    try:
        raw = {key: st.secrets[key] for key in st.secrets}
    except Exception:  # 没有 secrets.toml 时 Streamlit 会直接抛异常
        raw = {}
    from_env = hosted.env_secrets()
    for key, value in from_env.items():
        if key not in raw:
            raw[key] = value
        elif isinstance(value, dict) and isinstance(raw.get(key), dict):
            for inner_key, inner_value in value.items():
                raw[key].setdefault(inner_key, inner_value)
    return raw


def _config_probe(raw: dict) -> list[str]:
    """托管平台上「我配了却不生效」的排查清单：只说键名与判定，绝不显示值。

    三种注入方式在不同平台各占一半：`st.secrets`、`VOCAB_READER_*` 环境变量、
    平台把密钥名原样当环境变量。前两种一直在读，第三种 V0.7.54 才补——
    这就是「密钥里明明设了 translate_daily_limit、线上却读到 0」的那次。
    """
    env = os.environ
    try:
        secret_keys = sorted(str(k) for k in st.secrets.keys())
    except Exception:  # 没有 secrets 时 Streamlit 会抛异常
        secret_keys = []
    prefixed = sorted(k for k in env if k.startswith("VOCAB_READER_"))
    plain = [k for k in ("daily_limit", "translate_daily_limit") if k in env]
    t_limit = hosted.translate_daily_limit(raw)
    return [
        f"`st.secrets` 顶层键：{'、'.join(secret_keys) or '（空）'}",
        f"`VOCAB_READER_*` 环境变量：{'、'.join(prefixed) or '（空）'}",
        f"平台原样注入的两个键：{'、'.join(plain) or '（没有）'}",
        f"判定：托管模式 {'开' if hosted.is_hosted(raw) else '关'}，"
        f"每天篇数 {hosted.daily_limit(raw)}"
        + ("（0 = 不限）" if hosted.daily_limit(raw) <= 0 else "")
        + f"，每天翻译 {t_limit}" + ("（0 = 不限次）" if t_limit <= 0 else " 次"),
    ]


def _visitor_info() -> tuple[str, str]:
    """返回（访客指纹，这个指纹是从哪来的）。第二项只用于日志排查。

    "ip"      = 平台给了 X-Forwarded-For，同一个人刷新也算同一个人（理想情况）
    "session" = 退到会话 id，刷新就换一个身份——限额会变成「按会话」而不是「按人」
    "anon"    = 两个都拿不到，所有人共用一个标识（最糟的情况，等于没有限额）
    """
    try:
        forwarded = str(st.context.headers.get("X-Forwarded-For", "") or "")
        ip = forwarded.split(",")[0].strip()
        if ip:
            return hosted.fingerprint(ip), "ip"
    except Exception:  # 老版本 Streamlit 没有 st.context
        pass
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        session_id = getattr(ctx, "session_id", "") if ctx is not None else ""
        if session_id:
            return hosted.fingerprint(f"session:{session_id}"), "session"
    except Exception:
        pass
    return hosted.fingerprint("anonymous"), "anon"


def _visitor() -> str:
    """只要指纹的老接口，留着给别处用。"""
    return _visitor_info()[0]


def _log(tag: str, **fields) -> None:
    """往 stderr 打一行记录，托管站点的「Manage app → Logs」里能直接看到。

    存在理由很朴素：访客打开页面不等于用过，而 Streamlit 的访客统计只有昵称和
    时间，看不出谁真的跑了一篇。有了这行，「今天有没有人生成过」不用再靠猜。

    约定：一行一条、字段少、时间用北京时间、方位信息只取指纹前 6 位——
    足够把同一个人的几次访问串起来，又不会留下可反查的 IP。
    """
    timestamp = datetime.now(timezone(timedelta(hours=8))).strftime("%m-%d %H:%M:%S")
    body = " ".join(f"{key}={value}" for key, value in fields.items())
    print(f"[vocab-reader] {timestamp} {tag} {body}".rstrip(), file=sys.stderr, flush=True)


def _providers() -> dict[str, config.Provider]:
    """secrets.toml 里已经填了 key 的几家。读坏了就让用户去修文件，不在这里吞掉。"""
    try:
        return config.load_providers()
    except config.ConfigError as exc:
        st.error(f"配置文件有问题：{exc}")
        return {}


def _transport_ready() -> bool:
    """当前是否能走真实接口（没 key 时页面会明说会走离线示例）。"""
    try:
        cfg = config.load_config(
            require_model=False, require_transport=False, skip_missing_provider=True
        )
    except config.ConfigError as exc:
        st.error(f"配置文件有问题：{exc}")
        return False
    return bool(cfg.base_url and cfg.api_key)


def _default_choice() -> tuple[str, str]:
    """配置里的默认是谁 —— 直接读一遍，页面要把名字写出来，别只写「默认」。"""
    try:
        cfg = config.load_config(
            require_model=False, require_transport=False, skip_missing_provider=True
        )
    except config.ConfigError:
        return "", ""
    return cfg.provider, cfg.model


def _catalog_models() -> dict[str, str]:
    """models.toml 里每家第一个候选的模型名。

    secrets.toml 里只填了 api_key、没写 model 的家，靠它补一个能用的名字，
    否则选择器上只能显示「默认模型」，选中还会因为「空 model」直接报错。
    """
    try:
        specs = candidates.load_candidates()
    except candidates.CandidateError:
        return {}
    out: dict[str, str] = {}
    for spec in specs:
        if spec.provider and spec.model:
            out.setdefault(spec.provider, spec.model)
    return out


def _shot_cost(cost: float | None) -> str:
    """读图这一次花了多少。一律按元写（owner 反馈：分会让人现算一遍）。

    三档精度：一角以上两位（0.22 元），一厘以上三位（0.016 元），再小就说「不到 0.001 元」。
    一厘以上给三位不是洁癖：开思考约 0.0158 元，两位会写成「0.02 元」，
    对外口径（09 §0 的「约 0.016」）就对不上了。
    """
    if cost is None:
        return "—"
    if cost <= 0:
        return "免费"
    if cost >= 0.1:
        return f"{cost:.2f} 元"
    if cost >= 0.001:
        return f"{cost:.3f} 元"
    return "不到 0.001 元"


def _short_money(model: str) -> str:
    """选择器里的极短价格标签：优先**默认档（快速）**的实测，没有就明写「开思考」。"""
    pair = MEASURED_PER_ARTICLE.get(model)
    if pair is None:
        return "未收录价"
    fast, think = pair
    if not fast and not think:
        return "免费"
    if fast is None:
        return f"开思考 {_shot_cost(think)}/篇"
    return f"{_shot_cost(fast)}/篇"


def _money_hint(model: str) -> str:
    """一个模型的量级提示：**必须说清档位**。

    表里大多是「开思考」的实测（思考链吃掉大半 token），而公共站默认快速档；
    只报一个数、不说是哪一档，读者会把贵 12 倍的那个当默认价（06 §2.49）。
    查不到就说查不到，不估。
    """
    pair = MEASURED_PER_ARTICLE.get(model)
    if pair is None:
        return "这一家没有实测花费，未收录单价"
    fast, think = pair
    if not fast and not think:
        return "免费模型"
    bits = []
    if fast is None:
        bits.append("快速档未实测")
    else:
        bits.append(f"快速档实测 {_shot_cost(fast)}")
    if think:
        bits.append(f"开思考实测 {_shot_cost(think)}")
    return "，".join(bits) + "（每篇）"


# ---------- 生成 ----------

def _article_markdown(record) -> str:
    """整篇或分篇的正文 Markdown。每篇只标自己的词表，别拿整张词表去标单篇。"""
    if record.parts:
        return "\n\n".join(
            f"**第 {p['index']} 篇（{len(p['words'])} 词 · 覆盖 {p['coverage']:.0%}）**\n\n"
            + highlight.mark(p["article"], p["words"], "markdown")
            for p in record.parts
        )
    return highlight.mark(record.article, record.pack.words, "markdown")


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]


def _article_blocks(record) -> list[tuple[str, str | None]]:
    """逐段拆开，给「段落下方的翻译条」用。返回 [(markdown, 纯文本或 None)]。

    `None` 表示这一块是小标题（「第 N 篇」），不是正文，不该有翻译条——
    给它加一条，点开只会看到「第 1 篇」被译成一句废话。
    高亮必须按「篇内词表」标：分篇时每篇只用到自己的那批词，拿整张词表去标，
    加粗的词会多出来，和逐篇覆盖率的数字对不上。
    """
    blocks: list[tuple[str, str | None]] = []
    if record.parts:
        for part in record.parts:
            head = f"**第 {part['index']} 篇（{len(part['words'])} 词 · 覆盖 {part['coverage']:.0%}）**"
            blocks.append((head, None))
            for para in _paragraphs(part["article"]):
                blocks.append((highlight.mark(para, part["words"], "markdown"), para))
    else:
        for para in _paragraphs(record.article):
            blocks.append((highlight.mark(para, record.pack.words, "markdown"), para))
    return blocks


# 已翻好的段落放在会话里：同一次会话里翻回去看、改设置重跑，都不该再花一次钱
TRANSLATE_STATE = "translations"
# 收起过的段落（细线再点一次 = 把中文藏回去）：细线常驻，才能再点开
TRANSLATE_HIDDEN = "translations_hidden"
# 整篇一次翻失败时的说明（模型没按段返回时，整块文本放在这里，不硬塞进某一段）
WHOLE_NOTE = "translation_whole_note"


# 读图的结果挂在会话里，键控的是「这张图的指纹」：同一张图只读一次。
# 不加这道闸的话，上传一次图之后每次 rerun（哪怕只是拖一下滑条）都会再花一次钱。
# V0.7.24 起支持一次传多张：`OCR_ITEMS` 是 {指纹: ImageRead}，多张图各读各的、互不覆盖。
OCR_ITEMS = "shot_items"
OCR_NOTES = "shot_notes"
# 勾选确认的选中项。换一批图要清掉，否则上一批的词会留在里面
OCR_PICK = "shot_pick"


@st.cache_resource(show_spinner=False)
def _ocr_reader(provider: str, model: str):
    """读图用的后端：地址和密钥跟生成共用，只把模型名换成视觉那一档。

    不复用 `_translator`：它缓存的是文本模型的后端，模型名不同，缓存键也不同，
    分开写比塞一个参数进去更不容易搞错。
    """
    try:
        cfg = cli.resolve_config(config.BACKEND_AUTO, provider=provider, model=model)
        return ocr.ocr_backend(cfg), ""
    except cli.CliError as exc:
        return None, str(exc)


@st.cache_resource(show_spinner=False)
def _translator(provider: str, model: str):
    """翻译和生成共用同一套后端配置，但**不共用同一次请求**（04 §15.1）。"""
    try:
        cfg = cli.resolve_config(config.BACKEND_AUTO, provider=provider, model=model)
        return cli.build_backend(cfg.backend, cfg), ""
    except cli.CliError as exc:
        return None, str(exc)


def _plain_groups(record) -> list[list[str]]:
    """正文按「篇」分组，组内按段：分篇 3 篇就是 3 组，单篇就是 1 组。

    翻译要跟着这个结构走（04 §15.10）：分篇的每篇是各自词表的独立短文，
    把三篇的段落合成一次请求既慢（实测 591 词 74 秒）又「一篇失败全篇空」。
    """
    if record.parts:
        return [_paragraphs(part["article"]) for part in record.parts]
    return [_paragraphs(record.article)]


def _take_translate(times: int = 1) -> str:
    """翻译前先扣次数；返回非空字符串 = 这笔没放行，内容直接给用户看。

    `times` 是这一次要发几个请求（分篇整篇翻 = 篇数），因为账单是一次请求一笔。
    本地跑、或平台没配 `translate_daily_limit` 时永远放行，也不记数——
    本机那份 key 是用户自己的，不该有「今天几次」这种东西。
    """
    if not ON_HOSTED or T_LIMIT <= 0:
        return ""
    quota = hosted.consume_translate(_visitor(), T_LIMIT, times=max(1, times))
    _log("TQ", who=_visitor()[:6], ok=quota.allowed, used=quota.used, asks=times)
    if quota.allowed:
        return ""
    return (f"今天的翻译次数用完了（每位访客每天 {T_LIMIT} 次请求，你已用 {quota.used} 次）。"
            "翻译和生成用的是同一把项目 key，所以只能给个上限——**生成文章不受影响**。"
            "明天再来，或者把仓库 clone 下来填自己的 key 跑（README 第一节就是三分钟跑通）。")


def _translate_whole_bar(
    groups: list[list[str]], *, provider: str, model: str, key: str, slot=None
) -> None:
    """正文上方那行「一次请求译完整篇」。

    整篇一次翻的意义只在连贯：代词、承接词、术语有全文才定得下来（04 §15.9）。
    它**不**改变生成链路——文章定稿后才翻，补轮重写也不会让译文变成旧稿的。
    翻完仍然折叠：每段还是要你点一下才展开，只是那时是 0 请求。

    分篇（≥2 篇）时按篇各发一次、并发上限 3（04 §15.10）：篇与篇之间没有指代关系，
    合起来翻只是把等待相加；按篇发还能让某一篇失败时其余篇照常显示。
    """
    groups = [[p for p in group if p.strip()] for group in groups]
    groups = [group for group in groups if group]
    if not groups:
        return
    plains = [p for group in groups for p in group]
    store: dict[str, str] = st.session_state.setdefault(TRANSLATE_STATE, {})
    hidden: set[str] = st.session_state.setdefault(TRANSLATE_HIDDEN, set())
    keys = [translate.cache_key(p, provider=provider, model=model) for p in plains]
    if all(k in store for k in keys):
        return  # 已经全篇都在了，这一行就没必要占版面

    parts_count = len(groups)
    # 按钮可以放进外部给的列里（和「看释义」同一行），但进度条、警告、说明都留在整宽，
    # 不能挤进半列——那会把进度条压成半截、把折叠块挤成竖条。
    target = st if slot is None else slot
    clicked = target.button(
        f"译整篇（{parts_count} 篇 · {parts_count} 次请求）" if parts_count > 1
        else "译整篇（1 次请求）",
        key=f"whole-{key}",
        help="一次请求把全文翻完，代词与术语前后一致；每段仍然要点开才看得到。"
             "这是一次真请求，会花钱（按 token 计，一次请求约 0.001 元）",
    )
    words = sum(len(p.split()) for p in plains)
    tail = ""
    if words >= 300:
        # 长文实测 591 词约 74 秒（06 §2.24）：先把预期说出来，别让人以为卡死
        est = round(5 + 0.12 * words) if parts_count == 1 else round(5 + 0.12 * words / parts_count)
        tail = (f"这篇 {words} 词，整篇翻大约要 {est} 秒，别急着刷新。"
                if parts_count == 1 else
                f"全文 {words} 词，按篇并发翻大约要 {est} 秒，别急着刷新。")
    st.caption(
        "整篇翻译让代词、承接词、术语前后一致；下面的每段也能单独点："
        "单独翻更省，但「她」「它们」这类指代可能悬空。"
        f"点一下就是一次真请求（按 token 计费，一次请求约 0.001 元；"
        f"这里是 {parts_count} 篇、{parts_count} 次请求，合计约 {parts_count * 0.001:.3f} 元）。" + tail
    )

    note = st.session_state.get(WHOLE_NOTE)
    if note:
        message, whole = note
        st.warning(message)
        if whole:
            with st.expander("整篇译文（模型没按段返回，没有硬塞进段落里）"):
                st.write(whole)

    if not clicked:
        return
    st.session_state.pop(WHOLE_NOTE, None)
    blocked = _take_translate(parts_count)
    if blocked:
        # 不 rerun：这一行就是这一次的结论，留在原地比闪一下更像话
        st.error(blocked)
        return
    backend, why = _translator(provider, model)
    if backend is None:
        st.session_state[WHOLE_NOTE] = (f"翻译失败：没有可用的模型配置（{why}）", "")
        st.rerun()
        return

    if parts_count == 1:
        with st.spinner("整篇翻译中…"):
            result = translate.translate_article(
                plains, backend=backend, provider=provider, model=model
            )
        _log("TRW", who=_visitor()[:6], ok=result.ok, cached=result.cached,
             kind=result.kind or "-")
        if result.ok:
            for cache_id, part in zip(keys, result.parts):
                store[cache_id] = part
                hidden.add(cache_id)  # 先收着：仍然要点开才看得到
        else:
            st.session_state[WHOLE_NOTE] = (result.message, result.whole)
        st.rerun()
        return

    # 分篇：按篇并发，进度「第 k/N 篇」；每篇失败只影响自己
    bar = st.progress(0.0, text=f"0/{parts_count} 篇")
    done = {"n": 0}

    def report(index: int, total: int, result) -> None:
        done["n"] += 1
        bar.progress(done["n"] / total, text=f"{done['n']}/{total} 篇")

    results = translate.translate_parts(
        groups, backend=backend, provider=provider, model=model, on_done=report
    )

    failures: list[str] = []
    raws: list[str] = []
    cursor = 0
    for index, (group, result) in enumerate(zip(groups, results), start=1):
        if result.ok and len(result.parts) == len(group):
            for cache_id, part in zip(keys[cursor:cursor + len(group)], result.parts):
                store[cache_id] = part
                hidden.add(cache_id)
        else:
            failures.append(f"第 {index} 篇没翻成：{result.message or '未知原因'}")
            if result.whole:
                raws.append(f"〔第 {index} 篇〕\n{result.whole}")
        cursor += len(group)
        _log("TRW", who=_visitor()[:6], ok=result.ok, cached=result.cached,
             kind=result.kind or "-", part=index)

    bar.empty()
    if failures:
        st.session_state[WHOLE_NOTE] = ("\n\n".join(failures), "\n\n".join(raws))
    st.rerun()



def _translate_strip(paragraph: str, *, provider: str, model: str, key: str) -> None:
    """段落下方那条「不写字」的可点细线：点一下出中文，再点同一段收起来。

    细线一直在：翻过的段再点就是收起/展开，不发请求、不花钱。
    """
    store: dict[str, str] = st.session_state.setdefault(TRANSLATE_STATE, {})
    hidden: set[str] = st.session_state.setdefault(TRANSLATE_HIDDEN, set())
    cache_id = translate.cache_key(paragraph, provider=provider, model=model)
    if cache_id in store and cache_id not in hidden:
        # 译文单独套一层容器，只为了给它留出「属于上一段」的间距与字号
        with st.container(key=f"trtxt-{key}"):
            st.caption(store[cache_id])

    # 细线必须锁在一个容器里：`.st-key-*` 是 Streamlit 给容器的类名，
    # 有了它才能只把这一条压到 12px，而不牵连「生成文章」那个按钮。
    with st.container(key=f"trbar-{key}"):
        clicked = st.button(
            " ",
            key=f"trbtn-{key}",
            help="点一下，看这段的中文",
            type="tertiary",
        )
    if not clicked:
        return
    if cache_id in store:
        # 已经有译文了：这一下是收起 / 再展开，纯前端，不问模型
        if cache_id in hidden:
            hidden.discard(cache_id)
        else:
            hidden.add(cache_id)
        st.rerun()
        return

    blocked = _take_translate(1)
    if blocked:
        st.error(blocked)
        return

    backend, why = _translator(provider, model)
    if backend is None:
        store[cache_id] = f"翻译失败：没有可用的模型配置（{why}）"
        st.rerun()
        return

    with st.spinner("翻译中…"):
        result = translate.translate_paragraph(
            paragraph, backend=backend, provider=provider, model=model
        )
    store[cache_id] = result.text if result.ok else result.message
    _log("TR", who=_visitor()[:6], ok=result.ok, cached=result.cached, kind=result.kind or "-")
    st.rerun()


# ---------- 读的时候：右侧浮出释义（V0.7.14） ----------
# 释义不该常驻：常驻等于随身字典，读的时候眼睛一路往下瞟，背词的力气就没了。
# 所以它只浮 N 秒就自己收走（默认 3 秒，侧栏 1–10 秒可调，也能整个关掉）。
# 3 秒不是拍的：10 个词的「词形 + 音标 + 词性 + 释义」按行扫要 3–4 秒，
# 1 秒的结果是「闪一下没看清、再点一次」，比常驻更频繁。
GLOSS_SHOW = "gloss_show"
GLOSS_SECONDS = "gloss_seconds"
GLOSS_CLICKS = "gloss_clicks"
GLOSS_DEFAULT_SECONDS = 3

# 每次点击换一个新容器 key（gloss-panel-<n>）与一个新动画名。
# 同一个 key 复用同一个 DOM 节点，浏览器不会重播 CSS 动画——实测第二次点下去
# opacity 仍是 0、visibility 仍是 hidden，也就是「点一次能用，之后再也点不出来」。
_GLOSS_CSS = """
<style>
[class*="st-key-gloss-panel-"] {{
  position: fixed; top: 88px; right: 12px; z-index: 999;
  /* 别用 display:flex：容器有 max-height + overflow，flex 子项默认 flex-shrink:1，
     10 行释义会被压扁成一团叠字（实测每行重叠约 10px）。这里就用普通块流。 */
  display: block;
  /* 视口 1500 px 以上，正文右侧才有 240 px 以上的真空；更窄时它会压在正文右缘上，
     所以背景做成半透明毛玻璃——让人一眼看出「这是临时浮上来的，不是页面内容」。
     V0.7.15 起整体收窄三分之一（300 → 200）：压在正文上的宽度从约 130 px 降到约 30 px，
     代价是中文释义要多折一行。 */
  width: clamp(153px, 14vw, 200px);
  max-height: 62vh; overflow: auto;
  background: rgba(255, 255, 255, .95);
  backdrop-filter: blur(6px);
  border: 1px solid #e3e3e3; border-radius: 12px;
  padding: 10px 14px 12px; box-shadow: 0 10px 28px rgba(0, 0, 0, .14);
  animation: gloss-fade-{n} {secs}s ease-in forwards;
}}
@keyframes gloss-fade-{n} {{
  0%   {{ opacity: 0; transform: translateX(10px); }}
  8%   {{ opacity: 1; transform: translateX(0); }}
  82%  {{ opacity: 1; }}
  100% {{ opacity: 0; visibility: hidden; pointer-events: none; }}
}}
[class*="st-key-gloss-panel-"] p {{
  margin: 0 !important;
}}
[class*="st-key-gloss-panel-"] .gloss-head {{
  font-size: 0.72rem; color: #8a8a8a; margin: 0 0 7px 0;
}}
[class*="st-key-gloss-panel-"] .gloss-row {{
  font-size: 0.78rem; line-height: 1.45; margin: 0 0 6px 0; word-break: break-word;
}}
[class*="st-key-gloss-panel-"] .gloss-row b {{ font-weight: 600; }}
/* 收窄后「词 + 音标 + 词性」已经占满一行，释义换行显示比挤在同一行更好读 */
[class*="st-key-gloss-panel-"] .gloss-zh {{ display: block; color: #333; }}
[class*="st-key-gloss-panel-"] .gloss-row::after {{ content: ""; display: block; }}
/* 手机上右侧没有留白：退化成一整条底栏，仍可滚动，仍会自己收走 */
@media (max-width: 640px) {{
  [class*="st-key-gloss-panel-"] {{
    top: auto; bottom: 12px; left: 12px; right: 12px; width: auto; max-height: 42vh;
    background: #fff;
  }}
}}
</style>
"""

# 四档评分按钮在小屏上必须**待在一行**（V0.7.46）。
# Streamlit 的 columns 在 640px 以下会把每一列撑满整行，四个按钮就变成四行竖排——
# 背一个词要来回滚四次，还得重新找「哪个是哪个」。这里只对本卡片生效，
# 不动全局 columns 的行为（生成页那边的横排在手机上堆叠是对的）。
_STUDY_CSS = """
<style>
@media (max-width: 640px) {
  .st-key-study-rate [data-testid="stHorizontalBlock"] {
    flex-wrap: nowrap !important;
    gap: 4px !important;
  }
  .st-key-study-rate [data-testid="stColumn"],
  .st-key-study-rate [data-testid="column"] {
    min-width: 0 !important;
    flex: 1 1 0 !important;
    width: auto !important;
  }
  .st-key-study-rate button {
    padding-left: 0 !important;
    padding-right: 0 !important;
    min-width: 0 !important;
  }
}
</style>
"""


def _gloss_line(row: dict[str, str]) -> str:
    """一行释义：**词** /音标/ 词性　中文。词典缺项就不写那一段，别堆一串破折号。"""
    phon = "" if row["音标"] == lexicon.DASH else f" {html.escape(row['音标'])}"
    pos = "" if row["词性"] == lexicon.DASH else f" {html.escape(row['词性'])}"
    meaning = "（词典里没有这个词）" if row["中文释义"] == lexicon.DASH else row["中文释义"]
    return (
        '<div class="gloss-row">'
        f'<b>{html.escape(row["词形"])}</b>{phon}{pos}'
        f'<span class="gloss-zh">{html.escape(meaning)}</span>'
        "</div>"
    )


def _gloss_bar(words: list[str], *, key: str, slot=None) -> None:
    """正文上方那行「看释义」+ 右侧浮层。

    纯本地查表：0 请求、0 花费，不进 prompt、不影响覆盖率。
    只列本批目标词（不提供任意词查询）——它回答的是「我刚背的这个词，文章里用的
    就是这个意思吗」，不是「帮我查这个生词」。
    """
    if not st.session_state.get(GLOSS_SHOW, True):
        return
    lex = _lexicon()
    if not lex.available:
        return  # 没词典就不给按钮，省得点了什么都不出
    secs = int(st.session_state.get(GLOSS_SECONDS, GLOSS_DEFAULT_SECONDS))
    target = st if slot is None else slot
    clicked = target.button(
        f"看释义（{secs} 秒）",
        key=f"glossbtn-{key}",
        help=f"右侧浮出本批目标词的中文释义，{secs} 秒后自己收走；本地词典，不发请求、不花钱。"
             "时长和开关在侧栏。",
    )
    if clicked:
        st.session_state[GLOSS_CLICKS] = st.session_state.get(GLOSS_CLICKS, 0) + 1

    n = st.session_state.get(GLOSS_CLICKS, 0)
    if not n:
        return
    rows = lexicon.display_rows(words, lex)
    body = "".join(_gloss_line(row) for row in rows)
    with st.container(key=f"gloss-panel-{n}"):
        # 一次性给一整块 HTML，不用「一行一个 st.markdown」：
        # 后者每个元素被 Streamlit 塞进一个 27px 高的容器里，两行释义直接溢出叠字
        # （实测 p 高 38px、容器 27px，行距重叠 11px）。一块 HTML 由浏览器自己排，稳。
        st.markdown(
            _GLOSS_CSS.format(n=n, secs=secs)
            + f'<div class="gloss-head">{len(rows)} 个目标词 · {secs} 秒后自动收起</div>'
            + body,
            unsafe_allow_html=True,
        )


def _show_article(record, *, provider: str = "", model: str = "") -> None:
    """正文逐段渲染，每段下面挂一条翻译细线（默认就在，不藏起来）。"""
    blocks = _article_blocks(record)
    col_tr, col_gl = st.columns([1, 1], gap="small")
    _translate_whole_bar(
        _plain_groups(record), provider=provider, model=model, key="main", slot=col_tr
    )
    _gloss_bar(list(record.pack.words), key="main", slot=col_gl)
    for index, (markdown, plain) in enumerate(blocks):
        st.markdown(markdown)
        if plain:
            _translate_strip(plain, provider=provider, model=model, key=str(index))



def _generate(
    words_text: str,
    *,
    level: str,
    genre: str,
    think: bool,
    provider: str,
    model: str,
    min_coverage: float,
    chunk_size: int | None,
):
    """跑一次生成，边跑边把正文写进页面。返回 (record, path, note, elapsed, dropped)。"""
    dropped: list[importer.Dropped] = []
    placeholder = st.empty()
    caption = st.empty()

    try:
        words = cli.parse_words(words_text)[0]
    except cli.CliError as exc:
        raise exc

    painter = highlight.StreamHighlighter(words, "markdown")
    shown = {"text": ""}
    started = time.perf_counter()

    def on_delta(piece: str) -> None:
        shown["text"] += painter.feed(piece)
        placeholder.markdown(shown["text"])

    def on_part(index: int, total: int, group: list[str]) -> None:
        # 分篇时先落地上一篇的尾巴，再写这一篇的小标题；只有一篇就什么都不做
        if total <= 1:
            return
        shown["text"] += painter.finish()
        shown["text"] += f"\n\n**—— 第 {index}/{total} 篇（{len(group)} 词）——**\n\n"
        placeholder.markdown(shown["text"])

    def on_round(attempt: int, kind: str) -> None:
        if attempt == 1:
            caption.caption("正文一到就打出来；前面这段等待是模型在打草稿。")
            return
        shown["text"] += painter.finish()
        placeholder.markdown(shown["text"])
        caption.caption(f"第 {attempt} 轮：补缺失词，重写全文…")

    # 页面里选择「离线示例」时（VOCAB_READER_BACKEND=demo_static）也能跑，方便自测
    backend_name = os.environ.get("VOCAB_READER_BACKEND") or config.BACKEND_AUTO

    record, path, note = cli.run(
        words_text,
        level=level,
        genre=genre,
        backend_name=backend_name,
        provider=provider,
        model=model,
        think=think,
        min_coverage=min_coverage,
        chunk_size=chunk_size,
        on_dropped=dropped.extend,
        on_delta=on_delta,
        on_round=on_round,
        on_part=on_part,
    )
    elapsed = time.perf_counter() - started
    caption.empty()
    # 流式阶段先整段铺；结束后清空，交给 _show_article 逐段渲染（每段下面才有翻译条）
    placeholder.empty()
    return record, path, note, elapsed, dropped


def _translated_text(record, *, provider: str, model: str) -> str:
    """会话里已经翻好的段落，按正文顺序拼成整篇中文（V0.7.60）。

    为什么从会话里取、而不是写进 `.md` 文件：译文是用户后来点出来的，生成那一刻
    还不存在；一篇没翻译过的文章也不该留一块空白。`_translate_whole_bar` 与
    `_translate_strip` 都按段落把译文存进 `TRANSLATE_STATE`，键是
    `translate.cache_key(段落文本, provider, model)`——所以要取得到，必须用
    **完全一样的段落文本**重算一次键，`_plain_groups` 给的正是那串文本。

    一段都没翻就返回空串（导出时不会多出空白）；只翻了一部分则在开头说明翻了几段，
    免得读者把「没翻的段」当成「漏翻了」。
    """
    store = st.session_state.get(TRANSLATE_STATE) or {}
    if not store:
        return ""
    plains = [p for group in _plain_groups(record) for p in group if p.strip()]
    if not plains:
        return ""
    got: list[str] = []
    for plain in plains:
        text = store.get(translate.cache_key(plain, provider=provider, model=model))
        if not text:
            continue
        text = text.strip()
        # 「翻译失败：…」是给界面看的占位，写进下载文件只会让人以为文章坏了
        if text.startswith("翻译失败"):
            continue
        got.append(text)
    if not got:
        # 模型没按段返回时，整篇译文落在 WHOLE_NOTE 里（`_translate_whole_bar` 的失败/兜底分支），
        # 不进 store —— 这里接一手，否则「翻了却下载不到」看起来就是 bug。
        note = st.session_state.get(WHOLE_NOTE)
        whole = (note[1] or "").strip() if note else ""
        if whole and not whole.startswith("翻译失败"):
            return "（模型没有按段返回，以下是整篇译文）\n\n" + whole
        return ""
    body = "\n\n".join(got)
    if len(got) < len(plains):
        return f"（译文：全文 {len(plains)} 段，这里只有翻过的 {len(got)} 段）\n\n" + body
    return body


def _show_result(
    record,
    path,
    note,
    elapsed: float,
    show_path: bool = True,
    *,
    provider: str = "",
    model: str = "",
) -> None:
    total = len(record.pack.words)
    hit = total - len(record.missed)

    c1, c2, c3 = st.columns(3)
    c1.metric("覆盖率", f"{record.coverage:.0%}", f"{hit}/{total} 个词")
    c2.metric("缺失词", f"{len(record.missed)} 个")
    c3.metric("耗时", f"{elapsed:.1f}s", f"{record.attempts} 轮")

    if record.parts:
        # 分篇时上面的大数字是几篇合起来的账，逐篇的账也得给，否则「哪篇漏了」看不出来
        st.caption(
            f"分篇：{len(record.parts)} 篇（"
            + "/".join(str(len(p["words"])) for p in record.parts)
            + " 词）｜合计覆盖 "
            + f"{hit}/{total}"
        )
        for part in record.parts:
            part_hit = len(part["words"]) - len(part["missed"])
            mark = "✅" if not part["missed"] else "⚠️"
            missed = "、".join(part["missed"]) if part["missed"] else "无"
            st.caption(
                f"{mark} 第 {part['index']} 篇：{len(part['words'])} 词，"
                f"覆盖 {part['coverage']:.0%}（{part_hit}/{len(part['words'])}），缺失：{missed}"
            )
    # 难度放在覆盖率下面：两个数一起看才有意义——覆盖 100% 但词汇全在四级以内，
    # 说明词进去了、难度没上去（04 §14.4）。
    _difficulty_line(record.article)

    if record.missed:
        st.warning(
            "这几词补了 "
            f"{record.attempts} 轮还是没写进去："
            + "、".join(record.missed)
            + "。它们大概和这篇的场景不兼容——换一个文体、或把「补轮门槛」降到 90% 接受漏词，"
            "比反复重发更省事。"
        )
    if record.truncated_rounds:
        st.error(
            f"{record.truncated_rounds} 轮输出被截断（`max_tokens` 偏小）。"
            "这不是模型的问题，先把 `max_tokens` 调大再看覆盖率。"
        )

    # 词义挂在目标词表上：能凭它确认「我背的这词，文章里用的就是这个意思」
    _show_gloss(record.pack.words)

    st.caption(f"来源：{note} ｜ 模型：{record.model} ｜ 模式：{record.mode or '—'}")
    if show_path:
        # 托管站点上这个路径在容器里（/mount/src/...），对访客没有意义，还会吓人一跳
        st.caption(f"已保存：{path}")
    # 两个出口：.txt 给手机（微信 / 备忘录 / WPS 都认纯文本），.md 留排版。
    # 控件本体在 src/export_ui.py，三处出口共用一套写法。
    # 已经翻好的中文跟着一起走（V0.7.60）：正文后面隔 6 个空行，没翻就原样导出。
    export_ui.article_downloads(
        path.read_text(encoding="utf-8"),
        path.stem,
        translation=_translated_text(record, provider=provider, model=model),
        explain=True,
    )


# ---------- 第一次进来看到的示例 ----------

# 访客打开页面时，词框是空的。让人先贴词、等二十秒，才知道这东西好在哪，
# 多数人不会给这个耐心。所以第一次进来直接把一篇成品摆出来——
# 静态文本，不调模型、不耗额度、不用等。
DEMO_WORDS = (
    "ambiguous, coherent, empirical, feasible, legitimate, "
    "compensate, reluctant, verify, fragile, concede"
)

# 叙事版示例（V0.7.13）。旧版是「说明 + 6 个学术词」，句子 25 词起步、名词化密，
# 第一屏就劝退——而示例的唯一任务是让人「读懂了、想点翻译」。换成一件具体的事：
# 小镇博物馆收到一幅来路不明的画，策展人验材料、家属主张权利、最后达成折中。
# 10 个词一轮全用上（真跑出来的，不是编的），句子短、能靠情节猜生词。
DEMO_ARTICLE = (
    "Dr. Aris stood in the quiet university lab, staring at data that felt deeply "
    "**ambiguous**. He had spent months trying to prove his theory was **legitimate**, "
    "but the results remained unclear. His colleague, Sarah, looked **reluctant** to help him "
    "**verify** the findings because she suspected a methodological error. She argued that "
    "without **coherent** evidence, their **empirical** claims would not be **feasible** "
    "for publication. Aris knew he could not **compensate** for this lack of clarity with "
    "mere enthusiasm or hope.\n\n"
    "The situation grew tense as they debated whether to discard the experiment entirely. "
    "Sarah insisted that the **fragile** nature of their current hypothesis made further "
    "testing risky and potentially wasteful. Aris, however, felt compelled to "
    "**concede** that her skepticism had merit. He realized that forcing a conclusion now "
    "would only damage their professional reputation. They needed a new approach that "
    "addressed the core inconsistencies rather than ignoring them.\n\n"
    "After a long night of reworking the protocol, they finally found a way to isolate the "
    "variables correctly. The new data emerged clearly, offering strong support for their "
    "initial assumptions. Aris thanked Sarah for her critical eye, which had saved them from "
    "a major mistake. Their partnership strengthened through this challenge, proving that "
    "honest scrutiny is vital in scientific work."
)


def _show_demo(*, provider: str = "", model: str = "") -> None:
    st.divider()
    st.markdown("#### 先看一篇现成的：这就是它给你的东西")
    st.caption(f"示例词表：{DEMO_WORDS}")
    # 示例也逐段渲染并挂细线：第一次来的人先摸到「能点」，再自己去生成。
    # 翻译走的还是同一套按段请求 + 缓存，只是段落原文里不能带 `**` 高亮标记。
    demo_plains = [para.replace("**", "") for para in _paragraphs(DEMO_ARTICLE)]
    col_tr, col_gl = st.columns([1, 1], gap="small")
    _translate_whole_bar(
        [demo_plains], provider=provider, model=model, key="demo", slot=col_tr
    )
    _gloss_bar([w.strip() for w in DEMO_WORDS.split(",") if w.strip()], key="demo", slot=col_gl)
    for index, para in enumerate(_paragraphs(DEMO_ARTICLE)):
        st.markdown(para)
        _translate_strip(
            para.replace("**", ""),
            provider=provider,
            model=model,
            key=f"demo-{index}",
        )

    c1, c2, c3 = st.columns(3)
    c1.metric("覆盖率", "100%", "10/10 个词")
    c2.metric("缺失词", "0 个")
    c3.metric("生成轮数", "1 轮", "没有补轮")
    # 把「如实报」这件事在示例里就说清楚，别让人以为它只会报喜
    st.caption(
        "这是示例词表在 `qwen3.8-flash` 上的一次真实输出（水平 AUTO · 文体 叙事，"
        "预置文本，不占用你的额度）。换成你自己贴的词，覆盖率和轮数都是当场算的；"
        "漏了哪几个词会逐条列在这儿，不假装成功。"
    )
    st.caption(
        "⚠️ 示例文章**本身**不要钱，但它下面的翻译是真请求：这篇 499 词，整篇翻约 0.003 元；"
        "单段一次约 0.001 元。花的是本站的 key，不是你的额度。"
    )
    # 示例也报难度：第一次来的人先看见「它真的会数」，而不是听它自我介绍。
    _difficulty_line(DEMO_ARTICLE)
    st.info("上面填你的词表 → 点「生成文章」，就有一篇属于你的短文。")


@st.cache_resource(show_spinner=False)
def _lexicon() -> lexicon.Lexicon:
    """词典只建一次，之后每次 rerun 直接复用。

    58,185 条建索引本机实测 0.18 秒，Streamlit 每点一下就重跑整个脚本，
    不缓存等于每次交互都白等一遍。展示只需查表，传 allow_nltk=False——
    默认路径会去找 nltk 的 wordnet 数据（多 0.46 秒），这里用不上。
    """
    return lexicon.load(allow_nltk=False)


# ---------- 难度画像：本地查表，0 请求 0 花费 ----------

# 这句话会被人截图拿去比，所以口径写死在 tooltip 里，而不是只写个百分比。
DIFFICULTY_HELP = (
    "「5000 词外」= 这篇有多少比例的 running word 落在最常用 5000 词（COCA 排名）之外："
    "数字越小越好读。实测真跑的 11 篇（只算正文）是 5.8%–12.3%，均值 8.5%；"
    "仓库里故意写简单的示例是 3.0%–5.1%；四六级真题的阅读正文（20 篇 7,583 词，2016–2026 每年一期，剔专名）"
    "是 2.8%–11.8%，中位数 6.2%、上四分位 7.9%、合计 6.5%——"
    "也就是说这类文章的词汇难度比真题正文略高一点，大致落在真题较难的那四分之一里。\n\n"
    "「四级词 / 六级词」是 ECDICT 的考试标签占比。词库 58,185 个词里 43,255 个（74.3%）没有考试标签，"
    "所以这两个数只能当「至少有这么多」，没标的不代表不是该考试的词。\n\n"
    "两个数不是一个东西：词频是绝对刻度（对谁都成立的难度），考试标签是解释层（对备考的人意味着什么）。\n\n"
    "分母是这篇的全部词，含 the / and 这类功能词——换个停用词表就换一个数，跨版本没法比，所以不做过滤。\n\n"
    "纯本地计算：0 请求、0 花费，不进 prompt、不影响覆盖率，也不写进落盘记录。"
    "历史页那行是按「现在」这份词库重算的，不是生成当时的快照——词库升级后旧文的数值会跟着更新，"
    "这样跨版本才可比，也不会因为当年口径不同而出现两套数。"
)


def _difficulty_line(text: str, *, with_help: bool = True) -> None:
    """正文下面那行「5000 词外 x% · 四级 y% · 六级 z%」。

    指标只用来评估，不回流生成（`04` §14.3）：这里只读正文，改不了正文。
    标签与词频索引都缺失时整行不出现，不显示「0%」这种吓人的假数。

    `with_help=False` 给历史页用：口径说明在结果页已经出现过一次，历史页再挂一个 `?`
    在 390px 上会被挤到第三行，一个人孤零零地站在左下角（实测过）。
    """
    tags = lexicon.exam_tags()
    ranks = lexicon.freq_ranks()
    if not tags and not ranks:
        return
    d = difficulty.profile(text.replace("**", ""), lex=_lexicon(), tags=tags, ranks=ranks)
    if not d.tokens:
        return
    bits: list[str] = []
    if d.freq_available:
        bits.append(f"5000词外 {d.hard_ratio:.0%}")
    if d.tags_available:
        bits.append(f"四级 {d.ratios['cet4']:.0%}")
        bits.append(f"六级 {d.ratios['cet6']:.0%}")
        if not d.freq_available and d.ratios["unknown"] >= 0.005:
            bits.append(f"词库未收录 {d.ratios['unknown']:.0%}")
    line = "难度：" + " · ".join(bits) + f"（{d.tokens}词）"
    st.caption(line, help=DIFFICULTY_HELP if with_help else None)


def _show_gloss(words: list[str]) -> None:
    """本批目标词的音标 / 词性 / 中文释义。

    纯本地查表：不让模型参与、不进 prompt、不影响覆盖率，也不花一分钱。
    词典缺失或损坏时整块不出现，而不是报错——少一块表比让人看到红字好。
    """
    lex = _lexicon()
    if not lex.available:
        return
    rows = lexicon.display_rows(words, lex)
    with st.expander(f"本批目标词 {len(rows)} 个 · 音标 / 词性 / 释义"):
        st.caption(
            f"本地词典（{lex.source}，{len(lex):,} 词）｜不调模型、不花 token ｜"
            f"{lexicon.DASH} = 词典里没有或该项缺失"
        )
        st.table(rows)


# ---------- 历史 ----------
HISTORY_LIMIT = 50

# 生词本（V0.7.48）：勾选状态与「复制成词表」的临时文本。挂在 session_state 上，
# 不落盘——勾选是这一屏的动作，关掉页面就该没了；真正记住的是事件流水。
PICK_PREFIX = "pick"
PICK_COPY = "pick_copy"
PICK_FLASH = "pick_flash"
PICK_SCOPE = "pick_scope"

# 「哪些结果算进生词本」（V0.7.49）。owner 的原话是：不认识的词不该止于「忘了」，
# 吃力、想起、甚至秒答也可以被当作「要再过一遍」的基准，这个该让用户自己选。
# 做成**四档递增单选**而不是四个复选框：越往右越宽，语义单调，
# 也排除了「勾了想起却不勾吃力」这种说不通的组合。
PICK_SCOPES = (
    ("只算忘了", "默认：跟「累计生词」同一个口径，只收最新一次标了「忘了」的词", ("unknown",)),
    ("+ 吃力", "想起来了但很费劲，也算要再过一遍", ("unknown", "hard")),
    ("+ 想起", "稍想一下就出来，但你想再巩固一轮", ("unknown", "hard", "known")),
    ("+ 秒答", "四档全算：这就是你完整的背词历史", ("unknown", "hard", "known", "easy")),
)
STUDY_LABELS = {"unknown": "忘了", "hard": "吃力", "known": "想起", "easy": "秒答"}

# 生词本在窄屏上默认把每一列堆成一整行，18 个词要滚三屏。
# 只在自己这几组容器里（class 前缀 st-key-pickgrid-）折回两列，别的页面不受影响。
_PICK_CSS = """
<style>
@media (max-width: 640px) {
  [class*="st-key-pickgrid-"] [data-testid="stHorizontalBlock"] {
    flex-direction: row !important;
    flex-wrap: wrap;
  }
  [class*="st-key-pickgrid-"] [data-testid="stHorizontalBlock"] > div {
    flex: 1 1 46% !important;
    min-width: 0 !important;
    width: auto !important;
  }
  [class*="st-key-pickgrid-"] [data-testid="stCheckbox"] p {
    font-size: 0.92rem !important;
  }
}
</style>
"""


def _pick_key(day: str, word: str) -> str:
    """一个词在某一天的勾选框 key。带上日期：同一个词换一天还能单独勾。"""
    return f"{PICK_PREFIX}-{day}-{word}"


def _picked_words(byday: dict[str, list[str]]) -> list[str]:
    """当前勾中的词，顺序跟页面上一致：日期从近到远，同一天按字母序。"""
    out: list[str] = []
    for day in sorted(byday, reverse=True):
        for word in byday[day]:
            if st.session_state.get(_pick_key(day, word)):
                out.append(word)
    return out


def _toggle_day(day: str, words: list[str]) -> None:
    """「全选这天 / 取消这天」。

    做成一键全选是因为这是个回溯动作：那天标了一堆「忘了」，事后想整批补一遍，
    一个个点十几下没人愿意。按钮字面随状态变，点之前就知道会发生什么。
    """
    keys = [_pick_key(day, word) for word in words]
    target = not all(st.session_state.get(key) for key in keys)
    for key in keys:
        st.session_state[key] = target


def _master_words(words: list[str]) -> None:
    """把勾中的词标成「已掌握」：补一条 known 事件，它们就从生词本和累计生词里消失。

    不删、不改任何历史：流水只追加（03 §6.5），标错了再背一次标「忘了」就能翻回来。
    batch_id 写 `history`——批次表里没有这一行，别处按 batch_id 过滤时自然当它不存在。
    """
    log = study.EventLog()
    for word in words:
        try:
            log.append(word, "history", result="known")
        except (OSError, ValueError):
            pass
    st.session_state[PICK_FLASH] = f"已把这 {len(words)} 个词标成掌握，它们不会再出现。"
    st.session_state[LS_DIRTY] = True


def _start_picked(words: list[str]) -> None:
    """把勾中的词原样排成下一批。不插到期词、不补新词——勾选本身就是人的决定。"""
    _study_start(words, len(words), book="history", exact=True)
    st.session_state[PICK_FLASH] = (
        f"下一批就是这 {len(words)} 个词，切到「背单词」标签就能开始。"
    )


def _review_book(
    *,
    provider: str,
    model: str,
    level: str,
    genre: str,
    min_coverage: float,
    chunk_size: int | None,
    on_hosted: bool,
    visitor: str,
    limit: int,
) -> None:
    """历史页顶部的生词本（V0.7.48）：按天翻、单选、全选当天、四种用法。

    数据全在 `data/study/events.jsonl`，不新增存储：每个词取最后一条事件，
    结果落进当前口径的按它那一天归堆（`EventLog.words_by_day`）。

    「哪些结果算进来」由四档递增单选决定（V0.7.49，见 `PICK_SCOPES`）：
    默认只算「忘了」；往右走可以连「吃力 / 想起 / 秒答」一起翻出来，
    那是「我明知道，但想再把这一批过一遍」的用法。
    """
    scope_labels = [label for label, _help, _res in PICK_SCOPES]
    # radio 的 session_state 存的是**选项字面**（"+ 吃力"），不是下标；
    # 直接 int() 会炸，然后被 except 吞成 0——踩过一次，切档看起来没反应。
    current = st.session_state.get(PICK_SCOPE)
    scope = scope_labels.index(current) if current in scope_labels else 0
    results = PICK_SCOPES[scope][2]

    byday = study.EventLog().words_by_day(results=results)
    total = sum(len(words) for words in byday.values())
    days = sorted(byday, reverse=True)
    marks = " + ".join(STUDY_LABELS[r] for r in results)

    # 标题必须是**固定**的：Streamlit 的 expander 没有 key，label 一变就等于换了个元素，
    # 展开状态会退回折叠——切一下口径（哪怕只是想多看几档）整个册子就自己合上，
    # 得重新点开。数字和口径因此放进第一行，不改标题。
    with st.expander("生词本 · 按天翻回背过的词", expanded=False):
        st.markdown(_PICK_CSS, unsafe_allow_html=True)
        st.radio(
            "哪些结果算「想再过一遍」",
            scope_labels,
            index=scope,
            horizontal=True,
            key=PICK_SCOPE,
            help="越往右越宽。默认只算「忘了」，跟「累计生词」一致；"
            "往右走会把「吃力」「想起」「秒答」也翻出来，用来成批重过一遍。",
        )
        if not total:
            st.caption(
                "这个口径下还没有词。背单词时标「忘了 / 吃力 / 想起 / 秒答」的结果会按天归到这里；"
                "把上面的单选往左调，范围会变窄。"
            )
            return
        st.caption(
            f"**{total} 个词**，跨 {len(days)} 天 · 口径「{marks}」。"
            f"按你最后一次结果落在这些档位的那一天归堆，一个词只出现一次。"
        )
        years = sorted({day[:4] for day in days}, reverse=True)
        months = sorted({day[5:7] for day in days}, reverse=True)
        c1, c2 = st.columns(2)
        year = c1.selectbox("年", years, key="pick-year")
        month = c2.selectbox("月", months, format_func=lambda m: f"{int(m)} 月", key="pick-month")
        picked_month = [day for day in days if day[:4] == year and day[5:7] == month]
        if not picked_month:
            st.caption(f"{year} 年 {int(month)} 月没有词。")

        for day in picked_month:
            words = byday[day]
            keys = [_pick_key(day, word) for word in words]
            how_many = sum(1 for key in keys if st.session_state.get(key))
            title = f"**{int(day[5:7])} 月 {int(day[8:10])} 日** · {len(words)} 个"
            if how_many:
                title += f" · 选了 {how_many} 个"
            st.markdown(title)
            st.button(
                f"取消这天的 {len(words)} 个" if how_many == len(words) else f"全选这天的 {len(words)} 个",
                key=f"day-{day}",
                use_container_width=True,
                on_click=_toggle_day,
                args=(day, words),
            )
            with st.container(key=f"pickgrid-{day}"):
                cols = st.columns(min(3, len(words)))
                for index, word in enumerate(words):
                    cols[index % len(cols)].checkbox(word, key=_pick_key(day, word))

        picked = _picked_words(byday)
        st.divider()
        if not picked:
            st.caption("勾几个词，这里会出现这些用法：排成下一批、标成掌握、拿去生成、复制或下载带走。")
            return
        shown = "、".join(picked[:6])
        if len(picked) > 6:
            shown += f" 等 {len(picked)} 个"
        st.caption(f"已选 {len(picked)} 个：{shown}")
        if scope != 0:
            st.caption(
                "这个口径是「背过的全部」，所以「标记为已掌握」暂时不可用——"
                "想整理生词，把上面的单选调回「只算忘了」。"
            )
        d1, d2 = st.columns(2)
        d1.button(
            f"用这 {len(picked)} 个词排成下一批",
            use_container_width=True,
            on_click=_start_picked,
            args=(picked,),
            help="原样排成一批，不加新词、不换词；切到「背单词」标签开始。",
        )
        d2.button(
            "标记为已掌握",
            use_container_width=True,
            on_click=_master_words,
            args=(picked,),
            # 宽口径下列表本来就是「背过的全部」，标成掌握也不会让它消失，
            # 按下去只会让人以为没生效——所以干脆禁用，并在下面说明该往哪调。
            disabled=scope != 0,
            help="补一条「想起来了」：不再出现在生词本和累计生词里。历史不会被删。"
            if scope == 0
            else "只在「只算忘了」下有效：宽口径本来就把背过的词全列出来，标了也不会消失。",
        )
        d3, d4 = st.columns(2)
        go = d3.button(
            f"用这 {len(picked)} 个词生成文章",
            use_container_width=True,
            disabled=len(picked) < 3,
            help="低于 3 个词撑不起覆盖率，所以先禁用。会花一次模型额度。",
        )
        copied = d4.button("复制成词表", use_container_width=True)

        if copied:
            st.session_state[PICK_COPY] = ", ".join(picked)
        text = st.session_state.get(PICK_COPY)
        if text and text != ", ".join(picked):
            # 选择变了，旧的复制内容就该退场，免得复制到一批对不上的词
            st.session_state.pop(PICK_COPY, None)
            text = None
        if text:
            st.code(text, language=None)

        # 光「复制走」在手机上不好用——选区一拖就跑，粘到别处还常带格式。
        # 直接给文件；控件本体在 src/export_ui.py。
        export_ui.words_downloads(picked, _lexicon(), key_prefix="vw-")

        if go:
            with st.spinner(f"正在用 {len(picked)} 个词生成文章…"):
                out = _study_generate(
                    picked,
                    provider=provider,
                    model=model,
                    level=level,
                    genre=genre,
                    min_coverage=min_coverage,
                    chunk_size=chunk_size,
                    on_hosted=on_hosted,
                    visitor=visitor,
                    limit=limit,
                )
            if out is not None:
                st.session_state[PICK_FLASH] = (
                    f"生成好了：{Path(out[1]).name}，就在下面的文章列表里。"
                )
                st.rerun()


def _history_tab(
    *,
    provider: str = "",
    model: str = "",
    level: str = "",
    genre: str = "",
    min_coverage: float = 0.0,
    chunk_size: int | None = None,
    on_hosted: bool = False,
    visitor: str = "",
    limit: int = 0,
) -> None:
    if ON_HOSTED:
        # 托管站点上所有访客共用一个容器，磁盘里混着别人贴的词表；
        # 而且容器一重启就清空，这份「历史」既不可靠也不该给外人看。
        st.info(
            "在线版不保留历史：这里每次重启都会清空，也避免别人看到你贴的词表。\n\n"
            # 这句话以前指着「下载这篇（Markdown）」，V0.7.57 之后那个按钮已经拆成
            # 「下载 .txt（手机直接看）」与「下载 .md（带排版）」一对，旧名字留着就是坑：
            # 手机上找不到按钮，会以为是离线版少做了什么。
            "生成完在结果页下方点「下载 .txt」存到本地（想留排版就点旁边的「下载 .md」）；"
            "想要完整历史，clone 下来在本机跑。"
        )
        return
    flash = st.session_state.pop(PICK_FLASH, None)
    if flash:
        st.success(flash)

    # 生词本先画：它跟「有没有生成过文章」无关，新装的库也该能看
    _review_book(
        provider=provider,
        model=model,
        level=level,
        genre=genre,
        min_coverage=min_coverage,
        chunk_size=chunk_size,
        on_hosted=on_hosted,
        visitor=visitor,
        limit=limit,
    )
    st.divider()

    folder = paths.RECORDS_DIR
    metas = records.scan(folder)
    if not metas:
        st.info(f"还没有生成记录。生成过的文章会落在 `{folder}`。")
        return

    # 「凭一个词找回上周那篇」：搜词表优先，词表里没有再看正文
    query = st.text_input(
        "找一个词",
        placeholder="比如 feasible；词表里没有的，也会在正文里找",
        help="不用打全，前几个字母就够。命中词表的排在前面，只在正文里出现的排在后面。",
    )
    hits = records.search(metas, query)
    if query.strip():
        st.caption(f"一共 {len(metas)} 篇，找到 {len(hits)} 篇含「{query.strip()}」。")
    if not hits:
        st.info(f"没有哪篇用过「{query.strip()}」。换个更短的片段试试，比如只打前四个字母。")
        return
    if len(hits) > HISTORY_LIMIT:
        st.caption(f"只列最近 {HISTORY_LIMIT} 篇（命中 {len(hits)} 篇）。")
        hits = hits[:HISTORY_LIMIT]

    for day, rows in records.group_by_date(hits):
        st.markdown(f"#### {day} · {len(rows)} 篇")
        for meta in rows:
            label = (
                f"{meta.time[:2]}:{meta.time[2:4]} · {len(meta.words)} 词 · "
                f"覆盖 {meta.coverage:.0%}"
            )
            if meta.missed:
                label += f" · 缺 {len(meta.missed)}"
            with st.expander(label):
                plain = records.body(meta.text)
                st.markdown(plain)
                # 历史页也报难度：不读落盘字段而是就地重算，
                # 这样 117 篇旧记录不用回填，口径也永久只有一套（见 DIFFICULTY_HELP 末段）。
                # 用的是 records.article（只要 `## 正文` 那段），因为 body 里还带着「词表：…」，
                # 那批目标词正是分子，混进分母会让这里比结果页高出一截。
                _difficulty_line(records.article(meta.text), with_help=False)
                # 同一套按钮，key 按篇区分：一屏里可能同时展开好几篇。
                export_ui.article_downloads(
                    meta.text, meta.stem, key_prefix=f"h-{meta.stem}-"
                )


# ---------- 背单词（V0.7.40 第二步） ----------

STUDY_BATCH = "study_batch"
STUDY_BOOK = "study_book"
STUDY_SIZE = "study_size"
STUDY_REVEAL = "study_reveal"
STUDY_AUTO = "study_auto"
STUDY_AUTO_N = "study_auto_n"
# 「我刚点了再来一批」的标记（V0.7.42）：不设它的话，重置后渲染时会立刻把上一批接回来，
# 用户点「再来一批」等于没点。
STUDY_SKIP_RESTORE = "study_skip_restore"
# 被「再来一批」点名丢掉的那一批 id（V0.7.47）。比上面那个标记更强：上面那个只活一次重跑，
# 而浏览器备份组件自己会再触发一次重跑，第二次就把它接回来了（见 `_study_drop_dismissed`）。
STUDY_DISMISSED = "study_dismissed"
# 「也带上以前文章里用过的生词」（V0.7.47）。默认不勾：已经写进文章的词，不该再被算进
# 下一次的「累计生词」里——那会让池子只增不减，越背越像在还债。
STUDY_CARRY_USED = "study_carry_used"

# 浏览器备份（V0.7.43）：进度镜像到用户自己的 localStorage，容器被重建也能救回来。
# 服务端文件按 6 小时续，备份放宽到 24 小时——「第二天回来还在」正是要它的理由，
# 但也不能让人一周后打开还停在老半批上。
LS_KEY = "vocab-reader.state"
BROWSER_TTL_HOURS = 24
LS_READ_KEY = "ls_read_state"
LS_DIRTY = "ls_dirty"
STUDY_SIZE_RANGE = (6, 30)
STUDY_SIZE_DEFAULT = 12
STUDY_AUTO_RANGE = (8, 30)
STUDY_AUTO_DEFAULT = 17

# 四档评分（V0.7.46）：`(事件里的值, 按钮字, 一句话说明, 悬停解释)`。
# 顺序从差到好，和最左边「忘了」→ 最右边「秒答」的直觉一致。
# `known` 仍是主按钮（type="primary"）：一次就记住的词占多数，默认手该落在中间偏右。
STUDY_RATINGS = (
    ("unknown", "忘了", "完全想不起来", "完全想不起来，或者想成了别的词"),
    ("hard", "吃力", "想起来了但很费劲", "想起来了，但卡了好一会儿、很勉强"),
    ("known", "想起", "稍想一下就出来", "稍想一下就想起来了"),
    ("easy", "秒答", "不用想、一眼认出", "不用想，看到就知道，几乎没停顿"),
)


def _study_books() -> dict[str, study.Wordbook]:
    """能选的词书。词书文件缺失就少一项，不报错——clone 下来没跑构建也能用「我贴的词」。"""
    out: dict[str, study.Wordbook] = {}
    for key in ("cet4", "cet6"):
        book = study.load_wordbook(key)
        if book is not None:
            out[f"{book.label}（{book.count:,} 词）"] = book
    return out


def _study_start(pool: list[str], n: int, book: str = "", exact: bool = False) -> None:
    """开一批：先插今天到期的复习词，剩下的名额给新词。

    为什么到期词要占名额（V0.7.46）：不清掉到期的词，它们会一直排在队尾，
    越堆越多，最后整批都是「该复习的」——那就不是背单词，是在还债。
    为什么只占一半：占满的话某个词背得越多越见不到新词，学习曲线会停在那里。
    只占一半，剩下的一半永远留给没见过的词，这才是「学和复习同时在动」。

    `exact=True` 有两个调用方：①「历史 → 生词本 → 排成下一批」（V0.7.48）——那批词是人
    一个个勾出来的；②开始页的「只复习今天到期的 N 个词」（V0.7.56）——到期清单本身就是
    这一批要背的全部。**两处都不能**再插到期词或补新词：一个会违背人的勾选，一个会把
    「只复习」变成「复习一半、学一半」。

    批次本身要落盘（V0.7.42）：事件流水只有「标了什么」，不足以在刷新后接上
    「这一批本来是哪几个词、下一个是谁」。写失败不该让背词开始不了，所以吞掉异常。
    """
    log = study.EventLog()
    if exact:
        words = list(dict.fromkeys(w for w in pool if w))
        due_picked: list[str] = []
        if not words:
            return
    else:
        pool_set = set(pool)
        due_now = [word for word, _when in schedule.due_words(log.read_all()) if word in pool_set]
        cap = min(len(due_now), max(1, n // 2))  # 「到期最多占一半」，一个名额时也给一个
        due_picked = due_now[:cap]
        due_set = set(due_picked)
        words = due_picked + study.pick_batch(
            [w for w in pool if w not in due_set],
            n - len(due_picked),
            summary=log.summarize(),
        )
    batch_id = study.new_batch_id()
    started_at = datetime.now().astimezone().isoformat(timespec="seconds")
    st.session_state[STUDY_BATCH] = {
        "id": batch_id,
        "words": words,
        "index": 0,
        "started_at": started_at,
        "book": book,
        "due": due_picked,
    }
    st.session_state[STUDY_REVEAL] = False
    st.session_state.pop(STUDY_SKIP_RESTORE, None)
    st.session_state.pop(STUDY_DISMISSED, None)  # 开了新批次，之前「不要的那批」就不再拦着
    st.session_state.pop(STUDY_CARRY_USED, None)  # 新一批重新从「不带用过的」开始
    st.session_state.pop("regen_arm", None)  # 新一批要重新确认「会再花一次钱」
    try:
        study.BatchLog().start(batch_id, words, book=book, ts=started_at)
    except (OSError, ValueError):
        pass
    st.session_state[LS_DIRTY] = True  # 交给渲染时的统一写入，回调里不渲染组件


def _study_restore(ttl_hours: float = study.BATCH_TTL_HOURS) -> dict | None:
    """把上一次没背完的那批接回来（默认 6 小时内有效）。

    「第几个」是派生的，不另存：按词序走，遇到第一个没有事件的词就是当前这张卡。
    恢复的批次标记 `restored`，不触发自动生成——刷新一下就被扣一次钱，比进度丢更难受。
    """
    row = study.BatchLog().latest(ttl_hours=ttl_hours)
    if not row:
        return None
    words = [w for w in row.get("words") or [] if w]
    if not words:
        return None
    done = set(study.EventLog().batch_words(str(row["batch_id"])))
    index = 0
    while index < len(words) and words[index] in done:
        index += 1
    record_name = str(row.get("record") or "")
    return {
        "id": str(row["batch_id"]),
        "words": words,
        "index": index,
        "restored": True,
        "started_at": row.get("started_at", ""),
        # V0.7.44：这一批生成过哪一篇也从批次行里读回来。恢复出来的批次如果不知道
        # 自己生成过，结束页的按钮还能再点一次 = 悄悄再花一次钱。
        "generated": bool(record_name),
        "record_name": record_name,
        "record_words": [w for w in row.get("record_words") or [] if w],
    }


def _ls_read() -> dict | None:
    """读浏览器备份。组件首次渲染拿不到值（要等一轮 rerun），所以只缓存「拿到了」的结果。

    表达式写成 `getItem(...) || ''`：空串代表「确定没有备份」，None 代表「还没回」。
    两者混在一起会导致每轮都去问一次浏览器。
    """
    if LS_READ_KEY in st.session_state:
        return st.session_state[LS_READ_KEY]
    try:
        from streamlit_js_eval import streamlit_js_eval

        raw = streamlit_js_eval(
            js_expressions=f"localStorage.getItem('{LS_KEY}') || ''",
            key="vr-ls-read",
        )
    except Exception:  # 没装组件、前端报错、隐私模式禁了存储
        raw = ""
    if raw is None:
        return None
    state = browser_store.loads(raw) if isinstance(raw, str) and raw else None
    st.session_state[LS_READ_KEY] = state
    return state


def _ls_write(batch: dict | None, index: int) -> None:
    """把「全量事件 + 当前批次」镜像到浏览器。写完记一份指纹，内容没变就不再写。"""
    try:
        rows = study.EventLog().read_all()
        payload = browser_store.dumps(batch=batch, index=index, events=rows)
    except Exception:
        return
    if st.session_state.get("ls_written") == payload:
        return
    try:
        from streamlit_js_eval import streamlit_js_eval

        # 返回常量 1：值不变就不会触发额外 rerun，写操作不该让页面再跑一遍。
        streamlit_js_eval(
            js_expressions=f"localStorage.setItem('{LS_KEY}', {json.dumps(payload)}), 1",
            key="vr-ls-write",
        )
    except Exception:
        return
    st.session_state["ls_written"] = payload


def _age_hours(stamp: str) -> float | None:
    """一个 ISO 时间戳距今多少小时；解析不了返回 None（当作很老）。"""
    try:
        started = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    if started.tzinfo is None:
        started = started.astimezone()
    return (datetime.now().astimezone() - started).total_seconds() / 3600


def _study_recover() -> dict | None:
    """先看服务端；服务端被清空（容器重建）就用浏览器备份救一次，并回灌到文件里。

    回灌的意义：救回来之后，后面所有逻辑（累计生词、下一批优先出难词）都能照旧读文件，
    不必到处加「浏览器里还有一份」的分支。
    """
    batch = _study_drop_dismissed(_study_restore())
    if batch:
        return batch

    state = _ls_read()
    if not state:
        return None
    row = browser_store.batch_row(state)
    if not row:
        return None
    age = _age_hours(row.get("started_at", ""))
    if age is None or age > BROWSER_TTL_HOURS:
        return None

    try:
        log = study.EventLog()
        have = {r.get("batch_id") for r in log.read_all()}
        if row["batch_id"] not in have:
            for event in browser_store.event_rows(state):
                log.append(
                    event["word_id"],
                    row["batch_id"],
                    result=event["result"],
                    ts=event["event_ts"] or None,
                )
        batch_log = study.BatchLog()
        batch_log.start(
            row["batch_id"], row["words"], book=row.get("book", ""), ts=row.get("started_at") or None
        )
        if row.get("record"):
            # 回灌时把「这一批生成过哪一篇」也补上，否则救回来之后又变成「没生成过」
            batch_log.attach(
                row["batch_id"], record=row["record"], record_words=row.get("record_words") or []
            )
    except (OSError, ValueError):
        return None
    return _study_drop_dismissed(_study_restore(ttl_hours=BROWSER_TTL_HOURS))


def _study_drop_dismissed(batch: dict | None) -> dict | None:
    """「再来一批」点名不要的那一批，就算服务端 / 浏览器里还躺着，也别接回来。

    V0.7.47 修的：原来只靠一个一次性的 `STUDY_SKIP_RESTORE` 标记，第一次重跑把它弹掉，
    接着浏览器备份组件又触发一次重跑——这一跑标记已经没了，`_study_restore` 把刚丢掉的批次
    原样接回来，用户看到的就是「点了『再来一批』没反应，得点第二次」。
    改成记住那一批的 id：不管中间重跑几次，只要还是同一批就不恢复；开了新批次才清掉。
    """
    if not batch:
        return None
    if str(batch.get("id")) == str(st.session_state.get(STUDY_DISMISSED) or ""):
        return None
    return batch


def _study_reset() -> None:
    """「再来一批」：清掉当前批次，并且记下「这一批我不要了」。"""
    batch = st.session_state.get(STUDY_BATCH) or {}
    if batch.get("id"):
        st.session_state[STUDY_DISMISSED] = batch["id"]
    st.session_state.pop(STUDY_BATCH, None)
    st.session_state[STUDY_REVEAL] = False
    st.session_state[STUDY_SKIP_RESTORE] = True
    st.session_state[LS_DIRTY] = True  # 备份里也把当前批次置空，否则重开又接回来
    st.session_state.pop("regen_arm", None)
    st.session_state.pop(STUDY_CARRY_USED, None)


def _study_reveal() -> None:
    st.session_state[STUDY_REVEAL] = True


def _study_recorded(batch: dict, index: int) -> str | None:
    """这一格上的词在本批次里记过什么档位；没记过返回 `None`。

    用来判断「现在是不是在回看一张已经评过的卡」（V0.7.52）。只查本批次、
    只取最后一条——同一批里一个词只会出现一次（`pick_batch` 已去重）。
    """
    if not batch or not batch.get("id") or index >= len(batch["words"]):
        return None
    word = study.normalize_token(batch["words"][index])
    hit = None
    for row in study.EventLog().read_all():
        if row.get("batch_id") == batch["id"] and row.get("word_id") == word:
            hit = row.get("result")
    return hit


def _study_back() -> None:
    """回上一张：只退一格，退到的那张必定是刚评过的（V0.7.52）。

    不退两格不是偷懒：能退两格就会引出「连退三格再把中间两个都改掉」，
    那已经是在编辑历史了，事件流水的语义会跟着变。点错了几乎总是最后一个。
    """
    batch = st.session_state.get(STUDY_BATCH)
    if not batch or batch["index"] <= 0:
        return
    batch["index"] -= 1
    st.session_state[STUDY_REVEAL] = False
    st.session_state[LS_DIRTY] = True


def _study_forward() -> None:
    """「不改了，回去」：光看不动，前进一格、不碰流水。"""
    batch = st.session_state.get(STUDY_BATCH)
    if not batch or batch["index"] >= len(batch["words"]):
        return
    batch["index"] += 1
    st.session_state[STUDY_REVEAL] = False
    st.session_state[LS_DIRTY] = True


def _study_mark(result: str) -> None:
    """记一次评分（四档，V0.7.46），翻到下一张。回调先于重跑执行，所以翻转是即时的。

    如果这一格已经记过（用户点了「上一词」回来重记），就是**改写**那一条而不是
    再追加一条（V0.7.52）——追加会被 FSRS 当成同一次复习里的第二次评分，
    间隔被错误拉长，批次统计也会多算一个。
    """
    batch = st.session_state.get(STUDY_BATCH)
    if not batch or batch["index"] >= len(batch["words"]):
        return
    word = batch["words"][batch["index"]]
    log = study.EventLog()
    if log.revise(word, batch["id"], result=result) is None:
        log.append(word, batch["id"], result=result)
    batch["index"] += 1
    st.session_state[STUDY_REVEAL] = False
    st.session_state[LS_DIRTY] = True  # 交回渲染时统一写浏览器；回调里不渲染组件


def _record_when(name: str) -> str:
    """批次行里存的是记录文件名；能读出来就报「什么时候生成的」，读不到就空着。

    不编造：容器重建后文件可能已经不在了，这时候只说「已经生成过」，不假装还能打开。
    """
    if not name:
        return ""
    try:
        meta = records.parse(paths.RECORDS_DIR / name)
    except OSError:
        return ""
    return meta.when() if meta else ""


def _study_used_words() -> list[str]:
    """已经写进过文章的单词（去重、按首次出现的顺序）。

    只认 `record` 有值的批次行——那行确实生成过文章；`record_words` 是当时带进去的词。
    这一条是为了「累计生词」不再只增不减（V0.7.47）：用过的不删，只是默认不参与。
    """
    seen: dict[str, None] = {}
    try:
        rows = study.BatchLog().read_all()
    except (OSError, ValueError):
        rows = []
    for row in rows:
        if not row.get("record"):
            continue
        for word in row.get("record_words") or []:
            seen.setdefault(str(word), None)
    return list(seen)


def _study_counts(counts: dict[str, int]) -> str:
    """把四档计数写成一句人话；0 个的档位不出现，免得一行里全是零。"""
    labels = {result: label for result, label, _a, _b in STUDY_RATINGS}
    parts = [f"{counts[result]} 个{labels[result]}" for result, *_ in STUDY_RATINGS if counts.get(result)]
    return "、".join(parts) if parts else "0 个"


def _study_today() -> tuple[int, dict[str, int]]:
    """今天背了几个、四档各几个。纯本地读流水，0 请求。"""
    today = datetime.now().astimezone().date().isoformat()
    rows = [r for r in study.EventLog().read_all() if str(r.get("event_ts", ""))[:10] == today]
    counts = {result: 0 for result in study.RESULTS}
    for row in rows:
        counts[row["result"]] = counts.get(row["result"], 0) + 1
    return len(rows), counts


def _week_bars(days: list[progress.Day]) -> str:
    """最近 7 天的一排竖条，纯 HTML：没有新依赖，手机上也能按比例看。

    空白天画一根 6px 的浅灰短柱而不是省略——**时间轴要连续**，跳过空白天会把
    「断了三天」压成相邻两根柱子，看着像天天都在背。
    """
    names = "一二三四五六日"
    peak = max((d.marks for d in days), default=0) or 1
    cells = []
    for item in days:
        height = 6 + round(46 * item.marks / peak) if item.marks else 6
        color = "#4C78A8" if item.marks else "#DBE0E6"
        last = item.day == days[-1].day
        tail = "font-weight:600;color:#26292e" if last else "color:#8a8f98"
        cells.append(
            "<div style='flex:1;display:flex;flex-direction:column;"
            "justify-content:flex-end;align-items:center;gap:3px'>"
            f"<div style='font-size:.7rem;{tail}'>{item.marks or '&nbsp;'}</div>"
            f"<div style='width:100%;max-width:26px;height:{height}px;background:{color};"
            "border-radius:3px'></div>"
            f"<div style='font-size:.7rem;{tail}'>周{names[item.day.weekday()]}</div>"
            "</div>"
        )
    return (
        "<div style='display:flex;align-items:flex-end;gap:4px;height:96px;"
        "margin:.35rem 0 .1rem'>" + "".join(cells) + "</div>"
    )


def _study_progress(
    *,
    on_hosted: bool,
    due_tomorrow: int = 0,
    pool_size: int = 0,
) -> None:
    """学习进度回看（V0.7.61）：连续几天、本周几个词、忘了多少、最近 7 天的形状。

    **不新增存储**：全部从事件流水现算（`src/progress.py`），和「只复习今天到期的词」
    同一个思路——流水里已经有词、档位、时间，再存一份每日汇总只会多一个会和流水
    对不上的真相来源。

    托管版第一句必须说清这些数是**所有人合起来的**：共用容器、没有账号体系，
    不写清楚的话「连续 3 天」会被当成自己的纪录。
    """
    rows = study.EventLog().read_all()
    snap = progress.collect(rows)
    if not snap.total_marks:
        st.caption(
            "背几个词之后，这里会告诉你：连续背了几天、本周几个词、忘了多少、"
            "最近 7 天长什么样。数字全从已有的记录现算，不另存。"
        )
        return

    who = "这台站点的记录（所有人合起来）" if on_hosted else "你的学习记录"
    head = f"📈 {who}：连续 {progress.streak_text(snap)} · 本周 {snap.week_words} 个词"
    with st.expander(head, expanded=False):
        if on_hosted:
            st.caption(
                "线上是共用容器、没有账号体系：下面这些数字来自**所有人的流水**，不是你自己那份。"
                "要一份只属于你的记录，在本地跑这份代码。"
            )
        # 三个数字用一排 HTML，不用 st.metric：`st.columns(3)` 在手机 390 宽下会
        # 一列一列往下堆，三个大数字铺满三屏，柱子要滑半天才看得到。
        cards = (
            ("连续", f"{snap.streak} 天" if snap.streak else "—",
             f"今天已背 {snap.today_words} 个" if snap.today_marks else "今天还没背",
             "#2f8f4e" if snap.today_marks else "#8a8f98"),
            ("本周", f"{snap.week_words} 个词", f"{snap.week_marks} 次标记", "#8a8f98"),
            ("本周忘了", f"{snap.week_forget_rate:.0%}",
             f"{snap.week_forgotten}/{snap.week_marks} 次", "#8a8f98"),
        )
        st.markdown(
            "<div style='display:flex;gap:8px;margin:.35rem 0 .1rem'>"
            + "".join(
                "<div style='flex:1;min-width:0'>"
                f"<div style='font-size:.72rem;color:#8a8f98'>{name}</div>"
                f"<div style='font-size:1.45rem;font-weight:600;line-height:1.35'>{value}</div>"
                f"<div style='font-size:.7rem;color:{tone}'>{note}</div>"
                "</div>"
                for name, value, note, tone in cards
            )
            + "</div>",
            unsafe_allow_html=True,
        )
        st.markdown(_week_bars(snap.recent(7)), unsafe_allow_html=True)
        st.caption("最近 7 天，柱子上的数字是当天标了几次（同一个词标两次算两次）。")
        tail = [
            f"累计 {snap.total_words} 个词 / {snap.total_marks} 次标记",
            f"有记录的 {snap.active_days} 天",
            f"总体忘了率 {snap.total_forget_rate:.0%}"
            if snap.total_marks
            else "",
        ]
        if pool_size:
            tail.insert(
                0,
                f"明天到期 {due_tomorrow} 个（当前词池 {pool_size} 个词）"
                if due_tomorrow
                else "明天没有到期的词",
            )
        st.caption(" · ".join(item for item in tail if item))


def _study_card(word: str, *, hist: dict | None = None, on_hosted: bool = False) -> None:
    """一张卡：正面只有词和音标，释义点「看释义」才出来。

    音标不藏——它是读音，藏着也没法回想；释义藏着是为了先让人自己回忆一遍。

    **四档而不是两档**（V0.7.46）：FSRS 要区分「想不起来」和「想起来但很吃力」，
    否则同一个词永远只能拿两个极端，间隔会被拉长到它还记不住的那天。
    代价是每次要多判断一次，所以每档都给一句人话，并且常显在按钮下面——
    手机上没有 hover，只写 `help` 等于没写。
    """
    row = lexicon.display_rows([word], _lexicon())[0]
    st.markdown(_STUDY_CSS, unsafe_allow_html=True)
    with st.container(border=True):
        st.markdown(
            f"<div style='font-size:2.6rem;font-weight:600;line-height:1.25;"
            f"letter-spacing:.01em'>{html.escape(word)}</div>",
            unsafe_allow_html=True,
        )
        st.caption(f"{row['音标']} ｜ {row['词性']}")
        if hist and hist.get("count"):
            days = schedule.days_since(hist["last"])
            seen = "今天刚见过" if days == 0 else f"上次 {days} 天前"
            st.caption(f"第 {hist['count'] + 1} 次见面 · {seen}")
        if st.session_state.get(STUDY_REVEAL):
            st.markdown(f"**{row['中文释义']}**")
        else:
            st.caption("先在心里想一下它的意思，想不起来就点下面的「看释义」。")

    with st.container(key="study-rate"):
        cols = st.columns(4, gap="small")
        for col, (result, label, _desc, _help) in zip(cols, STUDY_RATINGS):
            col.button(
                label,
                type="primary" if result == "known" else "secondary",
                use_container_width=True,
                help=_help,
                on_click=_study_mark,
                args=(result,),
            )
    st.caption(
        "**忘了** 完全想不起来 ｜ **吃力** 想起来了但很费劲 ｜ "
        "**想起** 稍想一下就出来 ｜ **秒答** 不用想、一眼认出"
    )
    # 口径说在按钮正下方（V0.7.52）：新用户会以为只有「忘了」才算生词，
    # 而实际上是可调的——只是调节点在「历史」页顶部，托管版没有历史页。
    # 所以线上只陈述事实（别指路到一个不存在的地方），本地才给出路径。
    st.caption(
        "默认把标「忘了」的词算作这一批的生词，生成文章就用它。"
        + (
            "线上版没有历史页，这条口径暂时改不了。"
            if on_hosted
            else "想把「吃力」也算进来，去「历史」页顶部的生词本切口径。"
        )
    )
    st.button(
        "看释义",
        use_container_width=True,
        on_click=_study_reveal,
        disabled=bool(st.session_state.get(STUDY_REVEAL)),
    )


def _study_generate(
    words: list[str],
    *,
    provider: str,
    model: str,
    level: str,
    genre: str,
    min_coverage: float,
    chunk_size: int | None,
    on_hosted: bool,
    visitor: str,
    limit: int,
):
    """背完之后生成。与「生成」页走同一个 `_generate`，额度、日志、错误处理都一样。"""
    if not words:
        st.info("没有可用的词。")
        return None
    if on_hosted:
        quota = hosted.consume(visitor, limit)
        if not quota.allowed:
            _log("DENY", who=visitor[:6], used=quota.used, limit=limit, where="study")
            st.error(
                f"今天这 {limit} 篇用完了——公共站点用的是项目侧那把 key，所以只能限额。"
                "明天再来，或者 clone 下来填自己的 key 跑。"
            )
            return None
    try:
        return _generate(
            "\n".join(words),
            level=level,
            genre=genre,
            think=False,
            provider=provider,
            model=model,
            min_coverage=min_coverage,
            chunk_size=chunk_size,
        )
    except cli.CliError as exc:
        _log("FAIL", who=visitor[:6], kind="CliError", detail=str(exc)[:120], where="study")
        st.error(f"出错了：{exc}")
    except Exception as exc:  # 网络、配置之外的意外
        _log("FAIL", who=visitor[:6], kind=type(exc).__name__, detail=str(exc)[:120], where="study")
        st.error(f"意外的错误：{exc}")
    return None


def _study_tab(
    *,
    provider: str,
    model: str,
    shown_model: str,
    on_hosted: bool,
    visitor: str,
    limit: int,
    level: str,
    genre: str,
    min_coverage: float,
    chunk_size: int | None,
) -> None:
    books = _study_books()
    pasted = st.session_state.get("words", "") or ""
    try:
        pasted_words = importer.parse_pasted(pasted)[0] if pasted.strip() else []
    except Exception:  # 粘贴框里有奇怪内容也不该让背词页打不开
        pasted_words = []

    log = study.EventLog()
    batch = st.session_state.get(STUDY_BATCH)
    if not batch and not st.session_state.pop(STUDY_SKIP_RESTORE, False):
        # 刷新 / 重开浏览器：先看服务端那 6 小时，再退到浏览器备份的 24 小时（V0.7.43）
        batch = _study_recover()
        if batch:
            st.session_state[STUDY_BATCH] = batch
            st.session_state[STUDY_REVEAL] = False

    # —— 还没开始：选词源、定数量、看价格 ——
    if not batch:
        st.markdown("#### 先背一批，再用这批词生成文章")
        st.caption(
            "词从词书里取，不用自己粘贴。标「忘了」的词不会丢——它会一直留在待学里，"
            "下一批优先再出现，直到你想起来为止。想起来了都算过，只是「吃力」的词会更快再来找你。"
            "这些词还会跨批次攒着，所以背两轮、三轮之后可以把攒下的生词一次生成一篇文章。"
        )
        labels = list(books) + [f"我从「生成」页贴的词（当前 {len(pasted_words)} 个）"]
        pick = st.radio("从哪取词", labels, horizontal=True, key=STUDY_BOOK)
        pool = books[pick].words if pick in books else pasted_words
        if pick in books:
            book = books[pick]
            # 宣传每次都要带的从句，界面也得有：不然读者一问「这是官方大纲吗」，页面答不上来。
            st.caption(
                f"{book.label} {book.count:,} 词，取自 **ECDICT 的考试标签，不是官方大纲**："
                "词库 58,185 个词里有 74.3% 压根没有考试标签，所以这份清单只保证「标到的都在」，"
                "不保证「没标到的不是」。"
            )
        if not pool:
            st.info(
                "这条词源现在是空的：去「生成」页把正在背的词贴进去（或传张截图），再回来这里。"
            )
        n = st.slider(
            "这一批背几个",
            *STUDY_SIZE_RANGE,
            value=STUDY_SIZE_DEFAULT,
            step=1,
            key=STUDY_SIZE,
            help="池子里还有待学的词时按这个数量取；不够就把剩下的全给你。",
        )
        used, counts = _study_today()
        if used:
            st.caption(f"今天已经背了 {used} 个：{_study_counts(counts)}。")
        # 今天该复习的（FSRS 算的，V0.7.46）。报数，并给两种开法（V0.7.56）：
        # ①默认插队——到期词占下一批的前半段，最多一半名额，另一半留给新词；
        # ②只复习——到期词原样成批，一个都不落，也不掺新词。
        # 为什么要第二种：「最多占一半」是日常背着舒服的折中，但还债的人会越欠越多——
        # 每天到期数一旦大于名额数，就永远清不完。给一个「今天该还的全拿来还」的口子，
        # 是把这个决定交回用户，而不是替他定一个追不上的比例。
        due_today = [w for w, _when in schedule.due_words(log.read_all()) if w in set(pool)]
        if due_today:
            st.caption(
                f"今天有 {len(due_today)} 个词到期该复习了。两种开法：「开始这一批」会把它们插到"
                f"下一批的前半段、最多占 {max(1, n // 2)} 个名额，剩下留给没见过的词；"
                "想把今天该还的一次清掉，用下面这个。"
            )
            st.button(
                f"只复习今天到期的 {len(due_today)} 个词",
                use_container_width=True,
                on_click=_study_start,
                args=(due_today, len(due_today), pick if pick in books else "pasted", True),
            )
            st.caption(
                "复习批不掺新词、也不占新词名额；按你上次定的间隔排，背到一半刷新或关掉，"
                "下次回来还停在那一张。"
            )
        stuck = log.pending()
        if stuck:
            st.caption(
                f"手上还有 {len(stuck)} 个词没掌握（最新一次标了「忘了」，想起来过就算过）。"
                "背到它们时会优先再出现。"
            )

        st.button(
            "开始这一批" if pool else "先有词才能开始",
            type="primary",
            use_container_width=True,
            disabled=not pool,
            on_click=_study_start,
            args=(pool, n, pick if pick in books else "pasted"),
        )

        # 进度回看在主按钮之后：它是回顾性信息，不该把「开始背」挤下去。
        # 明天到期只数当前词池里的——和上面「今天有 N 个到期」同一个口径，
        # 否则切到六级词集也会报四级的账。
        st.divider()
        tomorrow = datetime.now().astimezone().date() + timedelta(days=1)
        pool_set = set(pool)
        _study_progress(
            on_hosted=on_hosted,
            due_tomorrow=sum(
                1
                for word, when in schedule.due_words(log.read_all(), today=tomorrow)
                if when.date() == tomorrow and word in pool_set
            ),
            pool_size=len(pool),
        )

    # —— 一批进行中 ——
    else:
        words: list[str] = batch["words"]
        index: int = batch["index"]
        if index < len(words):
            st.progress(index / len(words), text=f"第 {index + 1} / {len(words)} 个")
            # 这一格记过档位 = 用户点了「上一词」回来重记（V0.7.52）
            recorded = _study_recorded(batch, index)
            _study_card(
                words[index],
                hist=None if recorded else schedule.history(log.read_all()).get(words[index]),
                on_hosted=on_hosted,
            )
            if recorded:
                st.caption(
                    f"这一张刚才记的是「{STUDY_LABELS.get(recorded, recorded)}」。"
                    "直接在上面重选一档就改掉它，或者不改、回到刚才那张。"
                )
                st.button(
                    "不改了，回到刚才那一张",
                    use_container_width=True,
                    on_click=_study_forward,
                )
            elif index > 0:
                st.button(
                    "← 上一词（刚才点错了）",
                    use_container_width=True,
                    on_click=_study_back,
                )
            if batch.get("restored"):
                st.caption(
                    "接着上次那一批：刷新、关掉再回来都回到这一张（备份在你浏览器里，24 小时内有效）。"
                    "换台设备接不上；清理浏览器数据会丢。"
                )
            else:
                st.caption(
                    "这一批记在你浏览器里：刷新、关掉再打开都能接着上一张，24 小时内有效。"
                )
        else:
            rows = [r for r in log.read_all() if r.get("batch_id") == batch["id"]]
            unknown_words = [r["word_id"] for r in rows if r["result"] == "unknown"]
            counts = {result: 0 for result in study.RESULTS}
            for row in rows:
                counts[row["result"]] = counts.get(row["result"], 0) + 1
            st.success(f"这批 {len(words)} 个背完了：{_study_counts(counts)}。")
            if unknown_words:
                st.caption("这几个下一批还会再出现：" + "、".join(f"`{w}`" for w in unknown_words))

            # 「忘了」是累计的（V0.7.41）：生词跨批次攒着，攒到够一篇文章再生成。
            # 按词去重——第二轮又背到第一轮那个词，池子里还是一个。
            #
            # V0.7.47 加一条：**已经写进过文章的词默认不再带**。原来池子只增不减，
            # 背了三轮之后点生成，第二篇里全是第一篇的老词——用户的原话是
            # 「这不行」。用过的词仍然记着（「历史」里能翻到），只是默认不参与；
            # 想再带回来，界面上有开关，勾不勾由人决定。
            auto_n = int(st.session_state.get(STUDY_AUTO_N, STUDY_AUTO_DEFAULT))
            stuck_all = log.pending()
            used = set(_study_used_words())
            stuck_fresh = [w for w in stuck_all if w not in used]
            used_left = len(stuck_all) - len(stuck_fresh)
            carry = False
            if used_left:
                carry = st.checkbox(
                    f"也带上已经写进文章的 {used_left} 个生词（默认不带：它们已经陪你在文章里见过一次了）",
                    key=STUDY_CARRY_USED,
                    value=False,
                )
            stuck = stuck_all if carry else stuck_fresh
            take = stuck[:auto_n]
            if stuck:
                tip = f"生词是累计的：连同前几批，现在有 {len(stuck_all)} 个词还没掌握。"
                if used_left and not carry:
                    tip += f"其中 {used_left} 个已经进过文章，这次先不带；"
                if len(stuck) > len(take):
                    tip += f"一次最多带 {len(take)} 个，先挑最久没碰的。"
                st.caption(tip)
            elif used_left:
                st.caption(
                    f"手上的 {used_left} 个生词都已经写进过文章了。"
                    "想拿它们再写一篇，勾上上面那一项；或者先背一批新词。"
                )

            word_btn = (
                f"用累计 {len(stuck)} 个生词生成"
                + (f"（取 {len(take)} 个）" if len(stuck) > len(take) else "")
                if take
                else ("没有还没进过文章的生词" if used_left else "还没有没掌握的词")
            )
            # 这一批生成过没有：本次会话里刚生成（`batch["record"]` 还在内存里），
            # 或者是恢复回来的、从批次行读到过（V0.7.44）。已经生成过就不能再摆一个
            # 「看起来没生成过」的主按钮——点一下就再花一次钱，而用户以为只是看看。
            generated_before = bool(batch.get("generated") or batch.get("record"))
            want_unknown = want_all = False
            if generated_before:
                if not batch.get("record"):
                    when = _record_when(str(batch.get("record_name") or ""))
                    st.caption(
                        "这一批已经生成过一篇文章"
                        + (f"（{when} 生成的）" if when else "")
                        + "，在「历史」里能重新打开。"
                    )
                # 已经生成过就不摆主按钮：不勾这个框就点不到任何生成按钮，
                # 勾上的字面意思就是「我知道会再花一次钱」（V0.7.44）。
                if st.checkbox("再生成一篇（会再花一次钱）", key="regen_arm"):
                    c1, c2 = st.columns([1, 1])
                    want_unknown = c1.button(
                        word_btn, use_container_width=True, disabled=not take, key="regen_unknown"
                    )
                    want_all = c2.button(
                        f"用整批 {len(words)} 个词生成",
                        use_container_width=True,
                        key="regen_all",
                    )
            else:
                c1, c2 = st.columns([1, 1])
                want_unknown = c1.button(
                    word_btn,
                    type="primary",
                    use_container_width=True,
                    disabled=not take,
                )
                want_all = c2.button(f"用整批 {len(words)} 个词生成", use_container_width=True)
            st.button("再来一批", use_container_width=True, on_click=_study_reset)

            # 刚背完这一批，正是最想回看一眼的时候（今天累计多少、连续几天了）。
            # 这里不报「明天到期」：`pool` 只在开始页那个分支里有，结束页拿不到当前词池，
            # 与其给一个跨词书的糊涂数，不如不给——开始页那处已经写得够细。
            st.divider()
            _study_progress(on_hosted=on_hosted)

            # 自动生成：只在「刚背完这一批」的这一次渲染里触发，且只触发一次。
            # 默认关——自动花钱的事不该替人决定（03 §9.7）。
            auto_now = (
                bool(st.session_state.get(STUDY_AUTO))
                and not batch.get("generated")
                and not batch.get("restored")
                and bool(take)
            )

            if auto_now or want_unknown or want_all:
                # 任何一次生成都算「这一批生成过了」：否则手动生成完再重跑页面，
                # 自动开关还开着、unknown 又非空，会再花一次钱。
                batch["generated"] = True
                picked = take if (auto_now or want_unknown) else words
                if picked:
                    with st.spinner(f"正在用 {len(picked)} 个词生成文章…"):
                        out = _study_generate(
                            picked,
                            provider=provider,
                            model=model,
                            level=level,
                            genre=genre,
                            min_coverage=min_coverage,
                            chunk_size=chunk_size,
                            on_hosted=on_hosted,
                            visitor=visitor,
                            limit=limit,
                        )
                    if out is not None:
                        batch["record"] = out
                        batch["record_words"] = picked
                        # 把「生成的是哪一篇」写进批次行：恢复回来的批次才知道自己生成过，
                        # 也就不会在结束页再给一个「用累计 N 个生词生成」的主按钮（V0.7.44）。
                        batch["record_name"] = Path(out[1]).name
                        batch["generated"] = True
                        try:
                            study.BatchLog().attach(
                                batch["id"], record=batch["record_name"], record_words=picked
                            )
                        except OSError:
                            pass
                        st.session_state[LS_DIRTY] = True

            saved = batch.get("record")
            if saved:
                record, path, note, elapsed, _dropped = saved
                st.caption(
                    "这一篇用的是："
                    + "、".join(f"`{w}`" for w in batch.get("record_words", []))
                )
                st.divider()
                _show_article(record, provider=provider, model=model)
                _show_result(
                    record, path, note, elapsed,
                    show_path=not on_hosted, provider=provider, model=model,
                )

    # —— 常显的价格与「背完自动生成」开关 ——
    st.divider()
    st.toggle(
        "背完这一批，自动生成一篇文章",
        value=False,
        key=STUDY_AUTO,
        help="默认关：会自动花钱的事不该替你做。打开后，在最后一张卡点完时自动用"
        "「累计还没掌握的词」生成——一个都没有就不生成。也可以不打开，背完自己点按钮。",
    )
    st.slider(
        "自动生成时最多用几个词",
        *STUDY_AUTO_RANGE,
        value=STUDY_AUTO_DEFAULT,
        step=1,
        key=STUDY_AUTO_N,
        disabled=not bool(st.session_state.get(STUDY_AUTO)),
        help="默认 17：等于「自动分篇」的一篇，实测 5 次全中、1 轮就够。"
        "生词不够 17 个时全部用上。",
    )
    parts = [_money_hint(shown_model)]
    if on_hosted:
        if limit > 0:
            parts.append(f"今天还剩 {max(0, limit - hosted.used(visitor))} 篇")
        else:
            parts.append(f"今天已生成 {hosted.used(visitor)} 篇（当前不限次）")
    st.caption("💰 " + "；".join(parts) + "。生成一次就是一次真请求，按 token 计费。")

    # —— 浏览器备份（V0.7.43）——
    # 只在状态变过时写一次（开批 / 标一个 / 再来一批），内容没变就不重复写。
    # 必须放在渲染里而不是按钮回调里：回调里只能改 session_state，不能渲染组件。
    if st.session_state.pop(LS_DIRTY, False):
        # 不能直接用上面那个局部 batch：点「开始这一批」后回调改的是 session_state，
        # 这一轮渲染里的 batch 还是改之前的 None。
        latest = st.session_state.get(STUDY_BATCH)
        _ls_write(latest, int(latest.get("index", 0)) if latest else 0)


# ---------- 页面 ----------

# 是否跑在公共站点（Streamlit Cloud）。main() 里按 Secrets 判定后写入，
# 供 _history_tab 之类不接参数的渲染函数判断该不该露出本机路径和别人的记录。
ON_HOSTED = False

# 翻译次数上限（V0.7.18）：0 = 不限。和「每天几篇」分开算，量纲不一样。
# 宣传期最怕的不是限得太紧，而是忘了限：翻译每次都真扣项目那把 key 的钱。
T_LIMIT = 0


# 同一位访客半小时内只记一条 VISIT：刷新、改侧边栏都会重跑脚本，
# 不去重的话日志里全是同一个人，看着像来了十个。
# 注意不能放在模块级变量里——Streamlit 每次交互都重新执行整个脚本，模块变量会被重置，
# 所以用 cache_resource 挂在进程上。
VISIT_DEDUPE_SECONDS = 1800


@st.cache_resource
def _visit_seen() -> dict[str, float]:
    """进程内共享的「谁刚来过」表，进程重启才清空。"""
    return {}


def _note_visit(visitor: str, on_hosted: bool, limit: int, used: int, source: str = "-") -> None:
    """一个会话只记一次；再叠加半小时去重，防止刷新刷出一串同名记录。"""
    if st.session_state.get("_visit_logged"):
        return
    st.session_state["_visit_logged"] = True
    seen = _visit_seen()
    if time.time() - seen.get(visitor, 0.0) < VISIT_DEDUPE_SECONDS:
        return
    seen[visitor] = time.time()
    # src 是给排查用的：ip / session / anon。如果不是 ip，说明限额其实按会话算
    _log("VISIT", who=visitor[:6], src=source, hosted=int(on_hosted), limit=limit, left=max(0, limit - used))


# 手机端只改三处，不改布局也不碰生成链路（判据见 tools/measure_mobile.py）：
# 1. 输入框/下拉一律 16px——iOS 聚焦小于 16px 的输入框会自动放大整页，
#    用户会以为「页面自己缩放了一下」，其实是浏览器在迁就 14px 的字；
# 2. 勾选项与标签从 14 提到 15，手机上不再像缩微版；
# 3. 顶部工具栏只留一个 ⋮（Deploy / Stop 收进菜单，窄屏上它俩最占地）。
MOBILE_CSS = """
<style>
@media (max-width: 640px) {
  textarea,
  input,
  div[data-baseweb="select"] input,
  div[data-baseweb="select"] div {
    font-size: 16px !important;
  }
  [data-testid="stWidgetLabel"] p,
  label[data-testid="stWidgetLabel"],
  [data-testid="stCheckbox"] p,
  [data-testid="stRadio"] p {
    font-size: 15px !important;
  }
  .stButton button,
  .stDownloadButton button {
    font-size: 16px !important;
  }
  /* 词义表：四列要挤进 322px（正文 358 减去折叠区左右内边距）。默认按内容分配宽度，
     释义会被压成三四个字一行，所以窄屏上钉死比例，并整体降到 14px。 */
  [data-testid="stTable"] {
    width: 100% !important;
  }
  [data-testid="stTable"] table {
    font-size: 14px !important;
    width: 100% !important;
    table-layout: fixed !important;
  }
  [data-testid="stTable"] td,
  [data-testid="stTable"] th {
    padding: 4px 6px !important;
  }
  [data-testid="stTable"] tr > *:nth-child(1) { width: 24% !important; }
  [data-testid="stTable"] tr > *:nth-child(2) { width: 28% !important; }
  [data-testid="stTable"] tr > *:nth-child(3) { width: 14% !important; }
  [data-testid="stTable"] tr > *:nth-child(4) { width: 34% !important; }
}

/* 段落翻译条：一条 10px 的细线，不写字，点一下出中文。
   只锁在 .st-key-trbar-* 容器里——Streamlit 给 st.container(key=...) 的类名是 st-key-<key>，
   有了它才能只压这一条，而不牵连「生成文章」那个按钮。 */
[class*="st-key-trbar-"] {
  margin: -4px 0 0 0;
  width: 100% !important;
}
/* help= 会额外渲染一个「?」提示图标按钮，一并被上面的宽度规则撑开了，
   结果每段下面变成两条线。这里把它藏掉：细线本来就不写字，提示交给点击后的结果。 */
[class*="st-key-trbar-"] [data-testid="stTooltipIcon"] {
  display: none !important;
}
/* 三层都得撑满：容器 → stButton 外壳 → 按钮本身。
   只给 button 设 width:100% 没用，它的父级是 inline-flex，宽度由内容（这里 font-size:0）决定，
   实测只有 16px 宽——一条 16px 的短杠，不是一条线，手机上还点不准。 */
[class*="st-key-trbar-"] > div,
[class*="st-key-trbar-"] [data-testid="stButton"],
[class*="st-key-trbar-"] [data-testid="stButton"] > div,
[class*="st-key-trbar-"] .stTooltipHoverTarget {
  width: 100% !important;
  display: block !important;
}
[class*="st-key-trbar-"] button {
  display: block !important;
  height: 12px !important;
  min-height: 12px !important;
  max-height: 12px !important;
  padding: 0 !important;
  border: none !important;
  border-top: 1px dashed rgba(140, 140, 140, 0.5) !important;
  border-radius: 0 !important;
  background: transparent !important;
  width: 100% !important;
  font-size: 0 !important;
  line-height: 0 !important;
}
[class*="st-key-trbar-"] button:hover {
  border-top-color: rgba(140, 140, 140, 0.95) !important;
  background: rgba(140, 140, 140, 0.06) !important;
}
[class*="st-key-trbar-"] button:focus {
  box-shadow: none !important;
}
/* 译文：跟在英文段下面，读起来要像"这一段的中文"，别像另一段正文 */
[class*="st-key-trtxt-"] {
  margin: -10px 0 2px 0;
}
[class*="st-key-trtxt-"] p {
  font-size: 0.86rem !important;
  line-height: 1.6 !important;
}
</style>
"""


def _inject_mobile_css() -> None:
    st.markdown(MOBILE_CSS, unsafe_allow_html=True)


def main() -> None:
    st.set_page_config(page_title="vocab-reader", page_icon="📖", layout="centered")
    _inject_mobile_css()

    # 托管平台（Streamlit Cloud）把密钥放在 Secrets 里，这里落成一份 secrets.toml，
    # 让 config / cli 一行都不用改。本机已经有 secrets.toml 时这一步什么都不做。
    raw_secrets = _secrets_raw()
    notice = hosted.adopt_secrets(raw_secrets)
    if "没能" in notice:
        st.warning(notice)

    on_hosted = hosted.is_hosted(raw_secrets)
    limit = hosted.daily_limit(raw_secrets)
    t_limit = hosted.translate_daily_limit(raw_secrets)
    visitor, visitor_src = _visitor_info()
    global ON_HOSTED, T_LIMIT
    ON_HOSTED = on_hosted
    T_LIMIT = t_limit

    # 一个会话只记一次「来过」，否则每点一下侧边栏都会重跑脚本，日志会刷成噪音
    _note_visit(visitor, on_hosted, limit, hosted.used(visitor), visitor_src)

    st.title("vocab-reader")
    st.caption("把自己正在背的单词变成一篇英文短文，看看它们真的用上了几个。")
    if on_hosted:
        # 托管版所有人共用一份 data/study 与 data/records，容器里没有「用户」这个概念。
        # 不写清楚的话，别人背到一半的批次会被当成「我上次没背完」，而且历史页是禁用的，
        # 用户没有任何地方能自己发现这件事——所以放在标题正下方，最显眼的位置。
        st.warning(
            "**线上演示版：这里的记录不分你我**\n\n"
            "这页只演示功能。数据放在所有人共用的空间里，没有账号、也不按人分开——"
            "你可能看到别人背到一半的批次、别人攒的生词，别人也可能看到你的。"
            "功能都能用，但别把这里的记录当成你自己的；要干净的个人记录，请在本地运行。"
        )
        # 免费实例没人用时会睡着，第一次来的人常把它当成「打不开」直接走掉。
        # 侧边栏那句手机上要展开才看得到，所以这里再放一行，位置最显眼。
        st.caption(
            "⏳ 第一次打开可能要等半分钟：没人用的时候它会睡过去。"
            "如果页面停在 “Zzzz” 或者有个「Yes, get this app back up!」按钮，点一下它，"
            "等 30 秒再刷新就能用；之后一直很快。"
        )
        # 访客会问两件事：这到底是谁做的、以后还会不会变。回答放在顶部折叠里——
        # 摊开是一段话，收起来只有一行，不挤压上面的「开始这一批」。
        with st.expander("这个站点是什么 · 现在做到哪一步了"):
            st.markdown(
                "**一个人做的开源小工具，不是产品**\n\n"
                "起因很简单：四六级单词背了记不住，"
                "想让它们出现在一篇读得懂的短文里，并且如实告诉你这篇到底用上了几个。\n\n"
                "**功能已经定型了**\n\n从词书取词、四档自评、按 FSRS 排下一次复习、攒够生词生成文章、"
                "报覆盖率——这条回路不会再大改。接下来两三个月不铺新功能，而是把已有的数据用起来"
                "（进度回看、导出），以及**把本地版打包成双击就能开的程序**——"
                "到那时数据在你自己机器上，上面那条「不分你我」就不再适用。\n\n"
                "**现在能做什么**\n\n随便试，功能都是真的；只是记录别当真，想要干净的就等本地版"
                "（或者现在就 clone 仓库自己跑）。用着不对、哪个词读得别扭，去 GitHub 的 issue 说："
                "[github.com/Llt-hub/vocab-reader](https://github.com/Llt-hub/vocab-reader)。"
            )

    ready = _transport_ready()
    providers = _providers()

    with st.sidebar:
        # 手册放最上面（owner 要求）：新人第一眼就能看到「能干什么、花多少」，
        # 而不是先撞上一堆滑条。默认折叠，不占地方。
        with st.expander("使用手册（点开看）", expanded=False):
            st.markdown(
                """
**1. 给词**
- 直接往「要用的词」里粘笔记就行：序号、音标、词性、中文释义、括号都会被忽略。
- 只认**单个单词**；词组（`listen to`、`look at`）和纯中文会被丢掉，丢掉多少会列在下面。

**2. 图里的词（截图 / 拍照）**
- 一次可以**传多张**，也可以分几次传：读出来的词会并成一份，让你删行、改字母。
- 点按钮是**加进**上面的框，不是覆盖——先贴一半、再拿笔记补齐，两边的词会待在一起，重复的自动跳过。
- **整页课本只拍词表那一栏**：手机和页面平行、垂直俯拍，让词条那一列整个进画面。别把课文正文拍进来——实测同一跨页，只留词表那一栏读出 20/23，整张斜着拍只有 11/23（正文和释义会跟词条挤到同一行，模型就分不清哪个是要背的词）。
- 读出**正文或释义里的普通词**（`one`、`else`、`in`）是正常的，在下面那个框里删掉那几行就行。
- 上传门是 66 MB，**每张图单独算**：读图只吃 6 MB 以内，超过的那一张自己缩到 6 MB（字会略糊，认错的字母自己改）——传 7 张 7 MB 的图，是 7 张各缩一次，不会把 49 MB 压成一坨。
- 多张会**一张一张读**（每张 1–5 秒），某一张失败不影响其它张。
- **识别由视觉模型完成，不保证 100%**：字越潦草越容易看错一个字母（`zest` 读成 `zeal`），填进去之前扫一眼。
- 同一张图只读一次，不会重复扣钱。

**3. 花多少**
- **一天到底多少**：50 个词（20 词一面笔记 = 3 张照片）+ 3 篇短文 + 3 次整篇翻译，实测 **0.018 元**——**一天两分钱，一个月五毛**；
- 读一张图 0.001–0.003 元（按图片分辨率算，多张各算各的）；
- 生成一篇：**快速档 0.001–0.004 元、开思考约 0.016 元**——同一个模型换档差 12 倍，
  所以「生成文章」上方那行按当前模型**与档位**给实测值，以它为准；词多会自动分篇、按篇累加；
- 翻译是真请求：**每次请求约 0.001 元**（3 篇各翻一次约 0.003 元；示例那篇 499 词的长文也约 0.003 元）。示例文章本身不要钱。

**4. 看结果**
- 正文里的目标词会高亮；上方有覆盖率，漏了哪个词会逐条列出来，不假装成功；
- 覆盖率下面还有一行「难度：5000词外 12% · 四级 24% · 六级 2%」——它算的是**这篇正文**的词，本地查表、不要钱；
  「5000 词外」是绝对刻度（越小越好读，真跑的文章在 8%–16%），四六级那两个数是解释层（词库有 74% 的词没考试标签，
  只能当「至少这么多」）；点行末的问号有完整口径；
- 想要更准就开「更稳（开思考）」，慢一些（约 1 分钟，思考链写完才出正文）；词多先开「自动分篇」，比开思考更管用。
"""
            )
        st.divider()

        st.subheader("生成设置")
        level_label = st.selectbox("水平", list(LEVEL_OPTIONS), index=0)
        genre = st.selectbox("文体", GENRE_OPTIONS, index=0, help=GENRE_HELP)
        # 分篇：每篇 15–20 词时，句子才有余量，不会为了塞词把文章写成物品清单（06 §2.11.6）
        split = st.checkbox(
            "自动分篇（每篇约 17 词）",
            value=True,
            help="词多时按每篇 15–20 词切开发给模型。17 词/篇实测 5 次全中、1 轮；"
            "同一批 50 词整篇只有 2/3 达标，而且读起来像清单。代价是篇数变多。",
        )
        chunk_size = chunks.DEFAULT_CHUNK if split else None
        mode_label = st.radio(
            "速度 / 稳度",
            ["快速（不开思考，约 4 秒）", "更稳（开思考，约 1 分钟）"],
            index=0,
            help="词多时先勾下面的「自动分篇」——那比开思考更管用，也不会慢。"
            "只有分篇后某篇还是漏词，才值得开思考：它要先把思考链写完才出正文，"
            "实测 17 词一篇等了 56 秒，别以为卡死了。",
        )
        min_coverage = st.slider(
            "补轮门槛",
            min_value=0.5,
            max_value=1.0,
            value=1.0,
            step=0.05,
            help="默认 100%：漏了哪个词就带着它重写，最多 3 轮。词表里有实在融不进的词时，"
            "可以降到 90% 省一轮（代价是那一个词就没有语境可背了）。",
        )

        dprov, dmodel = _default_choice()
        catalog = _catalog_models()
        provider, model = "", ""

        if providers:
            # 第一项是「配置里的默认」，但要把解析出来的名字写出来——
            # 只写「默认」的话，谁也不知道点下去用的是哪家哪个模型。
            rows: list[tuple[str, str, str]] = [
                (f"配置里的默认（{dprov or '未指定'} / {dmodel or '未指定模型'}）", "", "")
            ]
            skipped: list[str] = []
            for name, p in providers.items():
                picked_model = p.model or catalog.get(name, "")
                if not picked_model:
                    # 只填了 key、没写 model，也没在 models.toml 里留候选：
                    # 列出来也只会点完就报「空 model」，不如提前说清楚。
                    skipped.append(name)
                    continue
                label = f"{name} / {picked_model}"
                if name == dprov:
                    label += " · 默认"
                label += f" ｜ {_short_money(picked_model)}"
                rows.append((label, name, picked_model))

            labels = [row[0] for row in rows]
            _, provider, model = rows[labels.index(st.selectbox("用哪一家模型", labels, index=0))]
            if skipped:
                st.caption(
                    "这几家填了 key 但没写 model，也没在 models.toml 里留候选，未列出："
                    + "、".join(skipped)
                )
        else:
            st.caption("还没配任何一家 key，只能用离线示例。")

        quota_slot = None
        if on_hosted:
            # 公共站点用的是项目侧那把 key，说清楚配额，别让人写到一半被拦下来。
            # 用 st.empty 占位：侧边栏比按钮先渲染，生成完要原地刷新这个数字，
            # 否则刚用掉一篇还显示旧数字，看着像没扣。
            quota_slot = st.empty()

            def _quota_text() -> str:
                if limit <= 0:
                    # 开发期默认不限次：仍然记数，让人能看到「今天用了多少」
                    return f"本站共用一把 API key：当前不限次（今天你已用 {hosted.used(visitor)} 篇）。"
                left = max(0, limit - hosted.used(visitor))
                return f"本站共用一把 API key：每位访客每天 {limit} 篇，今天还剩 {left} 篇。"

            quota_slot.caption(_quota_text())
            # 免费实例闲置会休眠，第一个访客要等唤醒；先把话说在前面，别让人以为坏了
            st.caption("打不开或转圈时点一下「Yes, get this app back up!」，等半分钟再刷新即可。")

        if ready:
            st.success("已读到 API key，会调用真实模型。")
        else:
            st.warning(
                "还没读到可用的 key，这次会用**内置示例文本**跑一遍（覆盖率不作数）。\n\n"
                "填法：把 `.streamlit/secrets.example.toml` 复制成 `secrets.toml`，"
                "在某一家的 `api_key` 里填上你的密钥。"
            )

        st.divider()
        shown_model = model or dmodel
        if shown_model:
            st.caption(f"价格参考：{shown_model} ｜ {_money_hint(shown_model)}")
        else:
            st.caption("价格参考：还没选到具体模型。")
        st.caption("仅为参考：实际按 token 用量计费，缓存命中与时段价都会让账单不一样。")
        if on_hosted:
            # 「我明明配了」这类问题不该靠猜：把读到的键名摊开，一眼看出是键名不对、
            # 放在了 section 里、还是压根没进容器。只显示键名与判定，不显示任何值。
            with st.expander("配置自检（限额不生效时看这里）", expanded=False):
                for line in _config_probe(raw_secrets):
                    st.markdown("- " + line)
                st.caption("改完密钥或环境变量要**重新部署**才会读到新值。")
        # 翻译是另一笔钱，且**每一次点击都是真请求**（示例文章也一样），别让人以为折叠就等于免费
        st.caption(
            "翻译另算，且**点一次就是一次真请求**：每次请求约 0.001 元，3 篇各翻一次约 0.003 元"
            "（示例那篇 499 词的长文也约 0.003 元，花的是这把 key）。翻译不占每天的篇数额度"
            + (f"；为避免被一个人点光，另限每位访客每天 {t_limit} 次翻译请求"
               f"（今天你已用 {hosted.translate_used(visitor)} 次，还剩 "
               f"{max(0, t_limit - hosted.translate_used(visitor))} 次）。"
               if on_hosted and t_limit > 0 else "，但它确实花钱。")
        )

        st.divider()
        st.subheader("读的时候")
        gloss_on = st.toggle(
            "右侧释义浮层",
            value=True,
            key=GLOSS_SHOW,
            help="正文上方多一个「看释义」按钮：点一下把本批目标词的音标、词性、中文释义"
            "浮在右侧，几秒后自己收走。关掉就整个不出现（不是藏起来）。",
        )
        st.slider(
            "释义停留（秒）",
            min_value=1,
            max_value=10,
            value=GLOSS_DEFAULT_SECONDS,
            step=1,
            key=GLOSS_SECONDS,
            disabled=not gloss_on,
            help="默认 3 秒：10 个词按行扫一遍要 3–4 秒。给 1 秒的结果通常不是「看清了」，"
            "而是「没看清、再点一次」——比常驻点得更勤。",
        )
        st.caption("释义是本地词典查表，0 请求、0 花费；停留时长只是别让你一直盯着它。")

    # 背单词放第一个（V0.7.41）：产品的入口是「先背」，粘贴/上传只是没词书时的旁路。
    # 变量名顺序跟着标签走，下面 with tab_xxx 的块位置不用动——Streamlit 的标签顺序只认这个列表。
    tab_study, tab_write, tab_history = st.tabs(["背单词", "生成", "历史"])

    with tab_write:
        words_text = st.text_area(
            "要用的词",
            key="words",
            height=160,
            placeholder=(
                "把正在背的词贴进来，一行一个，一行里几个也行：\n"
                "1. abandon 放弃\n"
                "ambiguous（adj. 模糊的）\n"
                "coherent /kəʊˈhɪərənt/adj. 连贯的\n"
                "naive, lasting; genuine"
            ),
            help="直接粘笔记就行：序号、中文释义、括号、词性、音标都会被忽略；"
            "被丢掉的内容会在下面列出来（词组暂不支持）。",
        )

        # 词一贴进来就说一句人话：这批里几个是四六级词表里的词。
        # 只提示、**不做筛选**：词库是通用词库，一旦给筛选器，人会以为词是按考试编的。
        # 也只数「在表里」的，不说「其余不是六级词」——ECDICT 有 74% 的词压根没有考试标签。
        # 六级表里本来就含九成四级词（3,846 个四级词里 3,450 个也标了六级），
        # 所以多数情况下只说一个数：说「7 个六级、6 个四级」会让人以为凑出了 13 个词。
        _exam = lexicon.exam_tags()
        if _exam:
            try:
                _pasted = importer.parse_pasted(words_text)[0]
            except Exception:  # 粘贴框里有奇怪内容，这句提示不值得让页面报错
                _pasted = []
            _counts = lexicon.exam_tag_counts(_pasted, _exam)
            _total = len({w.lower() for w in _pasted})
            _n6, _n4 = _counts.get("cet6", 0), _counts.get("cet4", 0)
            _either = len(
                {w.lower() for w in _pasted} & (_exam["cet6"] | _exam["cet4"])
            )
            if _either:
                if _either == _n6:
                    _head = f"{_either} 个在六级词表里"
                elif _either == _n4:
                    _head = f"{_either} 个在四级词表里"
                else:
                    _head = f"{_either} 个在四六级词表里（六级 {_n6}、四级 {_n4}）"
                st.caption(
                    f"这批 {_total} 个词里，{_head}"
                    "（ECDICT 标签，只做提示、不影响生成；没标的不代表不是该考试的词）。"
                )

        def _fill_sample() -> None:
            # 回调在脚本重跑之前执行，这时给带 key 的控件赋值是安全的
            st.session_state["words"] = SAMPLE

        def _append_words(text: str) -> None:
            """把识别到的词**接在**粘贴框已有内容后面。

            owner 提的 bug：原来这里是 `words = text`，一点就把已经贴的词全覆盖了——
            他真实的用法是「先贴一半，再拿笔记上的另一半补齐」，覆盖等于只能用一半。
            现在：已有的词原样保留，只往后追加没出现过的（大小写不敏感，跳过重复）。
            """
            existing = st.session_state.get("words", "") or ""
            try:
                have = {w.lower() for w in importer.parse_pasted(existing)[0]}
            except Exception:  # 粘贴框里有奇怪内容也照样能追加
                have = set()
            add: list[str] = []
            for line in text.splitlines():
                word = line.strip()
                if not word or word.lower() in have or word.lower() in {a.lower() for a in add}:
                    continue
                add.append(word)
            if not add:
                return
            kept = existing.rstrip("\n")
            st.session_state["words"] = (
                f"{kept}\n" + "\n".join(add) if kept.strip() else "\n".join(add)
            )

        # 截图入口：背单词的人手里是纸质书、是背词 App 的屏幕，不是一段能复制的文本。
        # 只负责「读出来、摆给你看、你点头才填进去」——绝不自动覆盖你已经贴了的东西。
        # 两段分开写：一段说「认什么」，一段说「花多少」（owner：挤成一段读起来像一坨）。
        st.caption(
            "只认单个单词：整句、词组（`listen to` / `look at`）、纯中文和页码都会跳过，"
            "一条一条的单词表最合适。**一次可以传多张**，读出来的词会并成一份给你确认。"
        )
        st.caption(
            "💰 传图就调一次视觉模型，**按图的分辨率计费**：一张手机照片 0.001–0.003 元，"
            "多张各算各的；同一张图只读一次，不会重复扣。"
        )
        shots = st.file_uploader(
            "或者传截图 / 拍照（可多张）",
            type=["png", "jpg", "jpeg", "webp"],
            key="shot",
            accept_multiple_files=True,
            help="背词 App 的生词本、课本上的一页、手写笔记都能试，一次可以选多张。"
            "**整页课本只拍词表那一栏、垂直俯拍**，别把课文正文拍进来（实测同一跨页："
            "只留词表那一栏 20/23，整张斜拍只有 11/23）。"
            "只读出英文单词，序号、音标、词性、中文释义都不进词表。"
            "上传本身不设小门槛（单文件到 66 MB 都能传），但**读图只吃 6 MB 以内**："
            "超过的那一张会自己等比缩到 6 MB 再读——**每张各缩各的，不合并**，"
            "所以传几张不会让每张更糊。认错几个字母可以自己改。",
        )
        if shots:
            files = list(shots)
            total_mb = sum(f.size for f in files) / 1024 / 1024
            if len(files) > 1:
                st.caption(
                    f"这次 {len(files)} 张、共 {total_mb:.1f} MB：会**一张一张读**，"
                    "所以耗时是叠加的（每张 1–5 秒）；某一张失败不影响其它张。"
                )
            reader, why = _ocr_reader(provider, model)
            items: dict[str, ocr.ImageRead] = st.session_state.setdefault(OCR_ITEMS, {})
            notes: dict[str, str] = st.session_state.setdefault(OCR_NOTES, {})
            if reader is None:
                st.error(f"读图没法开始：{why}")
            else:
                fresh = [f for f in files if hashlib.sha256(f.getvalue()).hexdigest() not in items]
                for index, f in enumerate(files, 1):
                    data = f.getvalue()
                    digest = hashlib.sha256(data).hexdigest()
                    if digest in items:
                        continue  # 这张读过：不重复花钱
                    slim, note = ocr.shrink_to_fit(data)
                    with st.spinner(f"正在读第 {index}/{len(files)} 张（{f.name}）…"):
                        got = ocr.read_words(slim, backend=reader)
                    _log(
                        "OCR",
                        who=_visitor()[:6],
                        ok=got.ok,
                        words=len(got.words),
                        mb=round(f.size / 1024 / 1024, 1),
                        secs=round(got.elapsed, 1),
                    )
                    items[digest] = got
                    if note:
                        notes[digest] = note
                if fresh:
                    st.session_state.pop(OCR_PICK, None)  # 换了图：旧的选择必须清掉

            got_list = [items[hashlib.sha256(f.getvalue()).hexdigest()]
                        for f in files if hashlib.sha256(f.getvalue()).hexdigest() in items]
            ok_list = [g for g in got_list if g.ok and g.words]
            if ok_list:
                merged: list[str] = []
                seen: set[str] = set()
                for g in ok_list:
                    for word in g.words:
                        if word.lower() not in seen:
                            seen.add(word.lower())
                            merged.append(word)
                spend = sum(g.cost or 0 for g in got_list)
                secs = sum(g.elapsed for g in got_list)
                where = f"{len(ok_list)} 张" if len(files) > 1 else "这张"
                st.success(
                    f"{where}读出 {len(merged)} 个词 · 用时 {secs:.1f} 秒 · 花费 {_shot_cost(spend)}"
                )
                for f in files:
                    note = notes.get(hashlib.sha256(f.getvalue()).hexdigest())
                    if note:
                        st.caption(f"{f.name}：{note}")
                # 这一步只「认字」，不知道哪个是你今天要背的：形近词（site）、派生词
                # （administration / guidance）、括号里的英文注释（pattern）都会被读出来。
                # 实测一张手写笔记 18 个词里有 6 个不是目标词，所以让人自己改，而不是替他猜。
                # 另外实测潦草时会「换一个字母」（zest→zeal、horizon→harden），所以这里
                # 用可以直接改字的文本框：删行 = 不要，改字母 = 纠正。
                # （原来的 st.pills 只能点掉；st.data_editor 在魔搭创空间里渲染不出来，
                #   063 的 chunk 401/RESET，线上只剩一句说明、没有表，所以两种都不用。）
                st.caption(
                    "删掉不要的行，认错的字母直接改（实测潦草时会把 zest 读成 zeal）。"
                    "形近词、派生词、括号里的英文注释都会被读出来——机器只认得字，"
                    "哪个词属于今天的词表只有你知道。识别由视觉模型完成，不保证 100% "
                    "准确，填进去之前扫一眼。"
                )
                if OCR_PICK not in st.session_state:
                    st.session_state[OCR_PICK] = "\n".join(merged)
                edited = st.text_area(
                    "读出来的词（一行一个）",
                    key=OCR_PICK,
                    height=min(300, 46 + 26 * len(merged)),
                )
                chosen: list[str] = []
                for line in (edited or "").splitlines():
                    word = line.strip()
                    if word and word.lower() not in {w.lower() for w in chosen}:
                        chosen.append(word)
                # 「词典里查不到」只标出来，不替人删：形近词 / 读错一个字母最容易落在这里，
                # 但真词也有查不到的时候（生僻词、专有名词），静默删掉等于替他做决定。
                lex = _lexicon()
                if lex.available:
                    unknown = [w for w in chosen if not lex.is_word(w)]
                    if unknown:
                        st.caption(
                            f"⚠️ 这 {len(unknown)} 个词本地词典（{len(lex):,} 词）里查不到，"
                            "多半是读错或混进来的噪音："
                            + "、".join(f"`{w}`" for w in unknown[:8])
                            + ("…" if len(unknown) > 8 else "")
                            + "。**只标出来，不替你删**——不像你要背的就删掉那行，字母错了直接改。"
                        )
                # 按钮说清是「追加」：不覆盖已经贴的那些词
                try:
                    had = len(importer.parse_pasted(words_text)[0]) if words_text.strip() else 0
                except Exception:
                    had = 0
                label = (
                    f"把这 {len(chosen)} 个词加进上面的框（保留已有的 {had} 个）"
                    if chosen and had
                    else f"把这 {len(chosen)} 个词填进上面的框" if chosen
                    else "没有可填的词"
                )
                st.button(
                    label,
                    on_click=_append_words,
                    args=("\n".join(chosen),),
                    disabled=not chosen,
                    use_container_width=True,
                )
            if len(ok_list) < len(files) or not ok_list:
                fails = [f for f in files
                         if hashlib.sha256(f.getvalue()).hexdigest() in items
                         and not (items[hashlib.sha256(f.getvalue()).hexdigest()].ok)]
                if fails and not ok_list:
                    first = items[hashlib.sha256(fails[0].getvalue()).hexdigest()]
                    st.warning(first.message)
                    st.caption(
                        "读图走的是千问的视觉模型（qwen-vl-ocr），换成别家 provider 就走不通；"
                        "这条不通时用上面的粘贴框即可，功能一样。"
                    )
                elif fails:
                    st.caption(
                        "下面这几张没读出来（其余张不受影响，可以单独重传或直接手打）："
                        + "；".join(
                            f"{f.name}：{items[hashlib.sha256(f.getvalue()).hexdigest()].message}"
                            for f in fails[:3]
                        )
                    )
            dropped_all = [(g, d) for g in got_list for d in g.dropped]
            if dropped_all:
                st.caption(
                    f"另有 {len(dropped_all)} 条没当成目标词（词组、纯中文、页码之类）："
                    + "；".join(d.describe() for _, d in dropped_all[:3])
                    + ("…" if len(dropped_all) > 3 else "")
                )

        # 花钱要在按钮之前说，别等出结果才报账（owner 反馈）。按元写，分会让人现算。
        # 默认那一行 provider / model 都是空串，真正用的是 dprov / dmodel，所以这里跟着兜底。
        pair = MEASURED_PER_ARTICLE.get(model or dmodel)
        # 上面选的是哪一档，这里就报哪一档：同一模型两档差 12 倍（06 §2.49），
        # 报错档等于报错价——默认档的人会被吓退，开思考的人会被少报。
        thinking = "更稳" in (locals().get("mode_label") or "")
        if pair is None:
            cost_line = "点「生成文章」就是一次真请求，按 token 计费（这一家没实测过单价）。"
        else:
            fast, think = pair
            if not fast and not think:
                cost_line = "点「生成文章」就是一次真请求，这个模型免费。"
            elif thinking:
                cost_line = (
                    f"点「生成文章」就是一次真请求：你选的是「更稳（开思考）」，这一档实测一篇约 "
                    f"{_shot_cost(think)}，词多自动分篇就按篇累加。"
                    if think else
                    "点「生成文章」就是一次真请求：这一家只量过快速档，开思考按 token 实算，"
                    "生成完账单会给实际数。"
                )
            elif fast is not None:
                cost_line = (
                    f"点「生成文章」就是一次真请求：默认「快速（不开思考）」实测一篇约 "
                    f"{_shot_cost(fast)}，词多自动分篇就按篇累加。"
                )
            else:
                cost_line = (
                    "点「生成文章」就是一次真请求：这一家的快速档没单独量过（只量过开思考），"
                    "按 token 实算，生成完账单会给实际数。"
                )
        st.caption(cost_line)

        col1, col2 = st.columns([1, 1])
        with col1:
            go = st.button("生成文章", type="primary", use_container_width=True)
        with col2:
            st.button("填入示例词表", on_click=_fill_sample, use_container_width=True)

        if words_text.strip():
            try:
                preview, dropped = importer.parse_pasted(words_text)
            except Exception:  # 解析器不该在这里崩，崩了也不该挡住页面
                preview, dropped = [], []
            if preview:
                st.caption(f"解析出 {len(preview)} 个词：" + "、".join(preview))
                lex = _lexicon()
                if lex.available:
                    unknown = [w for w in preview if not lex.is_word(w)]
                    if unknown:
                        st.caption(
                            f"⚠️ 其中 {len(unknown)} 个词本地词典里查不到（拼错？）："
                            + "、".join(f"`{w}`" for w in unknown[:8])
                            + ("…" if len(unknown) > 8 else "")
                        )
                group_hint = chunks.describe(chunks.split_words(preview, chunk_size or 0))
                if group_hint:
                    st.caption(
                        f"这次会分成 {group_hint}：每篇单独算覆盖率，最后给一个合计。"
                    )
            if dropped:
                st.warning(
                    f"{len(dropped)} 条没有当成目标词：\n\n"
                    + "\n".join(f"- {d.describe()}" for d in dropped[:8])
                    + ("\n- …" if len(dropped) > 8 else "")
                )

        if go:
            if not words_text.strip():
                st.error("先贴几个单词。")
            else:
                quota = hosted.consume(visitor, limit) if on_hosted else None
                if quota is not None and not quota.allowed:
                    _log("DENY", who=visitor[:6], used=quota.used, limit=limit)
                    st.error(
                        f"今天这 {limit} 篇用完了——公共站点用的是项目侧那把 key，"
                        "所以只能限额。明天再来，或者 clone 下来填自己的 key 跑，"
                        "README 第一节就是三分钟跑通。"
                    )
                else:
                    # 生成前先记一笔：崩了也能从日志里看出「有人点了但失败了」
                    _log(
                        "GEN",
                        who=visitor[:6],
                        words=len(preview),
                        mode=mode_label,
                        model=model or "-",
                    )
                    try:
                        record, path, note, elapsed, dropped = _generate(
                            words_text,
                            level=LEVEL_OPTIONS[level_label],
                            genre=genre,
                            think=("更稳" in mode_label),
                            provider=provider,
                            model=model,
                            min_coverage=min_coverage,
                            chunk_size=chunk_size,
                        )
                    except cli.CliError as exc:
                        _log("FAIL", who=visitor[:6], kind="CliError", detail=str(exc)[:120])
                        st.error(f"出错了：{exc}")
                    except Exception as exc:  # 网络、配置之外的意外，给一条能复制的信息
                        _log("FAIL", who=visitor[:6], kind=type(exc).__name__, detail=str(exc)[:120])
                        st.error(f"意外的错误：{exc}")
                    else:
                        _log(
                            "OK",
                            who=visitor[:6],
                            words=len(preview),
                            elapsed=f"{elapsed:.1f}s",
                            model=record.model,
                        )
                        st.session_state["last"] = (record, path, note, elapsed)
                        if quota_slot is not None:
                            # 这一篇已经扣掉了，侧边栏立刻改成真实剩余
                            quota_slot.caption(_quota_text())
                        st.divider()
                        _show_article(record, provider=provider, model=model)
                        _show_result(
                            record, path, note, elapsed,
                            show_path=not on_hosted, provider=provider, model=model,
                        )

        # 点过一次之后，重跑页面（比如改设置）也要能看到上一次的结果
        elif st.session_state.get("last"):
            record, path, note, elapsed = st.session_state["last"]
            st.divider()
            _show_article(record, provider=provider, model=model)
            _show_result(
                record, path, note, elapsed,
                show_path=not on_hosted, provider=provider, model=model,
            )

        # 还没生成、也还没贴词：先把成品摆出来，别让访客拿二十秒去赌这个项目值不值得试
        if not go and not st.session_state.get("last") and not words_text.strip():
            # 小屏幕上示例会落到折叠线以下，先在按钮下面给一句指路
            st.caption("↓ 下面这篇是预置示例，不用额度、不用等：先看它给什么，再贴你自己的词。")
            _show_demo(provider=provider, model=model)

    with tab_study:
        _study_tab(
            provider=provider,
            model=model,
            shown_model=shown_model,
            on_hosted=on_hosted,
            visitor=visitor,
            limit=limit,
            level=LEVEL_OPTIONS[level_label],
            genre=genre,
            min_coverage=min_coverage,
            chunk_size=chunk_size,
        )

    with tab_history:
        _history_tab(
            provider=provider,
            model=model,
            level=LEVEL_OPTIONS[level_label],
            genre=genre,
            min_coverage=min_coverage,
            chunk_size=chunk_size,
            on_hosted=on_hosted,
            visitor=visitor,
            limit=limit,
        )


_relaunch_in_streamlit()
main()
