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

import logging
import os
import sys
import tempfile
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

    print("2) 贴脏词表：能解析，且丢掉的东西会列出来")
    at.text_area(key="words").set_value(
        "1. abandon 放弃\n2) ABANDON\ngive up 放弃\nnaive, lasting; genuine"
    ).run()
    body = texts(at)
    assert "解析出 4 个词" in body, body[:800]
    assert "词组" in body and "重复" in body, body[:800]
    print("  [ok] 认出 4 个词，重复与词组都给了原因")

    print("3) 点「生成文章」：出正文、覆盖率、缺失词、落盘路径")
    at.button[0].click().run()
    assert not at.exception, at.exception
    body = texts(at)
    assert "覆盖率" in body and "缺失词" in body and "已保存" in body, body[:900]
    assert "来源：离线示例" in body, body[:900]
    print("  [ok] 指标栏与落盘路径都在，来源如实标注")

    print("4) 正文真的渲染出来了（不是空白）")
    article_like = [
        str(el.value) for el in at.markdown if len(str(el.value)) > 200 and "**" in str(el.value)
    ]
    assert article_like, "页面上没有渲染出正文"
    print(f"  [ok] 正文长度 {len(article_like[0])} 字符，且带目标词加粗")

    print("5)「填入示例词表」按钮把词塞进输入框")
    at2 = new_app()
    at2.button[1].click().run()
    filled = at2.text_area(key="words").value
    assert filled.strip() and "ambiguous" in filled, repr(filled)
    print("  [ok] 示例词表已填入")

    print("6) 空输入点生成：给提示，不崩")
    at3 = new_app()
    at3.button[0].click().run()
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

    print("8) 两个标签页：生成 / 历史，历史页能列出已落盘的记录")
    labels = [t.label for t in at4.tabs]
    assert labels == ["生成", "历史"], labels
    assert at4.selectbox, "历史页没有下拉框（说明没读到记录）"
    print(f"  [ok] 标签页 {labels}，历史下拉框 {len(at4.selectbox)} 个")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
