"""从懒笔记资料站批量抓四六级「仔细阅读」真题正文，供难度标定用。

用法（仓库根目录）：

    .venv\\Scripts\\python.exe tools\\crawl_exam.py --level cet4 --n 10
    .venv\\Scripts\\python.exe tools\\crawl_exam.py --level cet6 --n 10

输出：`四六级数据参考\\crawl-raw.json`（逐篇段落数组 + 站点声明的词数/段数/CEFR）。
该目录已进 `.gitignore`——**真题原文有版权，不随仓库分发**；这个脚本只是「怎么把它抓下来」的记录，
clone 下来的人可以自己跑一遍，或者不跑（`tools/measure_exam.py` 缺文件时会打印提示正常退出）。

为什么不用截图 OCR：`mediakit-cli image image-ocr` 对英文印刷体**丢空格**
（`KatharineAbraham，aneconomicsprofessor`），词数统计直接失真；而站点文章页的
`div#para-1 … #para-n` 就是纯正文，读到的是逐段 `<p>` 的 innerText，句子完整、不截断。

站点结构（2026-12 核对）：

    /cet4/                      76 套整卷索引
    /cet4/paper/2025-12-1/      一套卷（卷面排版 + 各题型入口）
    /cet4/articles/2025-12-1/part3-section-c-2/
                                文章精读页 ← 正文在这里，div#para-N
    /cet4/articles/             442 条文章链接（含 213 篇 part*-section-c）

`part3-section-c` = 仔细阅读（四选一），四级 139 篇、六级 119 篇，2016–2026 全覆盖。

**选样口径**：每年只取一期、每期只取一篇。这样既不会让同一套卷的两篇文章凑数，
也不会只在最近几年取样——难度分布本来就该跨年份看。

注意：脚本用本机 Edge（`channel="msedge"`）。本机 Playwright 没有 chrome-headless-shell，
`p.chromium.launch()` 会直接失败。这个脚本不参与 CI，也不要放进测试套件。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "四六级数据参考"
DEFAULT_OUT = OUT_DIR / "crawl-raw.json"

BASE = "https://english-exam.lazynote.cn"
_SECTION_C = re.compile(r"/articles/\d{4}-\d{2}-\d+/part3-section-c")
_CJK_PAREN = re.compile(r"\s*\([^)]*[\u4e00-\u9fff][^)]*\)")
_PARA_PREFIX = re.compile(r"^P\d+\s*")
_DECL = re.compile(r"全文\s*(\d+)\s*词、\s*(\d+)\s*段")
_CEFR = re.compile(r"CEFR\s*难度\s*([A-C][12])")

# 在页面里取正文：只要 div#para-N 的文本，不碰解析区
_JS_PARAS = """
() => {
  const ps = Array.from(document.querySelectorAll('[id^="para-"]'))
    .map(e => (e.innerText || '').replace(/^P\\d+\\s*/, '').trim())
    .filter(Boolean);
  const t = document.body.innerText;
  const m = t.match(/全文\\s*(\\d+)\\s*词、\\s*(\\d+)\\s*段/);
  const c = t.match(/CEFR\\s*难度\\s*([A-C][12])/);
  const h1 = document.querySelector('h1');
  return {
    paras: ps,
    h1: h1 ? h1.innerText : document.title,
    words: m ? Number(m[1]) : null,
    decl: m ? Number(m[2]) : null,
    cefr: c ? c[1] : null,
  };
}
"""


def pick_one_per_year(urls: list[str], n: int) -> list[str]:
    """每年只留第一篇，再取前 n 个（页面按时间倒序，所以这是「从最近往回」）。"""
    out: list[str] = []
    seen: set[str] = set()
    for u in urls:
        m = re.search(r"/articles/(\d{4})-(\d{2})", u)
        if not m:
            continue
        key = f"{m.group(1)}-{m.group(2)}"
        if key in seen:
            continue
        seen.add(key)
        out.append(u)
        if len(out) >= n:
            break
    return out


def clean(text: str) -> str:
    return _CJK_PAREN.sub("", text).replace("\u00a0", " ").strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", choices=("cet4", "cet6"), default="cet4")
    ap.add_argument("--n", type=int, default=10, help="抓几篇（每年最多一篇）")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("需要 playwright：pip install playwright（本机用它抓取，不参与 CI）")
        return 1

    OUT_DIR.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()

        page.goto(f"{BASE}/{args.level}/articles/", wait_until="domcontentloaded")
        hrefs = page.eval_on_selector_all(
            "a[href*='/articles/']",
            "els => Array.from(new Set(els.map(e => e.href)))",
        )
        urls = [h for h in hrefs if _SECTION_C.search(h)]
        targets = pick_one_per_year(urls, args.n)
        print(f"{args.level}：找到 {len(urls)} 篇 section-c，按年份取 {len(targets)} 篇")

        rows: list[dict] = []
        for i, u in enumerate(targets, 1):
            page.goto(u, wait_until="domcontentloaded")
            got = page.evaluate(_JS_PARAS)
            rows.append(
                {
                    "url": u,
                    "h1": got["h1"],
                    "paras": [clean(x) for x in got["paras"]],
                    "words": got["words"],
                    "decl": got["decl"],
                    "cefr": got["cefr"],
                }
            )
            print(f"  {i:2d}. {u.split('/articles/')[1]:45s} 段={len(got['paras']):2d} 词={got['words']}")

        browser.close()

    # 已有文件时按 url 合并，重复抓同一篇不会产生两条
    merged: dict[str, dict] = {}
    if args.out.exists():
        for r in json.loads(args.out.read_text(encoding="utf-8")):
            merged[r["url"]] = r
    for r in rows:
        merged[r["url"]] = r
    args.out.write_text(json.dumps(list(merged.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入 {args.out}（共 {len(merged)} 篇）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
