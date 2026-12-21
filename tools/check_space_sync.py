# -*- coding: utf-8 -*-
"""推完 space 之后核对：远程 master 里是不是我推的那份。

为什么要这个脚本：2026-12-21 踩过一次——`push` 成功、部署 `Running`、首页也正常，
但魔搭的异步审查在 2 分钟后把 `app.py` 整份回滚到上一版，功能在线上等于没上线，
而本地 `git log` 看不见这件事（要 `fetch` 才会出现那条 `Administrator` 的提交）。

用法：
    python tools/check_space_sync.py export_ui          # 核对某个关键字在远程 app.py 里
    python tools/check_space_sync.py export_ui src/export_ui.py

判据：远程 `app.py` 里含关键字，且（若给了路径）该文件在远程存在；
同时看一眼远程最新的 3 条提交里有没有 `reverted` 字样。
"""
from __future__ import annotations

import re
import subprocess
import sys

GIT = r"D:\Git\bin\git.exe"
REPO = r"D:\JetBrains\PyCharm\Projects\vocab-reader"
REMOTE = "modelscope"
BRANCH = "master"


def git(*args: str) -> str:
    out = subprocess.run(
        [GIT, "-C", REPO, *args], capture_output=True, text=True, encoding="utf-8"
    )
    if out.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} 失败：{out.stderr[:300]}")
    return out.stdout


def main() -> int:
    keywords = sys.argv[1:2] or ["export_ui"]
    keyword = keywords[0]
    extra = sys.argv[2:]

    git("fetch", REMOTE)
    print("远程最近三条：")
    for line in git("log", "--oneline", "-3", f"{REMOTE}/{BRANCH}").splitlines():
        mark = "  ← 被回滚！" if "revert" in line.lower() else ""
        print("  " + line + mark)

    head = git("rev-parse", "--short", f"{REMOTE}/{BRANCH}").strip()
    app_src = git("show", f"{REMOTE}/{BRANCH}:app.py")
    hit = keyword in app_src
    print(f"\n远程 {head} 的 app.py 含「{keyword}」：{hit}")
    if not hit:
        print("！这次改动没进线上，先别部署——查 git log 里有没有 reverted 提交")

    bad = False
    for path in extra:
        try:
            git("cat-file", "-e", f"{REMOTE}/{BRANCH}:{path}")
            print(f"远程 {path}：存在")
        except SystemExit:
            print(f"远程 {path}：**缺失**")
            bad = True

    # 顺手看一眼远程 app.py 的字数，和本地差太多往往是回滚（旧版更短）
    local_len = len(open(f"{REPO}\\app.py", encoding="utf-8").read())
    print(f"本地 app.py {local_len} 字符 / 远程 {len(app_src)} 字符")
    return 0 if hit and not bad else 1


if __name__ == "__main__":
    sys.exit(main())
