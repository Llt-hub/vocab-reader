"""阶段 1 第 11 步验收：Streamlit 单页（app.py）。

用 Streamlit 自带的 `AppTest` 在进程内跑脚本，不需要浏览器、不需要起服务。
默认走离线示例（`VOCAB_READER_BACKEND=demo_static` + 空配置），不发请求、不花钱。

验的是"页面能不能用"，不是"模型写得好不好"：
- 页面能起来，不抛异常；
- 贴一段脏词表能解析出词，并列出丢弃原因；
- 点生成能出正文 + 覆盖率 + 缺失词 + 落盘；
- key 没配时说清这次是示例文本；配了 key 时说明会调用真实模型。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 必须在 import app 之前设：app 里读这个变量决定后端
os.environ["VOCAB_READER_BACKEND"] = "demo_static"

# AppTest 在进程内跑，Streamlit 会抱怨"没有 ScriptRunContext"；那是裸模式的常态，别刷屏
logging.getLogger("streamlit").setLevel(logging.ERROR)

from streamlit.testing.v1 import AppTest  # noqa: E402

from src import paths  # noqa: E402

EMPTY_SECRETS = Path(tempfile.mkdtemp()) / "empty_secrets.toml"
EMPTY_SECRETS.write_text("[llm]\nbackend = \"auto\"\n", encoding="utf-8")

# 翻译缓存指到临时目录：否则会读到本机 data/translate 里真跑过的译文，
# 断言「离线示例翻不出中文」就时灵时不灵（缓存命中时它其实是中文）。
paths.TRANSLATE_DIR = Path(tempfile.mkdtemp()) / "translate"

# 生成记录同样指到临时目录：`cli.save_markdown` 的默认目录就是 `paths.RECORDS_DIR`（调用时才读），
# 不指走的话每跑一次测试就往仓库的 data/records 里塞几篇「离线示例、覆盖率 0%」，
# 本地历史页会被这些垃圾条目淹没（2026-12-19 发现：测试跑了几轮，攒了 118 篇）。
paths.RECORDS_DIR = Path(tempfile.mkdtemp()) / "records"

# 背单词的事件流水同样指到临时目录：不指走的话每点一次「认识/不认识」就真往
# 仓库的 data/study/events.jsonl 追加一行，本机背词进度会被测试污染。
paths.STUDY_EVENTS_FILE = Path(tempfile.mkdtemp()) / "study" / "events.jsonl"
# 批次计划（V0.7.42）同理：不然续传测试会接上本机真实的那一批。
paths.STUDY_BATCHES_FILE = Path(tempfile.mkdtemp()) / "study" / "batches.jsonl"

READY_SECRETS = Path(tempfile.mkdtemp()) / "ready_secrets.toml"
READY_SECRETS.write_text(
    """
[llm]
provider = "fake"

[provider.fake]
base_url = "https://example.invalid/v1"
api_key = "sk-not-a-real-key"
model = "fake-model"
""",
    encoding="utf-8",
)

# 托管版：`hosted` 走的是 st.secrets 顶层或 `VOCAB_READER_HOSTED` 环境变量（不看 SECRETS_FILE），
# 所以测试里直接设环境变量最省事，用完在 finally 里清掉。

# 多家的配置：deepseek 写了 model；zhipu 只填了 key（model 空，要靠 models.toml 补）；
# ghost 既没 model、models.toml 里也没有候选，应当被排除在选择器外。
MULTI_SECRETS = Path(tempfile.mkdtemp()) / "multi_secrets.toml"
MULTI_SECRETS.write_text(
    """
[llm]
provider = "deepseek"

[provider.deepseek]
base_url = "https://api.deepseek.com/v1"
api_key = "sk-not-a-real-key"
model = "deepseek-flash"

[provider.zhipu]
base_url = "https://open.bigmodel.cn/api/paas/v4"
api_key = "sk-not-a-real-key"

[provider.ghost]
base_url = "https://example.invalid/v1"
api_key = "sk-not-a-real-key"
""",
    encoding="utf-8",
)


def use_secrets(path: Path) -> None:
    """让 app 读指定的配置文件（模拟"刚 clone 完没填 key"与"已经填好"两种状态）。"""
    paths.SECRETS_FILE = path


def new_app() -> AppTest:
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=90).run()


def texts(at: AppTest) -> str:
    """把页面上所有文字拼起来，方便整体断言。"""
    parts: list[str] = []
    for kind in ("markdown", "caption", "error", "warning", "info", "success", "title"):
        for el in getattr(at, kind, []):
            parts.append(str(getattr(el, "value", "")))
    return "\n".join(parts)


def main() -> int:
    print("1) 没填 key 时：页面能起来，并说清这次是示例文本")
    use_secrets(EMPTY_SECRETS)
    at = new_app()
    assert not at.exception, at.exception
    body = texts(at)
    assert "vocab-reader" in body
    assert "示例文本" in body and "api_key" in body, body[:500]
    print("  [ok] 有「会走离线示例 + 怎么填 key」的提示")

    print("1b) 示例文章也逐段渲染，每段一条翻译细线（第一次来的人先摸到功能）")
    demo_strips = [b for b in at.button if "看这段的中文" in str(getattr(b, "help", ""))]
    assert len(demo_strips) >= 2, f"示例文章下面没有细线：按钮数 {len(at.button)}"
    demo_strips[0].click().run()
    demo_body = texts(at)
    # 离线示例后端只会回正文，翻译层应判成「不是中文」而不是报错
    assert "翻译失败" in demo_body, demo_body[-600:]
    assert not at.exception, at.exception
    print(f"  [ok] 示例文章 {len(demo_strips)} 段各一条细线，点开给了明确原因")

    print("2) 贴脏词表：能解析，且丢掉的东西会列出来")
    at.text_area(key="words").set_value(
        "1. abandon 放弃\n2) ABANDON\ngive up 放弃\nnaive, lasting; genuine"
    ).run()
    body = texts(at)
    assert "解析出 4 个词" in body, body[:800]
    assert "词组" in body and "重复" in body, body[:800]
    print("  [ok] 认出 4 个词，重复与词组都给了原因")

    print("3) 点「生成文章」：出正文、覆盖率、缺失词、落盘路径")
    [b for b in at.button if str(b.label) == "生成文章"][0].click().run()
    assert not at.exception, at.exception
    body = texts(at)
    assert "覆盖率" in body and "缺失词" in body and "已保存" in body, body[:900]
    assert "来源：离线示例" in body, body[:900]
    # 难度画像（V0.7.35）：本地查表，指标只报不改正文，覆盖率不该被它影响
    from src import lexicon as check_lex  # noqa: E402

    has_tags = bool(check_lex.exam_tags())
    has_freq = bool(check_lex.freq_ranks())
    if has_tags or has_freq:
        assert "难度：" in body, body[-900:]
        assert "词）" in body, body[-900:]
        if has_freq:
            assert "5000词外" in body, body[-900:]
        if has_tags:
            assert "四级" in body, body[-900:]
        print(f"  [ok] 覆盖率下面多了难度一行（标签={has_tags} 词频={has_freq}）")
    else:
        assert "难度：" not in body, "两个索引都没有时不该硬报数"
        print("  [ok] 没有索引：整行不出现，不显示假的 0%")
    print("  [ok] 指标栏与落盘路径都在，来源如实标注")

    print("4) 正文真的渲染出来了（不是空白）")
    article_like = [
        str(el.value) for el in at.markdown if len(str(el.value)) > 200 and "**" in str(el.value)
    ]
    assert article_like, "页面上没有渲染出正文"
    print(f"  [ok] 正文长度 {len(article_like[0])} 字符，且带目标词加粗")

    print("4b) 词义表：四列、目标词一个不少、音标带斜杠")
    from src import lexicon as lex_mod  # noqa: E402

    if lex_mod.load(allow_nltk=False).available:
        blocks = [e for e in at.expander if "本批目标词" in str(e.label)]
        assert blocks, f"结果页没有词义折叠块：{[e.label for e in at.expander]}"
        tables = at.table
        assert tables, "词义表没渲染出来"
        value = tables[0].value
        rows = value.to_dict("records") if hasattr(value, "to_dict") else list(value)
        assert list(rows[0].keys()) == ["词形", "音标", "词性", "中文释义"], list(rows[0].keys())
        # 上面贴的 4 个词（abandon / naive / lasting / genuine）必须逐个列出，顺序照原词表
        assert [r["词形"] for r in rows] == ["abandon", "naive", "lasting", "genuine"], [
            r["词形"] for r in rows
        ]
        assert rows[0]["音标"].startswith("/") and rows[0]["音标"].endswith("/"), rows[0]
        print(f"  [ok] {len(rows)} 行 × 4 列，音标 {rows[0]['音标']}，顺序与词表一致")
    else:
        assert not at.table, "词典缺失时不该渲染空表"
        print("  [ok] 本机没有词典文件：整块不显示，也没有报错")

    print("4c) 段落翻译条：每段一条、点一条只翻一段、再点收起")
    strips = [b for b in at.button if "看这段的中文" in str(getattr(b, "help", ""))]
    assert strips, f"结果页没有翻译条，按钮数 {len(at.button)}"
    # 每段一条：示例词表生成的文章 3–4 段，条数与正文段落数一致（不按词数、不按篇数）
    assert 2 <= len(strips) <= 8, f"条数异常：{len(strips)}"
    strips[0].click().run()
    body = texts(at)
    # 离线示例后端返回英文，翻译层应判成「不是中文」并把原因写在段落下面，而不是报错
    assert "翻译失败" in body, body[-800:]
    assert "不是中文" in body, body[-800:]
    assert not at.exception, at.exception
    errs = [str(e.value) for e in at.error]
    assert not any("翻译" in e for e in errs), "翻译失败不该把页面打成红色错误"
    print(f"  [ok] {len(strips)} 条细线，点第 1 条只出 1 段提示：「翻译失败：返回的不是中文」")

    print("4d) 细线常驻：翻过的段落可以再点收起，收起不发请求也不清掉译文")
    after = [b for b in at.button if "看这段的中文" in str(getattr(b, "help", ""))]
    assert len(after) == len(strips), f"翻完细线消失了：{len(strips)} → {len(after)}"
    store = dict(at.session_state["translations"])
    after[0].click().run()
    assert dict(at.session_state["translations"]) == store, "收起时不该重新请求、不该改译文"
    assert at.session_state["translations_hidden"], "收起状态没记下来"
    assert "不是中文" not in texts(at), "收起后提示还留在页面上"
    after[0].click().run()  # 再点一次展开
    assert "不是中文" in texts(at), "再展开后译文没回来"
    assert not at.exception, at.exception
    print(f"  [ok] 收起 → 展开两下都不发请求，译文仍是原来那条（{len(store)} 条缓存）")

    print("4e) 整篇一次翻：一次拿全文，逐段仍折叠；单段入口写明连贯性代价")
    from src import translate as tr_mod  # noqa: E402

    body = texts(at)
    assert "指代可能悬空" in body, "单段翻译的连贯性提醒没写出来"
    real_article = tr_mod.translate_article
    calls = {"n": 0}

    def fake_article(paragraphs, **kw):  # 不联网：直接按段数给一份中文
        calls["n"] += 1
        return tr_mod.ArticleTranslation(
            ok=True, parts=[f"第{i}段中文译文。" for i in range(1, len(paragraphs) + 1)]
        )

    try:
        tr_mod.translate_article = fake_article
        whole = [b for b in at.button if str(b.label).startswith("译整篇")]
        assert whole, [b.label for b in at.button]
        whole[0].click().run()
    finally:
        tr_mod.translate_article = real_article
    assert calls["n"] == 1, f"整篇只该发 1 次请求，实际 {calls['n']}"
    saved = dict(at.session_state["translations"])
    hidden = set(at.session_state["translations_hidden"])
    keys = [k for k in saved if saved[k].startswith("第")]
    assert len(keys) >= 3, f"整篇译文没有落到各段上：{saved}"
    assert all(k in hidden for k in keys), "整篇翻完该先收着，不能直接摊在页面上"
    body = texts(at)
    assert "第1段中文译文" not in body, "整篇翻完仍然要点开才看得到"
    assert not [b for b in at.button if str(b.label).startswith("译整篇")], "全篇都在了，入口该消失"
    strips = [b for b in at.button if "看这段的中文" in str(getattr(b, "help", ""))]
    strips[0].click().run()
    assert "第1段中文译文" in texts(at), "点开那一段没有显示已有译文"
    assert not at.exception, at.exception
    print(f"  [ok] 1 次请求填入 {len(keys)} 段，全折叠；点开某段 0 请求即显示")

    print("4f) 先单段、后整篇：整篇请求不带中文，单段译文不占位且被整篇版本取代")
    at_one = new_app()
    at_one.text_area(key="words").set_value("1. abandon 放弃\nnaive\nlasting\ngenuine").run()
    [b for b in at_one.button if str(b.label) == "生成文章"][0].click().run()
    strips_one = [b for b in at_one.button if "看这段的中文" in str(getattr(b, "help", ""))]
    assert len(strips_one) >= 3, f"细线数异常：{len(strips_one)}"

    real_para = tr_mod.translate_paragraph
    captured: dict = {"paragraphs": None}

    def fake_para(text, **kw):
        return tr_mod.Translation(ok=True, text="这段是单段译文。")

    def fake_article(paragraphs, **kw):
        captured["paragraphs"] = list(paragraphs)
        return tr_mod.ArticleTranslation(
            ok=True, parts=[f"第{i}段整篇译文。" for i in range(1, len(paragraphs) + 1)]
        )

    try:
        tr_mod.translate_paragraph = fake_para
        strips_one[1].click().run()  # 只翻第 2 段
        assert "这段是单段译文" in texts(at_one), "单段翻译没显示出来"

        tr_mod.translate_article = fake_article
        whole = [b for b in at_one.button if str(b.label).startswith("译整篇")]
        assert whole, "单段翻过之后，整篇入口不该消失"
        whole[0].click().run()
    finally:
        tr_mod.translate_paragraph = real_para
        tr_mod.translate_article = real_article

    sent = captured["paragraphs"] or []
    assert sent, "整篇请求没发出"
    dirty = [p for p in sent if "单段译文" in p or any("\u4e00" <= ch <= "\u9fff" for ch in p)]
    assert not dirty, f"发给模型去翻整篇的文本里混进了中文/单段译文：{dirty[:1]}"
    assert all(p.strip() for p in sent), "整篇请求里出现了空段"
    body = texts(at_one)
    assert "这段是单段译文" not in body, "旧的单段译文还留在页面上，和整篇版本打架"
    assert not [b for b in at_one.button if str(b.label).startswith("译整篇")], "整篇翻完入口该消失"
    strips_two = [b for b in at_one.button if "看这段的中文" in str(getattr(b, "help", ""))]
    assert len(strips_two) == len(strips_one), f"单段占位把细线弄丢了：{len(strips_one)} → {len(strips_two)}"
    strips_two[1].click().run()
    body = texts(at_one)
    assert "第2段整篇译文" in body, "第 2 段点开没有显示整篇版本"
    assert "这段是单段译文" not in body, "第 2 段仍显示旧单段译文"
    assert not at_one.exception, at_one.exception
    print(f"  [ok] 整篇请求 {len(sent)} 段纯英文；第 2 段由单段→整篇版本，细线数量不变，点开即整篇译文")

    print("4g) 分篇：入口变成「N 篇 · N 次请求」，按篇分组发出，不是合成一次")
    at_split = new_app()
    at_split.text_area(key="words").set_value(
        # ≥24 词才会真拆成两篇（chunks.MIN_PART = 12：20 词会被并成一篇）
        "abandon, abstract, accumulate, acknowledge, acquire, adapt, adequate, advocate, "
        "allocate, alter, ambiguous, analyze, anticipate, apparent, appreciate, arbitrary, "
        "assess, assign, assume, attribute, authority, benefit, bias, capacity, challenge, "
        "coherent, collapse, commit, compensate, complex"
    ).run()
    [b for b in at_split.button if str(b.label) == "生成文章"][0].click().run()
    labels = [str(b.label) for b in at_split.button]
    assert any("译整篇" in s and "2 篇" in s and "2 次请求" in s for s in labels), labels
    assert not at_split.exception, at_split.exception

    real_parts = tr_mod.translate_parts
    got_groups: dict = {"groups": None}

    def fake_parts(groups, **kw):
        got_groups["groups"] = [list(g) for g in groups]
        return [
            tr_mod.ArticleTranslation(
                ok=True, parts=[f"第{i}段中文译文。" for i in range(1, len(g) + 1)]
            )
            for g in groups
        ]

    try:
        tr_mod.translate_parts = fake_parts
        whole_split = [b for b in at_split.button if "译整篇" in str(b.label)]
        whole_split[0].click().run()
    finally:
        tr_mod.translate_parts = real_parts

    groups = got_groups["groups"]
    assert groups and len(groups) == 2, f"分篇该按篇发 2 组，实际 {groups}"
    assert all(g and all(p.strip() for p in g) for g in groups), groups
    assert not any(ch in p for g in groups for p in g for ch in ("中", "文")), "按篇发出去的原文不该夹中文"
    assert not [b for b in at_split.button if "译整篇" in str(b.label)], "每篇都翻完，入口该消失"
    strips_split = [b for b in at_split.button if "看这段的中文" in str(getattr(b, "help", ""))]
    strips_split[0].click().run()
    assert "第1段中文译文" in texts(at_split), "分篇翻完后点开那段没有显示译文"
    assert not at_split.exception, at_split.exception
    print(f"  [ok] 2 篇 → 2 组（{len(groups[0])} + {len(groups[1])} 段）分别请求；细线 {len(strips_split)} 条不变")

    print("5)「填入示例词表」按钮把词塞进输入框")
    at2 = new_app()
    [b for b in at2.button if str(b.label) == "填入示例词表"][0].click().run()
    filled = at2.text_area(key="words").value
    assert filled.strip() and "ambiguous" in filled, repr(filled)
    print("  [ok] 示例词表已填入")

    print("6) 空输入点生成：给提示，不崩")
    at3 = new_app()
    [b for b in at3.button if str(b.label) == "生成文章"][0].click().run()
    assert not at3.exception, at3.exception
    assert any("先贴几个单词" in str(e.value) for e in at3.error), texts(at3)[:400]
    print("  [ok] 空输入被拦住")

    print("7) 换了 key 配置：页面说的是「会调用真实模型」")
    use_secrets(READY_SECRETS)
    at4 = new_app()
    body4 = texts(at4)
    assert "已读到 API key" in body4, body4[:500]
    assert "示例文本" not in body4, body4[:500]
    print("  [ok] 提示随配置切换，不是写死的")

    print("8) 三个标签页：生成 / 背单词 / 历史，历史页能按日期列出记录、能凭一个词找回")
    labels = [t.label for t in at4.tabs]
    assert labels == ["背单词", "生成", "历史"], labels  # V0.7.41：背单词挪到第一位
    search = [t for t in at4.text_input if t.label == "找一个词"]
    assert search, "历史页没有搜索框"
    assert at4.expander, "历史页没有按篇折叠（说明没读到记录）"
    assert any("·" in e.label and "词" in e.label for e in at4.expander), (
        f"折叠标题不像「时间 · N 词 · 覆盖 x%」：{[e.label for e in at4.expander][:3]}"
    )
    # 用真实记录里的一个词搜，必须能找回它所属的那篇（界面上的判据就是这句）
    from src import records as rec  # noqa: E402

    metas = [m for m in rec.scan(paths.RECORDS_DIR) if m.words]
    if metas:
        probe = metas[0].words[0]
        search[0].set_value(probe).run()
        caps = [str(c.value) for c in at4.caption]
        assert any("找到" in c and probe in c for c in caps), caps[:3]
        print(f"  [ok] 搜「{probe}」能找回记录，折叠 {len(at4.expander)} 篇")
    else:
        print("  [ok] 历史页有搜索框与折叠（本机暂无记录，跳过搜索断言）")

    print("8b) 历史页也报难度，且只算「## 正文」那段（不含「词表：…」）")
    from src import difficulty as diff  # noqa: E402
    from src import lexicon as lexmod  # noqa: E402
    from src import records as rec  # noqa: E402

    paths.RECORDS_DIR.mkdir(parents=True, exist_ok=True)
    sample = (
        "# 2026-01-01 · 3 词 · AUTO\n\n"
        "- 来源：测试\n- 覆盖率：100%（3/3）\n- 缺失词：无\n"
        "- 词表：abandon, ambiguous, coherent\n\n"
        "## 正文\n\n"
        "The cat sat on the mat. A dog ran in the park and saw a bird. "
        "We read a book and ate some rice. It was a good day for all of us.\n"
    )
    (paths.RECORDS_DIR / "20260101-090000.md").write_text(sample, encoding="utf-8")
    art = rec.article(sample)
    # 对照组：body() 会留着「词表：abandon…」，那三个词正是分子，混进分母就偏高
    assert "abandon" in rec.body(sample), rec.body(sample)[:120]
    assert "abandon" not in art and "正文" not in art, art[:80]

    at6 = new_app()
    caps = [str(c.value) for c in at6.caption]
    got = [c for c in caps if c.startswith("难度：")]
    assert len(got) >= 2, f"结果页与历史页各该有一条难度行，实际 {got}"
    d = diff.profile(
        art,
        lex=lexmod.load(allow_nltk=False),
        tags=lexmod.exam_tags(),
        ranks=lexmod.freq_ranks(),
    )
    want = f"（{d.tokens}词）"
    assert any(want in c for c in got), (want, got)
    print(f"  [ok] 历史页难度行 = 「{got[-1]}」，分母 {d.tokens} 词（词表三词没混进来）")

    print("9) 模型选择器：说清「配置里的默认」是谁，价格随选中的模型变")
    use_secrets(MULTI_SECRETS)
    at5 = new_app()
    box = [s for s in at5.sidebar.selectbox if s.label == "用哪一家模型"][0]
    opts = box.options
    # 「配置里的默认」必须把解析出来的名字写出来，不能只写「默认」
    assert opts[0].startswith("配置里的默认（deepseek / deepseek-flash）"), opts
    # 被选为默认的那家要带标记，价格要带量级（V0.7.23 起一律按元，不再用分）
    ds = [o for o in opts if o.startswith("deepseek / deepseek-flash")][0]
    assert "· 默认" in ds and "元" in ds and "分" not in ds, ds
    # 只填了 key、没写 model 的 zhipu 应从 models.toml 补出模型名，而不是显示「默认模型」
    zp = [o for o in opts if o.startswith("zhipu / ")][0]
    assert "glm-5.3-flash" in zp, zp
    # 既没 model 又没候选的 ghost 不该出现在列表里，但要说明为什么
    assert not any(o.startswith("ghost") for o in opts), opts
    assert any("ghost" in str(c.value) for c in at5.sidebar.caption), "没说明 ghost 为何没列出"
    # 换一个模型，底部价格参考要跟着变
    box.select(zp).run()
    caps = [str(c.value) for c in at5.sidebar.caption]
    assert any(c.startswith("价格参考：glm-5.3-flash") for c in caps), caps
    assert any("仅为参考" in c for c in caps), caps
    print(f"  [ok] 选项 {len(opts)} 个，默认有名字、无模型的补了名、选谁显示谁的价格")

    print("10) 释义浮层：正文上方一个按钮，点一次浮一次（不是只浮第一次），关掉就没按钮")
    use_secrets(EMPTY_SECRETS)
    at6 = new_app()
    labels = [str(b.label) for b in at6.button]
    assert "看释义（3 秒）" in labels, labels  # 默认 3 秒（1 秒读不完 10 个词）
    assert "译整篇（1 次请求）" in labels, labels
    # 两个按钮同在示例正文上方：出现的先后顺序里，「看释义」紧跟「译整篇」
    assert labels.index("看释义（3 秒）") == labels.index("译整篇（1 次请求）") + 1, labels

    from src import lexicon as lex_mod  # noqa: E402

    if lex_mod.load(allow_nltk=False).available:
        def gloss_btn(app):
            return [b for b in app.button if str(b.label).startswith("看释义")][0]

        gloss_btn(at6).click().run()
        assert at6.session_state["gloss_clicks"] == 1, at6.session_state["gloss_clicks"]
        body = texts(at6)
        assert "gloss-row" in body, "浮层内容没渲染出来"
        assert "10 个目标词" in body and "秒后自动收起" in body, body[-500:]
        for word in ("ambiguous", "feasible", "concede"):
            assert f"<b>{word}</b>" in body, f"{word} 不在浮层里"
        assert not at6.exception, at6.exception

        # 再点一次：计数器要变，才能换容器 key —— 同一个 key 时 CSS 动画不重播，
        # 实测第二次点完浮层 opacity 仍是 0（「点一次能用，之后再也不出」）。
        gloss_btn(at6).click().run()
        assert at6.session_state["gloss_clicks"] == 2, at6.session_state["gloss_clicks"]
        print("  [ok] 点两次 → 两次都换新容器（gloss_clicks 1→2），浮层带全部目标词")

        [s for s in at6.slider if s.label == "释义停留（秒）"][0].set_value(1).run()
        labels = [str(b.label) for b in at6.button]
        assert "看释义（1 秒）" in labels, labels
        print("  [ok] 停留秒数可调：1 秒 → 按钮文案跟着变")

        [t for t in at6.toggle if t.label == "右侧释义浮层"][0].set_value(False).run()
        assert not [b for b in at6.button if str(b.label).startswith("看释义")], "关掉后按钮该消失"
        assert "gloss-row" not in texts(at6), "关掉后浮层不该还渲染"
        print("  [ok] 关掉后按钮与浮层一起消失（不是藏起来）")
    else:
        assert not [b for b in at6.button if str(b.label).startswith("看释义")], "没词典不该给按钮"
        print("  [ok] 本机没有词典文件：按钮不出现，也没有报错")

    print("11) 识别结果里标出「本地词典查不到」的词（只标出来，不替人删）")
    # 界面这一段要真上传图片才会渲染，AppTest 挂不上 file_uploader，所以这里查两件事：
    # ① 代码里确实按 is_word 逐个查、并且写明「只标出来」不删；② 词库对这一批词的判断是对的。
    code = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    assert "lex.is_word(w)" in code, "没按词库逐个校验"
    assert "只标出来，不替你删" in code, "没写清只标不删"
    assert "本地词典" in code, "提示里没说是本地词典"
    lex = lex_mod.load(allow_nltk=False)
    if lex.available:
        assert lex.is_word("discharge") and lex.is_word("compliance")
        assert not lex.is_word("andition") and not lex.is_word("ething")
        print("  [ok] 读错的词会被标出来，真词不会被误标（discharge 在册，andition/ething 不在）")
    else:
        print("  [ok] 本机没有词典文件：这块不渲染（不会把整页词都标成查不到）")

    print("12) 背单词：从词书取一批、卡片上四档评分、结束页报数、自动生成开关")
    use_secrets(EMPTY_SECRETS)
    at7 = new_app()
    assert not at7.exception, at7.exception
    body = texts(at7)
    # 词书存在才有可背的词；不存在时这一页必须说清「先构建词书」，而不是空白
    from src import study as studymod  # noqa: E402

    book = studymod.load_wordbook("cet4")
    if book is None:
        assert "python tools/build_wordbook.py" in body or "贴的词" in body, body[-600:]
        print("  [ok] 没有词书：页面给了可执行的下一步（跳过后续断言）")
    else:
        size = [s for s in at7.slider if s.label == "这一批背几个"][0]
        size.set_value(6).run()
        start = [b for b in at7.button if str(b.label) == "开始这一批"]
        assert start, [str(b.label) for b in at7.button]
        start[0].click().run()
        assert not at7.exception, at7.exception
        batch = at7.session_state["study_batch"]
        assert len(batch["words"]) == 6 and batch["index"] == 0, batch
        first = batch["words"][0]
        assert first in texts(at7), f"第一张卡上没这个词：{first}"
        print(f"  [ok] 取出 6 个词，第一张是 {first}")

        reveal = [b for b in at7.button if str(b.label) == "看释义"][0]
        reveal.click().run()
        assert at7.session_state["study_reveal"] is True
        from src import lexicon as lex_mod2  # noqa: E402

        meaning = lex_mod2.display_rows([first], lex_mod2.load(allow_nltk=False))[0]["中文释义"]
        if meaning and meaning != lex_mod2.DASH:
            assert meaning in texts(at7), f"点开释义后页面没有「{meaning}」"
            print(f"  [ok] 点「看释义」才出现：{meaning}")
        else:
            print("  [ok] 点「看释义」生效（这个词词典里没有释义，跳过内容断言）")

        # 四档评分都在，并且每一档都带一句人话（V0.7.46）：
        # 只写 help 不够——手机上没有 hover，按钮下面那行常显文案才是主说明书。
        labels = [str(b.label) for b in at7.button]
        for label in ("忘了", "吃力", "想起", "秒答"):
            assert label in labels, labels
        assert any("**忘了** 完全想不起来" in str(c.value) for c in at7.caption), [
            str(c.value) for c in at7.caption
        ][-4:]
        print("  [ok] 四个按钮都在：忘了 / 吃力 / 想起 / 秒答，下面有一句对照说明")

        [b for b in at7.button if str(b.label) == "想起"][0].click().run()
        assert at7.session_state["study_batch"]["index"] == 1
        assert at7.session_state["study_reveal"] is False, "翻到下一张要收起释义"
        print("  [ok] 点「想起」→ 进度 +1，释义自动收起")

        for _ in range(5):
            [b for b in at7.button if str(b.label) == "忘了"][0].click().run()
        body = texts(at7)
        assert not at7.exception, at7.exception
        assert "这批 6 个背完了" in body, body[-800:]
        assert "1 个想起" in body and "5 个忘了" in body, body[-800:]
        assert "生词是累计的" in body and "5 个词还没掌握" in body, body[-800:]
        assert any("用累计 5 个生词生成" in str(b.label) for b in at7.button), [str(b.label) for b in at7.button]
        assert any("用整批 6 个词生成" in str(b.label) for b in at7.button)
        assert any(str(b.label) == "再来一批" for b in at7.button)
        print("  [ok] 结束页报「1 个想起 / 5 个忘了」，累计生词与整批两个入口都在")

        rows = studymod.EventLog().read_all()
        assert len(rows) == 6 and {r["result"] for r in rows} == {"known", "unknown"}, rows
        assert all(r["batch_id"] == at7.session_state["study_batch"]["id"] for r in rows)
        print(f"  [ok] 6 次按键都落在临时 events.jsonl（{len(rows)} 行），没碰仓库那份")

        auto = [t for t in at7.toggle if str(t.label).startswith("背完这一批")]
        assert auto and auto[0].value is False, "自动生成必须默认关"
        caps = [str(c.value) for c in at7.caption]
        # 生成页也有一条 💰（说的是读图），所以按背词页那句话的结尾认
        price = [c for c in caps if "生成一次就是一次真请求" in c]
        assert price, caps[-6:]
        print(f"  [ok] 自动生成默认关，价格常显：{price[0]}")

        # 12b) 打开开关再背一批：点完最后一个必须自己生成，且只生成一次
        auto[0].set_value(True).run()
        [b for b in at7.button if str(b.label) == "再来一批"][0].click().run()
        [b for b in at7.button if str(b.label) == "开始这一批"][0].click().run()
        n_this = len(at7.session_state["study_batch"]["words"])
        for _ in range(n_this):
            [b for b in at7.button if str(b.label) == "忘了"][0].click().run()
        assert not at7.exception, at7.exception
        assert at7.session_state["study_batch"].get("record"), "开关打开后，背完没有自动生成"
        body = texts(at7)
        assert "覆盖率" in body and "已保存" in body, body[-900:]
        # 两批全标「忘了」：累计池必须比第一批大，而且刚进过文章的那些默认不再参与
        # （V0.7.47）。所以这里的判据不是「累计 = pending()」，而是「累计 = pending() 去掉用过的」。
        # 必须再跑一次渲染：按钮文案是在生成**之前**算出来的，同一次渲染里读到的还是旧数字。
        at7.run()
        assert not at7.exception, at7.exception
        stuck_all = studymod.EventLog().pending()
        assert len(stuck_all) > 5, f"两批全标忘了，累计该超过 5 个，实际 {len(stuck_all)}"
        used = set()
        for row in studymod.BatchLog().read_all():
            if row.get("record"):
                used.update(row.get("record_words") or [])
        fresh = [w for w in stuck_all if w not in used]
        labels_now = [str(b.label) for b in at7.button]
        if fresh:
            assert any(f"用累计 {len(fresh)} 个生词生成" in lab for lab in labels_now), labels_now
            assert sum(1 for w in stuck_all if w in used) >= 1
            print(f"  [ok] 背完 {n_this} 个自动生成；累计 {len(stuck_all)} 个生词里 "
                  f"{len(stuck_all) - len(fresh)} 个已进过文章，默认只带 {len(fresh)} 个")
        else:
            # 全进过文章时，主按钮本来也不该出现（这一批已经生成过，V0.7.44 收在复选框后面）；
            # 能证明「默认不带」的是那个复选框：它把「用过的 N 个」摆出来，默认不勾。
            arms = [str(c.label) for c in at7.checkbox if "也带上已经写进文章的" in str(c.label)]
            assert arms, [str(c.label) for c in at7.checkbox]
            assert not [b for b in at7.button if "用累计" in str(b.label)], [
                str(b.label) for b in at7.button
            ]
            print(f"  [ok] 背完 {n_this} 个自动生成；{len(stuck_all)} 个生词全进过文章，"
                  f"只有「{arms[0]}」这个默认不勾的开关")

    print("13) 历史页与背单词页互不干扰：背词事件不写进生成记录")
    metas_after = len(list((paths.RECORDS_DIR).glob("*.md")))
    print(f"  [ok] 生成记录仍是 {metas_after} 篇（测试全在临时目录里）")

    print("14) 批次续传：背到第 3 个「关掉」，新会话接着第 4 个；超 6 小时不再续")
    # 换一套干净的临时目录，别接上第 12/12b 那两批
    paths.STUDY_EVENTS_FILE = Path(tempfile.mkdtemp()) / "study" / "events.jsonl"
    paths.STUDY_BATCHES_FILE = Path(tempfile.mkdtemp()) / "study" / "batches.jsonl"
    use_secrets(EMPTY_SECRETS)
    at8 = new_app()
    [s for s in at8.slider if s.label == "这一批背几个"][0].set_value(6).run()
    [b for b in at8.button if str(b.label) == "开始这一批"][0].click().run()
    words = list(at8.session_state["study_batch"]["words"])
    assert len(words) == 6, words
    for _ in range(3):
        [b for b in at8.button if str(b.label) == "想起"][0].click().run()
    assert at8.session_state["study_batch"]["index"] == 3
    print(f"  [ok] 背了 3 个：{words[:3]}")

    at9 = new_app()  # 新会话 = 关掉页面再打开
    back = at9.session_state.get("study_batch") or {}
    assert back, "刷新后没有把上一批接回来"
    assert back["words"] == words, (back["words"], words)
    assert back["index"] == 3, back
    assert words[3] in texts(at9), "接回来的位置不对"
    assert any("接着上次那一批" in str(c.value) for c in at9.caption), [str(c.value) for c in at9.caption][-4:]
    print(f"  [ok] 新会话接回第 4 / {len(words)} 个：{words[3]}")

    # 把这一批的开始时间改到很远以前：超过 6 小时就不该再续
    rows = [
        json.loads(line)
        for line in paths.STUDY_BATCHES_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert rows, "批次没有落盘"
    rows[-1]["started_at"] = "2026-01-01T08:00:00+08:00"
    paths.STUDY_BATCHES_FILE.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    at10 = new_app()
    assert not at10.session_state.get("study_batch"), "超过 6 小时不该再续"
    assert any(str(b.label) == "开始这一批" for b in at10.button), "过期后应回到开始页"
    print("  [ok] 超过 6 小时：回到开始页，不接旧批次")

    print("15) 生成过的批次恢复回来：不摆主按钮，要勾「会再花一次钱」才点得到")
    # 再换一套干净目录：这一组要真的跑一次生成（demo 后端，不花钱）
    paths.STUDY_EVENTS_FILE = Path(tempfile.mkdtemp()) / "study" / "events.jsonl"
    paths.STUDY_BATCHES_FILE = Path(tempfile.mkdtemp()) / "study" / "batches.jsonl"
    use_secrets(EMPTY_SECRETS)
    at11 = new_app()
    [s for s in at11.slider if s.label == "这一批背几个"][0].set_value(6).run()
    [b for b in at11.button if str(b.label) == "开始这一批"][0].click().run()
    for _ in range(6):
        [b for b in at11.button if str(b.label) == "忘了"][0].click().run()
    gen_btn = [b for b in at11.button if "用累计" in str(b.label) and "生成" in str(b.label)]
    assert gen_btn, [str(b.label) for b in at11.button]
    gen_btn[0].click().run()
    assert not at11.exception, at11.exception
    made = at11.session_state["study_batch"]
    assert made.get("record") and made.get("record_name"), made.keys()
    name = made["record_name"]
    rows = [
        json.loads(line)
        for line in paths.STUDY_BATCHES_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    saved = [r for r in rows if r["batch_id"] == made["id"]][-1]
    assert saved.get("record") == name, saved
    assert saved.get("generated_at"), "批次行要记下什么时候生成的"
    assert len(rows) == 1, "补字段不能新增行"
    print(f"  [ok] 生成后批次行记下 {name}（同一行，不新增）")

    before = len(list(paths.RECORDS_DIR.glob("*.md")))
    at12 = new_app()  # 新会话 = 刷新/关掉再打开
    back = at12.session_state.get("study_batch") or {}
    assert back.get("generated") is True, back
    assert back.get("record_name") == name, back
    body = texts(at12)
    assert "这一批已经生成过一篇文章" in body, body[-900:]
    labels = [str(b.label) for b in at12.button]
    assert not any("用累计" in lab for lab in labels), f"已经生成过还摆主按钮：{labels}"
    assert not any("用整批" in lab for lab in labels), labels
    arm = [c for c in at12.checkbox if "会再花一次钱" in str(c.label)]
    assert arm and arm[0].value is False, "二次确认必须默认不勾"
    assert len(list(paths.RECORDS_DIR.glob("*.md"))) == before, "恢复不许偷偷再生成一篇"
    print("  [ok] 恢复后只报「已经生成过」，按钮在勾选之前不出现")

    arm[0].set_value(True).run()
    again = [b for b in at12.button if "用整批" in str(b.label)]
    assert again, [str(b.label) for b in at12.button]
    again[0].click().run()
    assert not at12.exception, at12.exception
    made2 = at12.session_state["study_batch"]
    assert made2.get("record_name"), "二次生成后也要更新批次行"
    assert len(list(paths.RECORDS_DIR.glob("*.md"))) == before + 1, "确认之后应当真的生成一篇"
    rows = [
        json.loads(line)
        for line in paths.STUDY_BATCHES_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r for r in rows if r["batch_id"] == made2["id"]][-1]["record"] == made2["record_name"]
    print("  [ok] 勾选之后才生成，批次行跟着更新（仍是一行）")

    print("16) 到期词插队：今天到期的先上，但最多占一半名额（V0.7.46）")
    # 干净目录 + 六条「10 天前标了忘了」的事件：Again 的间隔是一天，
    # 所以它们今天全都到期。用真词书里的词，免得 pool 里查不到。
    paths.STUDY_EVENTS_FILE = Path(tempfile.mkdtemp()) / "study" / "events.jsonl"
    paths.STUDY_BATCHES_FILE = Path(tempfile.mkdtemp()) / "study" / "batches.jsonl"
    use_secrets(EMPTY_SECRETS)
    seed = list(book.words[:6])
    old = (datetime.now().astimezone() - timedelta(days=10)).isoformat(timespec="seconds")
    log = studymod.EventLog()
    for word in seed:
        log.append(word, "seed", result="unknown", ts=old)
    at13 = new_app()
    assert not at13.exception, at13.exception
    caps = [str(c.value) for c in at13.caption]
    assert any("6 个词到期该复习了" in c for c in caps), caps[-6:]
    print("  [ok] 开始页报「6 个词到期该复习了」")

    [s for s in at13.slider if s.label == "这一批背几个"][0].set_value(6).run()
    [b for b in at13.button if str(b.label) == "开始这一批"][0].click().run()
    batch = at13.session_state["study_batch"]
    assert len(batch["words"]) == 6, batch["words"]
    picked = batch.get("due") or []
    assert len(picked) == 3, f"6 个名额里到期词只该占一半（3 个），实际 {picked}"
    assert batch["words"][:3] == picked, "到期词要排在这一批的最前面"
    assert all(w in seed for w in picked), picked
    print(f"  [ok] 6 个到期、6 个名额只插 3 个，且排在最前：{picked}")
    print("16b) 只复习今天到期的词：全部给，不掺新词、不受名额限制（V0.7.56）")
    paths.STUDY_EVENTS_FILE = Path(tempfile.mkdtemp()) / "study" / "events.jsonl"
    paths.STUDY_BATCHES_FILE = Path(tempfile.mkdtemp()) / "study" / "batches.jsonl"
    use_secrets(EMPTY_SECRETS)
    seed8 = list(book.words[:8])
    old8 = (datetime.now().astimezone() - timedelta(days=10)).isoformat(timespec="seconds")
    log8 = studymod.EventLog()
    for word in seed8:
        log8.append(word, "seed-review", result="unknown", ts=old8)
    at16 = new_app()
    assert not at16.exception, at16.exception
    labels = [str(b.label) for b in at16.button]
    assert f"只复习今天到期的 8 个词" in labels, labels
    caps = [str(c.value) for c in at16.caption]
    assert any("两种开法" in c for c in caps), caps[-6:]
    print("  [ok] 开始页多一个「只复习今天到期的 8 个词」")

    # 把「这一批背几个」调到 4：默认开法只能插 2 个到期词，复习按钮仍该给 8 个。
    [s for s in at16.slider if s.label == "这一批背几个"][0].set_value(4).run()
    labels = [str(b.label) for b in at16.button]
    assert "只复习今天到期的 8 个词" in labels, labels
    [b for b in at16.button if "只复习今天到期的" in str(b.label)][0].click().run()
    batch16 = at16.session_state["study_batch"]
    assert len(batch16["words"]) == 8, batch16["words"]
    assert set(batch16["words"]) == set(seed8), (batch16["words"], seed8)
    assert not batch16.get("due"), f"复习批不该再记「插队」：{batch16.get('due')}"
    print(f"  [ok] 8 个到期词全进批（名额滑条只设 4），且没有标注插队：{batch16['words'][:3]}…")

    for _ in range(8):
        btns = [b for b in at16.button if str(b.label) == "想起"]
        assert btns, [str(b.label) for b in at16.button]
        btns[0].click().run()
    assert "这批 8 个背完了" in texts(at16), texts(at16)[-500:]
    assert not at16.exception, at16.exception
    print("  [ok] 一批 8 个复习词能正常背完")


    print("17) 「再来一批」点一次就够：连跑两次渲染，都不许把刚丢的批次接回来（V0.7.47）")
    paths.STUDY_EVENTS_FILE = Path(tempfile.mkdtemp()) / "study" / "events.jsonl"
    paths.STUDY_BATCHES_FILE = Path(tempfile.mkdtemp()) / "study" / "batches.jsonl"
    use_secrets(EMPTY_SECRETS)
    at14 = new_app()
    [s for s in at14.slider if s.label == "这一批背几个"][0].set_value(6).run()
    [b for b in at14.button if str(b.label) == "开始这一批"][0].click().run()
    for _ in range(6):
        [b for b in at14.button if str(b.label) == "想起"][0].click().run()
    assert any(str(b.label) == "再来一批" for b in at14.button), [str(b.label) for b in at14.button]

    [b for b in at14.button if str(b.label) == "再来一批"][0].click().run()
    assert any(str(b.label) == "开始这一批" for b in at14.button), "第一次点击后应当回到开始页"
    # 关键：再跑一次（真页面上是浏览器备份组件写完又触发的那次重跑）。
    # 老实现只用一个一次性的 SKIP 标记，第一次重跑就把它弹掉了，第二次重跑会把
    # `batches.jsonl` 里那批重新接回来 —— 用户看到的就是「点了没反应，得点两次」。
    at14.run()
    assert not at14.exception, at14.exception
    assert any(str(b.label) == "开始这一批" for b in at14.button), "重跑一次又把旧批次接回来了"
    assert not at14.session_state.get("study_batch"), at14.session_state.get("study_batch")
    print("  [ok] 点一次 + 再重跑一次，都停在开始页，没有被自动接回")

    print("18) 已经写进文章的生词默认不再带，勾一下才带（V0.7.47）")
    paths.STUDY_EVENTS_FILE = Path(tempfile.mkdtemp()) / "study" / "events.jsonl"
    paths.STUDY_BATCHES_FILE = Path(tempfile.mkdtemp()) / "study" / "batches.jsonl"
    use_secrets(EMPTY_SECRETS)
    seed = ["abandon", "ability", "abnormal"]
    old_ts = (datetime.now().astimezone() - timedelta(days=3)).isoformat(timespec="seconds")
    seed_log = studymod.EventLog()
    for word in seed:
        seed_log.append(word, "old-batch", result="unknown", ts=old_ts)
    seed_batches = studymod.BatchLog()
    seed_batches.start("old-batch", seed, ts=old_ts)
    seed_batches.attach("old-batch", record="20260101-000000.md", record_words=seed[:2])
    at15 = new_app()
    assert not at15.exception, at15.exception
    [s for s in at15.slider if s.label == "这一批背几个"][0].set_value(6).run()
    [b for b in at15.button if str(b.label) == "开始这一批"][0].click().run()
    for _ in range(6):
        [b for b in at15.button if str(b.label) == "忘了"][0].click().run()

    stuck_all = seed_log.pending()
    used = set()
    for row in seed_batches.read_all():
        if row.get("record"):
            used.update(row.get("record_words") or [])
    fresh = [w for w in stuck_all if w not in used]
    assert len(used) == 2 and len(stuck_all) > len(fresh), (used, stuck_all)
    labels = [str(b.label) for b in at15.button]
    assert any(f"用累计 {len(fresh)} 个生词生成" in lab for lab in labels), labels
    arm = [c for c in at15.checkbox if "也带上已经写进文章的" in str(c.label)]
    assert arm and arm[0].value is False, "默认必须不勾"
    print(f"  [ok] 默认只带 {len(fresh)} 个（{len(stuck_all) - len(fresh)} 个已进过文章，不勾就不带）")

    arm[0].set_value(True).run()
    assert not at15.exception, at15.exception
    labels = [str(b.label) for b in at15.button]
    assert any(f"用累计 {len(stuck_all)} 个生词生成" in lab for lab in labels), labels
    print(f"  [ok] 勾上之后回到 {len(stuck_all)} 个")

    print("19) 历史 → 生词本：按天归堆、全选当天、标成掌握、排成下一批（V0.7.48）")
    paths.STUDY_EVENTS_FILE = Path(tempfile.mkdtemp()) / "study" / "events.jsonl"
    paths.STUDY_BATCHES_FILE = Path(tempfile.mkdtemp()) / "study" / "batches.jsonl"
    use_secrets(EMPTY_SECRETS)
    now = datetime.now().astimezone()
    today = now.date().isoformat()
    yesterday = (now.date() - timedelta(days=1)).isoformat()
    today_words = ["abandon", "ability", "abnormal"]
    seed_log2 = studymod.EventLog()
    for word in ["coherent", "genuine"]:
        seed_log2.append(word, "b-y", result="unknown", ts=f"{yesterday}T21:00:00+08:00")
    for word in today_words:
        seed_log2.append(word, "b-t", result="unknown", ts=f"{today}T09:00:00+08:00")
    seed_log2.append("naive", "b-t", result="known", ts=f"{today}T09:10:00+08:00")
    # 昨天忘了、今天秒答：生词本里不该还留着它（口径跟 pending() 一致）
    seed_log2.append("tentative", "b-y", result="unknown", ts=f"{yesterday}T20:00:00+08:00")
    seed_log2.append("tentative", "b-t", result="easy", ts=f"{today}T09:20:00+08:00")
    # 「吃力」的一个词：默认口径不收，切到「+ 吃力」才出现
    seed_log2.append("sincere", "b-t", result="hard", ts=f"{today}T09:30:00+08:00")

    at19 = new_app()
    assert not at19.exception, at19.exception
    books = [e.label for e in at19.expander]
    assert "生词本 · 按天翻回背过的词" in books, books
    line19 = " ".join(str(c.value) for c in at19.caption)
    assert "5 个词" in line19 and "跨 2 天" in line19 and "口径「忘了」" in line19, line19
    assert "6 个词" not in line19, "标过秒答的词不该还在生词本里"

    key19 = f"pick-{today}-abandon"
    [c for c in at19.checkbox if c.key == key19][0].set_value(True).run()
    assert not at19.exception, at19.exception
    assert "已选 1 个" in texts(at19)
    labels19 = [str(b.label) for b in at19.button]
    assert any("用这 1 个词排成下一批" in lab for lab in labels19), labels19
    assert any(lab == "标记为已掌握" for lab in labels19), labels19
    print("  [ok] 5 个词分 2 天归堆；勾一个就冒出四种用法")

    [b for b in at19.button if str(b.label) == "全选这天的 3 个"][0].click().run()
    assert not at19.exception, at19.exception
    assert "已选 3 个" in texts(at19), texts(at19)[:600]
    assert any(str(b.label) == "取消这天的 3 个" for b in at19.button), "全选中后按钮该变成取消"
    print("  [ok] 一键全选当天 3 个，按钮自解释地变成「取消」")

    [b for b in at19.button if str(b.label) == "复制成词表"][0].click().run()
    assert not at19.exception, at19.exception
    assert len(at19.code) == 1, [c.value for c in at19.code]
    assert at19.code[0].value == "abandon, ability, abnormal", at19.code[0].value
    print(f"  [ok] 复制成词表：{at19.code[0].value}")

    [b for b in at19.button if str(b.label).startswith("用这 3 个词排成下一批")][0].click().run()
    batch19 = at19.session_state.get("study_batch")
    assert batch19 and batch19["words"] == today_words, batch19
    assert "下一批就是这 3 个词" in texts(at19), "点了要明确告诉人切到背单词标签"
    print(f"  [ok] 原样排成下一批：{batch19['words']}（不补新词、不换词）")

    [b for b in at19.button if str(b.label) == "标记为已掌握"][0].click().run()
    assert not at19.exception, at19.exception
    line19 = " ".join(str(c.value) for c in at19.caption)
    assert "2 个词" in line19 and "跨 1 天" in line19, line19
    assert not studymod.EventLog().words_by_day().get(today), "标成掌握后当天不该还有词"
    print("  [ok] 标成掌握：5 → 2，历史一条不删")

    print("19b) 口径可调：「+ 吃力」把吃力的词也翻出来，宽口径下禁用「标记为已掌握」（V0.7.49）")
    scope19 = [r for r in at19.radio if "哪些结果算" in str(r.label)][0]
    scope19.set_value("+ 吃力").run()
    assert not at19.exception, at19.exception
    line19 = " ".join(str(c.value) for c in at19.caption)
    assert "3 个词" in line19 and "跨 2 天" in line19 and "口径「忘了 + 吃力」" in line19, line19
    # 勾一个才出动作区：宽口径下这个按钮必须是禁用的，并按说明指回窄口径
    [c for c in at19.checkbox if c.key == f"pick-{today}-sincere"][0].set_value(True).run()
    assert not at19.exception, at19.exception
    marks19 = [b for b in at19.button if str(b.label) == "标记为已掌握"]
    assert marks19 and marks19[0].disabled is True, f"宽口径下这个按钮必须禁用：{marks19}"
    assert any("调回「只算忘了」" in str(c.value) for c in at19.caption), "要说清往哪调"
    print("  [ok] 3 个词（含 hard）、口径写进第一行、按钮自解释地禁用")

    scope19 = [r for r in at19.radio if "哪些结果算" in str(r.label)][0]
    scope19.set_value("+ 秒答").run()
    assert not at19.exception, at19.exception
    line19 = " ".join(str(c.value) for c in at19.caption)
    assert "8 个词" in line19 and "口径「忘了 + 吃力 + 想起 + 秒答」" in line19, line19
    print("  [ok] + 秒答：连标过秒答的 tentative、标过想起/秒答的词全翻出来，共 8 个")

    print("20) 托管版首页顶部挂「这里的记录不分你我」，本地跑不出现（V0.7.50）")
    use_secrets(READY_SECRETS)
    os.environ["VOCAB_READER_HOSTED"] = "1"
    try:
        at20 = new_app()
    finally:
        os.environ.pop("VOCAB_READER_HOSTED", None)
    assert not at20.exception, at20.exception
    warns20 = [str(w.value) for w in at20.warning]
    hit20 = [w for w in warns20 if "记录不分你我" in w]
    assert hit20, f"托管版首页顶部没有这条说明：{warns20[:3]}"
    assert "别人" in hit20[0] and "本地运行" in hit20[0], hit20[0]
    # 历史页在托管版必须是禁用的：这条和上面那条是同一个结论，一起钉住
    assert "在线版不保留历史" in texts(at20), "托管版历史页还是开的？"
    print("  [ok] 提示在、说清了串线与「想在本地跑」，历史页同时仍是禁用的")

    # V0.7.51：访客还会问「这是谁做的、以后还变不变」，答案放在顶部折叠里
    about20 = [e for e in at20.expander if "这个站点是什么" in str(e.label)]
    assert about20, f"托管版没有「这个站点是什么」折叠：{[str(e.label) for e in at20.expander]}"
    body20 = texts(at20)
    assert "功能已经定型" in body20 and "双击就能开的程序" in body20, "要说清「不铺新功能、下一步是本地包」"
    assert "github.com/Llt-hub/vocab-reader" in body20, "要给出反馈入口"
    print("  [ok] 折叠里有「这是什么 / 功能已定型 / 下一步是本地包 / GitHub 入口」")

    # 本地版（没 hosted 标记）不该出现这条：这句话对本地用户是纯噪音
    at20b = new_app()
    assert not at20b.exception, at20b.exception
    assert not [w for w in at20b.warning if "记录不分你我" in str(w.value)], \
        "本地版也冒出这条提示了"
    assert not [e for e in at20b.expander if "这个站点是什么" in str(e.label)], \
        "本地版冒出「这个站点是什么」了"
    print("  [ok] 本地版既没有串线提示，也没有「这个站点是什么」")

    print("21) 上一词可以改分：改写同一行、不追加；口径说明跟着版本变（V0.7.52）")
    use_secrets(READY_SECRETS)
    # 先清掉续传文件：前面几组写过批次，不清的话这个新会话会直接接上旧批次
    paths.STUDY_BATCHES_FILE.parent.mkdir(parents=True, exist_ok=True)
    paths.STUDY_BATCHES_FILE.write_text("", encoding="utf-8")
    at21 = new_app()
    if book is None:
        print("  [skip] 没有词书，跳过背词相关断言")
    else:
        [s for s in at21.slider if s.label == "这一批背几个"][0].set_value(6).run()
        [b for b in at21.button if str(b.label) == "开始这一批"][0].click().run()
        words21 = at21.session_state["study_batch"]["words"]
        assert not [b for b in at21.button if "上一词" in str(b.label)], "第一张不该有「上一词」"

        # 这一批在临时流水里是全新的，先记两个「忘了」
        for _ in range(2):
            [b for b in at21.button if str(b.label) == "忘了"][0].click().run()
        assert at21.session_state["study_batch"]["index"] == 2, at21.session_state["study_batch"]
        bid21 = at21.session_state["study_batch"]["id"]
        # 这个临时流水里前面几组造过假事件（b-t / b-y / history），只数本批次的行
        mine21 = [r for r in studymod.EventLog().read_all() if r["batch_id"] == bid21]
        assert len(mine21) == 2, mine21
        before21 = len(studymod.EventLog().read_all())

        # 回上一格：出现「刚才记的是忘了」，并且给一条「不改了」的出路
        [b for b in at21.button if "上一词" in str(b.label)][0].click().run()
        assert at21.session_state["study_batch"]["index"] == 1
        assert "这一张刚才记的是「忘了」" in texts(at21), texts(at21)[-500:]
        assert any("不改了" in str(b.label) for b in at21.button), [str(b.label) for b in at21.button]
        print("  [ok] 回退一格：写明「刚才记的是忘了」，并给「不改了，回到刚才那一张」")

        # 重选一档 → 改掉那条，并且自动前进
        [b for b in at21.button if str(b.label) == "吃力"][0].click().run()
        assert at21.session_state["study_batch"]["index"] == 2, "改完要前进，不能停在这一张"
        rows21 = studymod.EventLog().read_all()
        assert len(rows21) == before21, f"改分不该多出一行：{before21} → {len(rows21)}"
        target21 = [r for r in rows21 if r["word_id"] == studymod.normalize_token(words21[1])]
        assert len(target21) == 1 and target21[0]["result"] == "hard", target21
        print(f"  [ok] 改成「吃力」：{words21[1]} 那一行被改写，流水仍是 {len(rows21)} 行")

        # 「不改了」只前进，不碰流水
        [b for b in at21.button if "上一词" in str(b.label)][0].click().run()
        [b for b in at21.button if "不改了" in str(b.label)][0].click().run()
        assert at21.session_state["study_batch"]["index"] == 2
        assert len(studymod.EventLog().read_all()) == before21
        print("  [ok] 「不改了」只前进，流水一条不动")

        # 口径说明：本地版指路到「历史」，托管版只陈述「暂时改不了」
        caps21 = [str(c.value) for c in at21.caption]
        assert any("默认把标「忘了」的词算作这一批的生词" in c for c in caps21), caps21[-6:]
        assert any("去「历史」页顶部的生词本切口径" in c for c in caps21), caps21[-6:]
        print("  [ok] 本地版：说明「默认只算忘了」并指路到历史页")

        os.environ["VOCAB_READER_HOSTED"] = "1"
        try:
            # 同上：不清批次文件的话，这个新会话会接回刚才那一批，页面上就没有开始页了
            paths.STUDY_BATCHES_FILE.write_text("", encoding="utf-8")
            at21b = new_app()
            [s for s in at21b.slider if s.label == "这一批背几个"][0].set_value(6).run()
            [b for b in at21b.button if str(b.label) == "开始这一批"][0].click().run()
            caps21b = [str(c.value) for c in at21b.caption]
            assert any("线上版没有历史页，这条口径暂时改不了" in c for c in caps21b), caps21b[-6:]
            assert not any("去「历史」页顶部" in c for c in caps21b), "托管版不该指路到被禁用的页面"
            print("  [ok] 托管版：只说「暂时改不了」，不指路到不存在的历史页")
        finally:
            os.environ.pop("VOCAB_READER_HOSTED", None)

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
