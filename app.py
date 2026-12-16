"""vocab-reader 的 Streamlit 单页界面。

用法：`streamlit run app.py`

设计原则（与命令行保持一致，不在页面里另起一套逻辑）：
- 生成全部走 `cli.run()`，页面只负责收集参数、显示进度、展示结果；
- 页面能显示的信息不比命令行少：丢弃清单、覆盖率、缺失词、轮数、耗时、落盘路径；
- 生成过程中的正文是**边收边显示**的（复用 `highlight.StreamHighlighter`），
  思考链不显示——它只是模型在打草稿，给人看只会让人以为文章跑偏了。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import streamlit as st
from streamlit import runtime

from src import cli, config, highlight, importer, paths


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
GENRE_OPTIONS = ["说明", "叙事", "议论", "评论"]

SAMPLE = "ambiguous, coherent, empirical, feasible, legitimate, compensate"


# ---------- 配置相关 ----------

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


# ---------- 生成 ----------

def _generate(
    words_text: str,
    *,
    level: str,
    genre: str,
    think: bool,
    provider: str,
    min_coverage: float,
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
        think=think,
        min_coverage=min_coverage,
        on_dropped=dropped.extend,
        on_delta=on_delta,
        on_round=on_round,
    )
    elapsed = time.perf_counter() - started
    caption.empty()
    placeholder.markdown(highlight.mark(record.article, record.pack.words, "markdown"))
    return record, path, note, elapsed, dropped


def _show_result(record, path, note, elapsed: float) -> None:
    total = len(record.pack.words)
    hit = total - len(record.missed)

    c1, c2, c3 = st.columns(3)
    c1.metric("覆盖率", f"{record.coverage:.0%}", f"{hit}/{total} 个词")
    c2.metric("缺失词", f"{len(record.missed)} 个")
    c3.metric("耗时", f"{elapsed:.1f}s", f"{record.attempts} 轮")

    if record.missed:
        st.warning(
            "这几词这次没写进去："
            + "、".join(record.missed)
            + "。想全中就把「补轮门槛」拉到 100%，或打开「更稳（开思考）」。"
        )
    if record.truncated_rounds:
        st.error(
            f"{record.truncated_rounds} 轮输出被截断（`max_tokens` 偏小）。"
            "这不是模型的问题，先把 `max_tokens` 调大再看覆盖率。"
        )

    st.caption(f"来源：{note} ｜ 模型：{record.model} ｜ 模式：{record.mode or '—'}")
    st.caption(f"已保存：{path}")
    st.download_button(
        "下载这篇（Markdown）",
        data=path.read_text(encoding="utf-8"),
        file_name=path.name,
        mime="text/markdown",
    )


# ---------- 历史 ----------

def _history_tab() -> None:
    folder = paths.RECORDS_DIR
    files = sorted(folder.glob("*.md"), reverse=True) if folder.exists() else []
    if not files:
        st.info(f"还没有生成记录。生成过的文章会落在 `{folder}`。")
        return

    labels = [f"{f.stem}（{datetime.fromtimestamp(f.stat().st_mtime):%H:%M}）" for f in files]
    chosen = st.selectbox("挑一篇回看", labels, index=0)
    target = files[labels.index(chosen)]
    st.caption(f"{target}")
    st.markdown(target.read_text(encoding="utf-8"))
    st.download_button(
        "下载这一篇",
        data=target.read_text(encoding="utf-8"),
        file_name=target.name,
        mime="text/markdown",
    )


# ---------- 页面 ----------

def main() -> None:
    st.set_page_config(page_title="vocab-reader", page_icon="📖", layout="centered")
    st.title("vocab-reader")
    st.caption("把自己正在背的单词变成一篇英文短文，看看它们真的用上了几个。")

    ready = _transport_ready()
    providers = _providers()

    with st.sidebar:
        st.subheader("生成设置")
        level_label = st.selectbox("水平", list(LEVEL_OPTIONS), index=0)
        genre = st.selectbox("文体", GENRE_OPTIONS, index=0)
        mode_label = st.radio(
            "速度 / 稳度",
            ["快速（不开思考，约 4 秒）", "更稳（开思考，约 13 秒）"],
            index=0,
            help="词少（≤20）用快速就够；词多（≥50）建议开思考，覆盖率更稳。",
        )
        min_coverage = st.slider(
            "补轮门槛",
            min_value=0.5,
            max_value=1.0,
            value=0.9,
            step=0.05,
            help="覆盖率低于这个值才补一轮；补到门槛就停。想一个词都不许漏就拉到 100%。",
        )

        if providers:
            names = ["配置里的默认"] + [
                f"{name}（{p.model or '默认模型'}）" for name, p in providers.items()
            ]
            picked = st.selectbox("用哪一家", names, index=0)
            provider = "" if picked == names[0] else picked.split("（")[0]
        else:
            provider = ""

        if ready:
            st.success("已读到 API key，会调用真实模型。")
        else:
            st.warning(
                "还没读到可用的 key，这次会用**内置示例文本**跑一遍（覆盖率不作数）。\n\n"
                "填法：把 `.streamlit/secrets.example.toml` 复制成 `secrets.toml`，"
                "在某一家的 `api_key` 里填上你的密钥。"
            )

        st.divider()
        st.caption("单价参考：DeepSeek Flash 一篇约 0.006 元（0.6 分）。")

    tab_write, tab_history = st.tabs(["生成", "历史"])

    with tab_write:
        words_text = st.text_area(
            "要用的词",
            key="words",
            height=160,
            placeholder="1. abandon 放弃\nambiguous（adj. 模糊的）\ncoherent /kəʊˈhɪərənt/adj. 连贯的\nnaive, lasting; genuine",
            help="直接粘笔记就行：序号、中文释义、括号、词性、音标都会被忽略；"
            "被丢掉的内容会在下面列出来（词组暂不支持）。",
        )

        def _fill_sample() -> None:
            # 回调在脚本重跑之前执行，这时给带 key 的控件赋值是安全的
            st.session_state["words"] = SAMPLE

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
                try:
                    record, path, note, elapsed, dropped = _generate(
                        words_text,
                        level=LEVEL_OPTIONS[level_label],
                        genre=genre,
                        think=("更稳" in mode_label),
                        provider=provider,
                        min_coverage=min_coverage,
                    )
                except cli.CliError as exc:
                    st.error(f"出错了：{exc}")
                except Exception as exc:  # 网络、配置之外的意外，给一条能复制的信息
                    st.error(f"意外的错误：{exc}")
                else:
                    st.session_state["last"] = (record, path, note, elapsed)
                    st.divider()
                    _show_result(record, path, note, elapsed)

        # 点过一次之后，重跑页面（比如改设置）也要能看到上一次的结果
        elif st.session_state.get("last"):
            record, path, note, elapsed = st.session_state["last"]
            st.divider()
            st.markdown(highlight.mark(record.article, record.pack.words, "markdown"))
            _show_result(record, path, note, elapsed)

    with tab_history:
        _history_tab()


_relaunch_in_streamlit()
main()
