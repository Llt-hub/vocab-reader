#!/usr/bin/env python3
"""一键启动：检查 Python → 建 .venv → 装依赖 → 起界面。

为什么有这个文件：一个不写代码的人把项目拿到本地，会卡在「虚拟环境」「pip install」
「用哪个 python」这三件事上，而这些事机器自己就能判断。把判断全收在这里，
启动入口就只剩「双击一个文件」。

三种用法（`启动.bat` / `start.sh` 都是调第一个）：
    python tools/bootstrap.py            起界面（需要 streamlit）
    python tools/bootstrap.py check      只体检，不改任何东西，退出码 0 表示能跑
    python tools/bootstrap.py cli --words "..."   只装 requests，把参数转给 src.cli

设计约束：
- 不做任何需要联网才能完成的判断：依赖装没装、venv 在不在，都本地查；
- 不打印任何密钥：只回答「填了没填」，不回答「填的是什么」；
- 装依赖失败时换下载源再试一次（国内直连 PyPI 经常卡住）；
- 已经在一个 venv 里运行时不再套一层，直接用当前解释器。
"""

from __future__ import annotations

import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = ROOT / ".venv"

MIN_VERSION = (3, 11)  # 用了标准库 tomllib，3.10 及以前没有
IS_WINDOWS = sys.platform == "win32"

# 先直连，失败再换国内镜像。顺序不能反：镜像可能缺少最新版本。
PIP_INDEXES = [None, "https://pypi.tuna.tsinghua.edu.cn/simple"]

CLI_DEPS = ["requests"]            # 命令行真正需要的全部
GUI_DEPS = ["requests", "streamlit"]  # 界面模式额外装 streamlit


def say(msg: str = "") -> None:
    print(msg, flush=True)


def in_venv() -> bool:
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


def venv_python() -> Path:
    """venv 里的解释器路径。Windows 在 Scripts，其余在 bin。"""
    return VENV_DIR / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def ok(flag: bool) -> str:
    return "✓" if flag else "✗"


def has_module(python: Path, module: str) -> bool:
    """在指定解释器里试 import。比解析 pip list 稳，也不用联网。"""
    result = subprocess.run(
        [str(python), "-c", f"import {module}"],
        capture_output=True,
        cwd=str(ROOT),
    )
    return result.returncode == 0


def ensure_venv() -> Path:
    """返回「该用哪个解释器装依赖」。已有就复用，没有就建一个。"""
    if in_venv():
        # 用户自己激活了一个 venv（PyCharm、conda、或手敲 activate），尊重它，别再套一层
        say(f"  已在虚拟环境里运行：{sys.prefix}")
        return Path(sys.executable)

    if venv_python().exists():
        say(f"  复用已有的 .venv：{VENV_DIR}")
        return venv_python()

    say("  第一次运行，正在建虚拟环境 .venv（几十秒，别关窗口）…")
    try:
        venv.EnvBuilder(with_pip=True, clear=False, upgrade_deps=False).create(str(VENV_DIR))
    except Exception as exc:  # noqa: BLE001 - 这里要的是一句人话，不是 traceback
        say(f"  建虚拟环境失败：{exc}")
        say("  可以在项目目录里手动执行：python -m venv .venv")
        raise SystemExit(1)
    return venv_python()


def install(python: Path, packages: list[str]) -> bool:
    """装依赖。直连失败就换镜像，两个都不行才认输。

    注意：用户自己的 pip 可能已经配了全局镜像（pip.ini / PIP_INDEX_URL），
    那种情况下第一条命令实际走的就是那个镜像，所以这里的措辞只说「正在安装」。
    """
    for index in PIP_INDEXES:
        cmd = [str(python), "-m", "pip", "install", "--disable-pip-version-check", *packages]
        if index:
            cmd += ["-i", index]
        say(f"  正在安装：{' '.join(packages)}（第一次会下载几十 MB，请稍等）")
        result = subprocess.run(cmd, cwd=str(ROOT))
        if result.returncode == 0:
            return True
        say("  这次没成功，换一个下载源再试一次…")
    return False


def missing(python: Path, packages: list[str]) -> list[str]:
    return [p for p in packages if not has_module(python, p)]


def secrets_state() -> tuple[bool, bool]:
    """(模板在不在, 有没有填过 key)。只判断填没填，绝不读出内容。"""
    example = ROOT / ".streamlit" / "secrets.example.toml"
    real = ROOT / ".streamlit" / "secrets.toml"
    filled = False
    if real.exists():
        for line in real.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or not stripped.startswith("api_key"):
                continue
            value = stripped.split("=", 1)[-1].strip().strip('"').strip("'")
            if value and not value.startswith("sk-..."):
                filled = True
                break
    return example.exists(), filled


def check(gui: bool) -> int:
    """体检：把「能不能跑」拆成四项，逐项给结论。不改任何东西。"""
    deps = GUI_DEPS if gui else CLI_DEPS
    say("vocab-reader 体检")
    say("")

    ver = sys.version_info
    ver_ok = ver[:2] >= MIN_VERSION
    say(f"[1/4] Python        {ver.major}.{ver.minor}.{ver.micro}  {ok(ver_ok)}")
    if not ver_ok:
        need = ".".join(map(str, MIN_VERSION))
        say(f"      需要 {need} 或更新（更老的版本没有标准库 tomllib）。")
        say("      去 https://www.python.org/downloads/ 装一个，装的时候勾上 Add to PATH。")

    python = venv_python() if venv_python().exists() else Path(sys.executable)
    venv_ok = venv_python().exists() or in_venv()
    say(f"[2/4] 虚拟环境      {'.venv 已就绪' if venv_ok else '还没建（首次启动会自动建）'}  {ok(venv_ok)}")

    lacking = missing(python, deps)
    say(f"[3/4] 依赖          {('都装好了' if not lacking else '缺 ' + '、'.join(lacking))}  {ok(not lacking)}")

    _, filled = secrets_state()
    say(f"[4/4] API key       {'已填，会调用真实模型' if filled else '没填，只能用离线示例'}  {ok(filled)}")
    say("")

    if ver_ok and not lacking:
        say("结论：能跑。" + ("（没填 key 也能先跑离线示例）" if not filled else ""))
        return 0
    say("结论：还差上面打了 ✗ 的项。直接运行 `python tools/bootstrap.py` 会自动补齐前两项。")
    return 1


def main(argv: list[str]) -> int:
    mode = argv[0] if argv and argv[0] in {"check", "cli", "gui"} else "gui"
    rest = argv[1:] if argv and argv[0] in {"check", "cli", "gui"} else argv
    gui = mode != "cli"

    if mode == "check":
        return check(gui=gui)

    ver = sys.version_info
    if ver[:2] < MIN_VERSION:
        need = ".".join(map(str, MIN_VERSION))
        say(f"这台机器上的 Python 是 {ver.major}.{ver.minor}，项目需要 {need} 或更新。")
        say("装好新版后重新启动一次即可（装的时候记得勾 Add python.exe to PATH）。")
        say("下载：https://www.python.org/downloads/")
        return 1

    say("vocab-reader 启动器")
    python = ensure_venv()

    lacking = missing(python, GUI_DEPS if gui else CLI_DEPS)
    if lacking:
        if not install(python, lacking):
            say("")
            say("依赖没装上。常见原因：没有网络、公司网络拦了 PyPI、或代理没配。")
            say("可以手动执行一次：")
            say(f'  "{python}" -m pip install {" ".join(lacking)}')
            say("装上后再运行本脚本。")
            return 1
    else:
        say("  依赖齐了，跳过安装")

    if not gui:
        cmd = [str(python), "-m", "src.cli", *rest]
        return subprocess.run(cmd, cwd=str(ROOT)).returncode

    say("")
    say("正在起界面。浏览器没自动打开就手动访问：http://localhost:8501")
    say("（这个窗口别关，关了服务就停。按 Ctrl+C 停止）")
    say("")
    cmd = [str(python), "-m", "streamlit", "run", str(ROOT / "app.py")]
    return subprocess.run(cmd, cwd=str(ROOT)).returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))