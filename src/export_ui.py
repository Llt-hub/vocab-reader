# -*- coding: utf-8 -*-
"""下载按钮的界面层：三处出口共用一套写法（V0.7.58）。

为什么要单独一个模块：

1. 三个地方要的按钮长得一样——`.txt` 给手机、`.md` 留排版，写三遍必然走样；
2. 托管部署只同步 `app.py` 与 `src/`，`app.py` 越长，那种「整份文件被平台判为
   需要回退」的意外就越难查（V0.7.58 真踩过：推送后 `app.py` 被自动回滚到
   上一版，而 `src/` 里的新文件没事）。界面代码拆出来之后，`app.py` 每次只多
   两行调用。

分工：这个模块 import streamlit，只管摆控件，不做单测；纯文本转换在
`src/export.py`（不 import streamlit，可离线单测）。
"""

from __future__ import annotations

from datetime import datetime

import streamlit as st

from src import export, lexicon


def article_downloads(
    markdown_text: str,
    stem: str,
    *,
    key_prefix: str = "",
    translation: str = "",
    explain: bool = False,
) -> None:
    """一篇文章的两个出口：`.txt`（手机直接看）与 `.md`（带排版）。

    `stem` 是文件名主干（不带后缀），`data/records/20261221-101500.md` 传
    `20261221-101500`，两个按钮就各自叫 `.txt` / `.md`，不会出现
    `xxx.md.txt`。`key_prefix` 只在同一页有多个实例时要给（历史页每篇一份）。

    `translation` 是会话里已经翻好的中文（V0.7.60）：非空时跟在正文后面、
    隔 6 个空行；空串则原样导出，不会多出一段空白。
    """
    txt = export.plain_text(markdown_text)
    md = markdown_text
    if translation.strip():
        txt = export.with_translation(txt, translation)
        md = export.with_translation(md, translation)

    left, right = st.columns(2)
    txt_key = {"key": f"{key_prefix}txt"} if key_prefix else {}
    md_key = {"key": f"{key_prefix}md"} if key_prefix else {}
    left.download_button(
        "下载 .txt",
        data=txt,
        file_name=f"{stem}.txt",
        mime="text/plain",
        use_container_width=True,
        **txt_key,
    )
    right.download_button(
        "下载 .md",
        data=md,
        file_name=f"{stem}.md",
        mime="text/markdown",
        use_container_width=True,
        **md_key,
    )
    if explain:
        st.caption(
            "第一颗是纯文本，手机上的微信、备忘录、WPS 都能直接打开；"
            "第二颗是带排版的原文，电脑上更好看。"
            + (
                "译文也在两个文件里，跟在正文后面、隔 6 个空行。"
                if translation.strip()
                else "点上面的「译整篇」，中文就会一起写进文件（跟在正文后面）。"
            )
        )


def words_downloads(
    words: list[str],
    lex: lexicon.Lexicon,
    *,
    key_prefix: str = "",
) -> None:
    """勾选的词 → 两个文件：一行一词的 `.txt`，带音标与释义的 `.csv`。

    `.txt` 粘进任何背词 App 都认；`.csv` 给 WPS / Excel / Anki 用。
    词义由调用方把词典实例传进来（app 里是 `_lexicon()`，带缓存），
    这样本模块不必知道词典从哪儿加载。
    """
    stamp = datetime.now().strftime("%Y%m%d")
    left, right = st.columns(2)
    extra = {"key": f"{key_prefix}txt"} if key_prefix else {}
    left.download_button(
        "下载词表（.txt）",
        data="\n".join(words) + "\n",
        file_name=f"vocab-{stamp}.txt",
        mime="text/plain",
        use_container_width=True,
        **extra,
    )
    extra = {"key": f"{key_prefix}csv"} if key_prefix else {}
    right.download_button(
        "下载词表（.csv）",
        data=export.words_csv(words, lexicon.display_rows(words, lex)),
        file_name=f"vocab-{stamp}.csv",
        mime="text/csv",
        use_container_width=True,
        **extra,
    )
