# -*- coding: utf-8 -*-
"""V0.7.57 导出：Markdown→纯文本、词表→CSV。

只测两个纯函数，不碰界面与词库：
- `plain_text`：手机上打开 .txt 不该看到 `#` / `**` / 反引号，正文一个字都不能少；
- `words_csv`：CSV 必须能被 `csv.reader` 原样读回来（释义里有逗号、引号、换行都不许跑列）。

跑法：.venv\\Scripts\\python.exe tests\\step25_export.py
"""
from __future__ import annotations

import csv
import pathlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import export  # noqa: E402

SAMPLE = """# 2026-12-21 · 6 词 · AUTO

- 来源：词书
- 后端：qwen3.8-flash / qwen3.8-flash
- 覆盖率：83%（5/6）
- 缺失词：zeal
- 生成轮数：2
- 词表：naive, lasting, genuine, distant, casual, calculate

## 正文

On my first day in the library, I was **naive** enough to believe that a single
afternoon could teach me `how to read` a paper. I had calculated that two hours would be plenty.

### 第 2 篇 · 3 词 · 100%

The librarian offered a [casual suggestion](https://example.com), and it was genuine.

<!-- 这是注释，不该出现 -->

---

## 译文

第一天，我天真地以为一个下午就够了。
"""

print("1) Markdown → 纯文本")
out = export.plain_text(SAMPLE)
for bad in ["#", "**", "`", "<!--", "-->", "](", "## "]:
    assert bad not in out, f"标记没去干净：{bad!r}\n{out[:300]}"
assert "2026-12-21 · 6 词 · AUTO" in out, out[:200]
assert "正文" in out and "译文" in out
assert "第一天，我天真地以为一个下午就够了。" in out, "中文段落被吃掉"
assert "casual suggestion" in out, "链接该只留文字"
assert "https://example.com" not in out, "URL 不该留在正文里"
assert "On my first day in the library, I was naive enough" in out, "加粗词被改坏"
assert "how to read" in out, "行内代码该只留文字"
assert "\n\n\n" not in out, "连续空行没压掉"
assert out.endswith("\n") and not out.endswith("\n\n"), repr(out[-20:])
print(f"  [ok] 7 类标记全去掉，正文/译文一字不少（{len(out)} 字符）")

print("2) 真实记录文件也要能摊平")
files = sorted((ROOT / "examples").glob("*.md"))
assert files, "examples 下没有 md"
for path in files:
    text = export.plain_text(path.read_text(encoding="utf-8"))
    assert "#" not in text and "**" not in text, path.name
    assert "<!--" not in text, path.name
print(f"  [ok] {len(files)} 篇示例摊平后没有标记残留")

print("3) 空文档与只剩标记的文档")
assert export.plain_text("") == "\n", repr(export.plain_text(""))
assert export.plain_text("# 只有标题") == "只有标题\n", repr(export.plain_text("# 只有标题"))
assert export.plain_text("---\n") == "\n", repr(export.plain_text("---\n"))
print("  [ok] 空串 / 只有标题 / 只有分隔线都不抛错")

print("4) 词表 → CSV：能被 csv.reader 原样读回来")
words = ["abandon", "ability", "abnormal"]
rows = [
    {"词形": "abandon", "音标": "/əˈbændən/", "词性": "vt./n.", "中文释义": "放弃，遗弃"},
    {"词形": "ability", "音标": "/əˈbɪləti/", "词性": "n.", "中文释义": "能力，才能"},
    {"词形": "abnormal", "音标": "/æbˈnɔːml/", "词性": "adj.", "中文释义": "异常的, 反常的"},
]
text = export.words_csv(words, rows)
back = list(csv.reader(io.StringIO(text)))
assert back[0] == ["单词", "音标", "词性", "释义"], back[0]
assert len(back) == 4, back
assert [r[0] for r in back[1:]] == words, back
assert back[3][3] == "异常的, 反常的", f"释义里的逗号把列冲散了：{back[3]}"
assert "\r" not in text, "CSV 不该带 CR（WPS 与 Excel 都会当成换行）"
print(f"  [ok] 表头 + 3 行，含逗号的释义仍然占一格：{back[3]}")

print("5) 释义里出现引号、换行时也不跑列")
rows2 = [
    {"词形": "quote", "音标": "", "词性": "n.", "中文释义": '她说"好"\n第二行'},
    {"词形": "plain", "音标": "—", "词性": "adj.", "中文释义": "普通"},
]
back2 = list(csv.reader(io.StringIO(export.words_csv(["quote", "plain"], rows2))))
assert len(back2) == 3, back2
assert back2[1][3] == '她说"好"\n第二行', repr(back2[1][3])
assert back2[2][0] == "plain"
print("  [ok] 引号与换行都被正确转义，行数不变")

print("6) 缺字段与空词表")
sparse = export.words_csv(["lonely"], [{"词形": "lonely"}])
assert list(csv.reader(io.StringIO(sparse)))[1] == ["lonely", "", "", ""], sparse
empty = export.words_csv([], [])
assert list(csv.reader(io.StringIO(empty))) == [["单词", "音标", "词性", "释义"]], empty
print("  [ok] 缺字段补空串，空词表只出表头")

print("7) 三处出口都走 src/export_ui.py，且不许再指着已经拆掉的旧按钮名")
root = pathlib.Path(__file__).resolve().parent.parent
srcs = {
    "app.py": (root / "app.py").read_text(encoding="utf-8"),
    "src/export_ui.py": (root / "src" / "export_ui.py").read_text(encoding="utf-8"),
}
# 注释里留旧名字是允许的（那是「为什么改」的记录），只看真正的代码行
code = {
    name: "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    for name, text in srcs.items()
}
for name, text in code.items():
    for stale in ("下载这篇（Markdown）", "下载这篇（markdown）", "下载这一篇"):
        assert stale not in text, f"{name} 里还留着旧按钮名：{stale}"
ui = code["src/export_ui.py"]
assert '"下载 .txt"' in ui and '"下载 .md"' in ui, "export_ui 里得有这两个按钮"
assert '"下载词表（.txt）"' in ui and '"下载词表（.csv）"' in ui, "词表两个出口也该在 export_ui"
app = code["app.py"]
assert app.count("export_ui.article_downloads") >= 2, "结果页与历史页都该调 article_downloads"
assert "export_ui.words_downloads" in app, "生词本该调 words_downloads"
print("  [ok] 旧名清干净；三处出口都走 export_ui")

print("8) 译文跟在正文后面、隔 6 个空行；没翻就不多空行")
body = "第一段。\n\n第二段。\n"
assert export.with_translation(body, "") == "第一段。\n\n第二段。\n", "没译文必须原样返回"
assert export.with_translation(body, "   \n ") == "第一段。\n\n第二段。\n", "空白译文等于没译"
mixed = export.with_translation(body, "第一段中文。\n\n第二段中文。\n")
# 6 个空行 = 正文最后一行之后连续 7 个换行（末尾那个换行结束正文本身）
assert "\n" * 7 in mixed, repr(mixed)
assert mixed.split("\n" * 7)[0].rstrip("\n") == "第一段。\n\n第二段。"
assert mixed.rstrip("\n").endswith("第二段中文。"), repr(mixed)
assert "\n" * 8 not in mixed, "不能多空一行"
print(f"  [ok] 中间 {mixed.count(chr(10) * 7)} 处 6 空行间隔，译文在正文之后")
# plain_text 会把 3 个以上连续换行压成两个，所以必须先净化再拼译文
plain = export.plain_text("# 标题\n\n## WORDS\n\nbrisk\n\n## ARTICLE\n\n正文一。\n\n正文二。\n")
assert "\n" * 3 not in plain, repr(plain)
combined = export.with_translation(plain, "正文一。\n\n正文二。")
assert "\n" * 7 in combined and "\n" * 8 not in combined, repr(combined)
print("  [ok] plain_text 压缩空行之后再拼，6 个空行没被吃掉")

print("9) 译文是导出时取会话缓存，不是写进文章文件")
root = pathlib.Path(__file__).resolve().parent.parent
app = (root / "app.py").read_text(encoding="utf-8")
ui = (root / "src" / "export_ui.py").read_text(encoding="utf-8")
assert "def _translated_text(" in app, "app.py 该有 _translated_text"
assert "translate.cache_key(plain" in app, "取译文必须用与翻译时相同的 cache_key"
assert "startswith(\"翻译失败\")" in app, "失败占位不该写进下载文件"
assert "translation=_translated_text(" in app, "结果页该把译文交给 article_downloads"
assert "translation: str = \"\"" in ui, "article_downloads 该收 translation"
assert ui.count("export.with_translation(") == 2, "txt 与 md 都要带译文"
print("  [ok] 会话译文 → _translated_text → 两个下载出口")

print("\n全部通过")
