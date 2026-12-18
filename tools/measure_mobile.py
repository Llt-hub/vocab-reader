"""手机端布局的可测基线：在 390x844 的视口里量三个数，不靠眼睛。

为什么要有这个脚本：浏览器会自动缩放、会做文字自动放大，人眼判断「能不能读」没有判据。
这里用 Playwright 驱动系统自带的 Edge（`channel="msedge"`，不额外下载浏览器），
把视口固定成 iPhone 的逻辑尺寸，量出来的是 CSS px，能和改前/改后直接对比。

判据（判据来自 NEXT.md「手机端可读」三条）：
  1. 横向溢出 = 0
  2. 正文可用宽度 >= 视口宽 - 32（左右各留 16px），侧栏默认收起时才能达到
  3. 正文字号 >= 16px

用法：
    python tools/measure_mobile.py                     # 默认量本地 8501
    python tools/measure_mobile.py --url <url> --width 393 --height 852
    python tools/measure_mobile.py --shot data/mobile-before.png
"""

from __future__ import annotations

import argparse
import json
import sys

MEASURE_JS = r"""
() => {
  const W = window.innerWidth, D = document.documentElement;

  // 侧栏：新版 Streamlit 用 data-testid="stSidebar"，收起时宽度为 0 或 aria-expanded="false"
  const sb = document.querySelector('[data-testid="stSidebar"]');
  const sbRect = sb ? sb.getBoundingClientRect() : null;

  const main = document.querySelector('[data-testid="stMain"]') || document.querySelector('section.main');
  const mainRect = main ? main.getBoundingClientRect() : null;

  // 正文段落：取文字最长的那几段，量它们的实际宽度与字号
  const paras = [...document.querySelectorAll('p, li')]
    .map(e => {
      const r = e.getBoundingClientRect();
      const cs = getComputedStyle(e);
      return { w: r.width, left: r.left, right: r.right, fs: parseFloat(cs.fontSize), t: (e.innerText || '').trim() };
    })
    .filter(o => o.t.length >= 60 && o.w > 40);

  paras.sort((a, b) => b.t.length - a.t.length);
  const body = paras[0] || null;

  // 每行字符数是估算：拉丁字母平均字宽约 0.5em
  const charsPerLine = body ? Math.round(body.w / (body.fs * 0.5)) : null;

  // 页面里所有出现的字号，用来判断有没有哪处小于 16px
  const sizes = [...document.querySelectorAll('p, li, button, label, div[data-testid="stMarkdownContainer"]')]
    .map(e => parseFloat(getComputedStyle(e).fontSize))
    .filter(n => !Number.isNaN(n));

  // 控件字号：iOS 在聚焦 font-size < 16px 的输入框时会自动放大页面，这条最容易踩
  const ta = document.querySelector('textarea');
  const ctrls = [...document.querySelectorAll('textarea, input, select, button')].map(e => ({
    tag: e.tagName.toLowerCase(),
    testid: e.getAttribute('data-testid') || '',
    fs: parseFloat(getComputedStyle(e).fontSize),
    w: Math.round(e.getBoundingClientRect().width),
    t: (e.innerText || e.value || '').trim().slice(0, 18)
  }));

  // 小字号明细：谁拉低了整体（最多列 8 条，够定位就行）
  const small = [...document.querySelectorAll('p, li, button, label, div[data-testid="stMarkdownContainer"]')]
    .map(e => ({
      tag: e.tagName.toLowerCase(),
      testid: e.getAttribute('data-testid') || '',
      fs: parseFloat(getComputedStyle(e).fontSize),
      t: (e.innerText || '').trim().slice(0, 24)
    }))
    .filter(o => o.fs < 16 && o.t)
    .slice(0, 8);

  return {
    视口: { w: W, h: window.innerHeight },
    横向溢出: Math.max(0, D.scrollWidth - W),
    侧栏: sbRect ? { 宽度: Math.round(sbRect.width), 展开: sb.getAttribute('aria-expanded') } : null,
    主区宽度: mainRect ? Math.round(mainRect.width) : null,
    正文: body ? {
      宽度: Math.round(body.w),
      左留白: Math.round(body.left),
      右留白: Math.round(W - body.right),
      字号: body.fs,
      字符数: body.t.length,
      每行字符数估算: charsPerLine,
      开头: body.t.slice(0, 60)
    } : null,
    最小字号: sizes.length ? Math.min(...sizes) : null,
    小于16px的元素数: sizes.filter(n => n < 16).length,
    输入框字号: ta ? parseFloat(getComputedStyle(ta).fontSize) : null,
    控件: ctrls,
    小字号明细: small,
    段落数: paras.length
  };
}
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8501/")
    ap.add_argument("--width", type=int, default=390)
    ap.add_argument("--height", type=int, default=844)
    ap.add_argument("--wait", type=float, default=1.5, help="首屏渲染后再等几秒（等脚本执行完）")
    ap.add_argument("--shot", default="", help="截图保存路径（CSS px 1:1）")
    ap.add_argument("--channel", default="msedge", help="用哪个已安装的浏览器内核")
    ap.add_argument("--tab", default="", help="先切到哪个标签页再量，例如「历史」")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel, headless=True)
        page = browser.new_page(
            viewport={"width": args.width, "height": args.height},
            device_scale_factor=1,
            is_mobile=True,
            has_touch=True,
            user_agent=(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
            ),
        )
        page.goto(args.url, wait_until="domcontentloaded", timeout=60000)

        # 魔搭的 `<空间>.ms.show` 页本身只是一层壳，真正的 Streamlit 在它内部的 iframe 里；
        # 量壳子只会得到 0/null，所以要找出真正装着 stMain 的那个文档再量。
        target = page
        for _ in range(20):
            if page.query_selector('[data-testid="stMain"]'):
                target = page
                break
            found = [f for f in page.frames if f != page.main_frame and f.query_selector('[data-testid="stMain"]')]
            if found:
                target = found[0]
                break
            page.wait_for_timeout(1000)

        # Streamlit 先渲染骨架（灰块），再跑一遍脚本把正文塞进来。
        # 骨架还在时量出来的全是 0，所以等「骨架消失 + 出现一段长文本」再量。
        try:
            target.wait_for_selector('[data-testid="stMain"]', timeout=30000)
            target.wait_for_function(
                """() => document.querySelectorAll('[data-testid="stSkeleton"]').length === 0
                         && [...document.querySelectorAll('p')].some(e => (e.innerText || '').trim().length > 60)""",
                timeout=40000,
            )
        except Exception as exc:
            print(f"没等到正文渲染完（{type(exc).__name__}），量出来的数可能偏低", file=sys.stderr)
        page.wait_for_timeout(int(args.wait * 1000))

        # 量别的标签页（比如历史页）：点一下再等它渲染完，否则量到的是首屏
        if args.tab:
            tab = target.get_by_role("tab", name=args.tab)
            try:
                tab.first.click(timeout=15000)
            except Exception:
                target.locator(f'[data-baseweb="tab"]:has-text("{args.tab}")').first.click(timeout=15000)
            try:
                target.wait_for_function(
                    "() => document.querySelectorAll('[data-testid=\"stSkeleton\"]').length === 0",
                    timeout=30000,
                )
            except Exception:
                pass
            page.wait_for_timeout(int(args.wait * 1000))

        result = target.evaluate(MEASURE_JS)
        result["页面标题"] = page.title()

        if args.shot:
            page.screenshot(path=args.shot, full_page=True)
            result["截图"] = args.shot

        print(json.dumps(result, ensure_ascii=False, indent=2))
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
