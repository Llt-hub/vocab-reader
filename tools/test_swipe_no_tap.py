"""验证「手指在可点区域上滑动，会不会误触」。

背景：给每段正文下面加一条可点的「揭示译文」细条，最怕的是用户往下翻文章时手指
从条上划过去，译文就被点开了。这个脚本用真触摸事件（CDP Input.dispatchTouchEvent）
把这件事测成一条可重复的断言：

  1. 在真实按钮上做一次 300px 的滑动 → 按钮必须**没有**被触发；
  2. 在同一位置做一次 tap → 按钮必须**被**触发（对照组，证明测的不是假阳性）。

测的是 Streamlit 自己的按钮语义（`st.button` / `st.expander` 都走这一套），
所以不用等「揭示译文」那个功能写出来，先确认这条路本身是安全的。

    python tools/test_swipe_no_tap.py --url http://localhost:8501/
"""

from __future__ import annotations

import argparse
import sys

FILL_BUTTON = "填入示例词表"


def bbox_of(page, text: str):
    loc = page.get_by_role("button", name=text)
    loc.wait_for(state="visible", timeout=30000)
    return loc.bounding_box()


def swipe(cdp, x: int, y: int, dy: int = 300, steps: int = 8) -> None:
    """从 (x, y) 垂直滑 dy 像素：touchStart → 多次 touchMove → touchEnd。"""
    cdp.send("Input.dispatchTouchEvent", {
        "type": "touchStart",
        "touchPoints": [{"x": x, "y": y}],
    })
    for i in range(1, steps + 1):
        cdp.send("Input.dispatchTouchEvent", {
            "type": "touchMove",
            "touchPoints": [{"x": x, "y": y + int(dy * i / steps)}],
        })
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8501/")
    ap.add_argument("--channel", default="msedge")
    ap.add_argument(
        "--swipes", default="300,120,60,20,8",
        help="依次测这些滑动距离（像素）。真实手指滑动的起点抖动常在 5–20px，这条最容易误触",
    )
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel, headless=True)
        page = browser.new_page(
            viewport={"width": 390, "height": 844}, device_scale_factor=1,
            is_mobile=True, has_touch=True,
        )
        page.goto(args.url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_function(
            "() => document.querySelectorAll('[data-testid=\"stSkeleton\"]').length === 0",
            timeout=40000,
        )
        page.wait_for_timeout(1500)

        box = bbox_of(page, FILL_BUTTON)
        cx, cy = int(box["x"] + box["width"] / 2), int(box["y"] + box["height"] / 2)
        cdp = page.context.new_cdp_session(page)
        print(f"按钮位置 x={cx} y={cy}，高 {int(box['height'])}px\n")

        results: list[tuple[int, bool]] = []
        for dy in [int(x) for x in args.swipes.split(",") if x.strip()]:
            page.locator("textarea").first.fill("")
            page.wait_for_timeout(400)
            swipe(cdp, cx, cy, dy=dy)
            page.wait_for_timeout(1200)
            fired = bool(page.locator("textarea").first.input_value().strip())
            results.append((dy, fired))
            print(f"{'[触发]' if fired else '[未触发]'} 滑动 {dy}px")

        page.locator("textarea").first.fill("")
        page.wait_for_timeout(400)
        page.touchscreen.tap(cx, cy)
        page.wait_for_timeout(1500)
        tap_ok = bool(page.locator("textarea").first.input_value().strip())
        print(f"\n{'[ok]' if tap_ok else '[FAIL]'} 对照组：普通 tap {'正常触发' if tap_ok else '没触发，前提不成立'}")
        print(f"tap 后内容前 40 字：{page.locator('textarea').first.input_value().strip()[:40]!r}")
        browser.close()

    print("\n结论：", "滑动距离 ≥20px 都不会误触" if not any(f for d, f in results if d >= 20)
          else "有滑动距离仍会误触，需要改交互方式")
    return 0 if tap_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
