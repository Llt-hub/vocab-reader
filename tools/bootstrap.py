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

import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = ROOT / ".venv"

MIN_VERSION = (3, 10)  # 标准库 tomllib 是 3.11 才有的；3.10 由 pip 装 tomli 顶上
IS_WINDOWS = sys.platform == "win32"

# 先直连，失败再换国内镜像。顺序不能反：镜像可能缺少最新版本。
PIP_INDEXES = [None, "https://pypi.tuna.tsinghua.edu.cn/simple"]

# 补 pip 时只认镜像：官方 get-pip.py 在境外，国内实测直接连不上。
WHEEL_INDEXES = [
    "https://pypi.tuna.tsinghua.edu.cn/simple/pip/",
    "https://mirrors.aliyun.com/pypi/simple/pip/",
    "https://pypi.org/simple/pip/",
]

CLI_DEPS = ["requests"]            # 命令行真正需要的全部
GUI_DEPS = ["requests", "streamlit"]  # 界面模式额外装 streamlit
TOMLI_DEP = "tomli"                # 只有 3.10 需要（3.11+ 用标准库 tomllib）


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
    # Debian/Ubuntu 把「建虚拟环境要用的 ensurepip」拆成独立包，默认不装。
    # 那种机器上不能用 with_pip=True，先建一个空壳，后面补 pip（不用管理员权限）。
    with_pip = has_module(Path(sys.executable), "ensurepip")
    try:
        venv.EnvBuilder(with_pip=with_pip, clear=False, upgrade_deps=False).create(str(VENV_DIR))
    except Exception as exc:  # noqa: BLE001 - 这里要的是一句人话，不是 traceback
        say(f"  建虚拟环境失败：{exc}")
        say("  可以在项目目录里手动执行：python -m venv .venv")
        raise SystemExit(1)
    if not with_pip:
        say("  这台系统没带 ensurepip（Ubuntu/Debian 的常见情况），先建空 venv，稍后自动补 pip")
    return venv_python()


def _pip_wheel_url(index_url: str) -> str | None:
    """从镜像的 simple 页面里挑一个最新的 pip wheel。

    pip 的 wheel 是版本无关的（py3-none-any），装到哪个解释器都一样；
    所以「先下 wheel，再用这个 wheel 当 pip 用」是不需要管理员权限的那条路。
    """
    with urllib.request.urlopen(index_url, timeout=20) as resp:
        html = resp.read().decode("utf-8", "replace")
    links = re.findall(r'href="([^"#]*?/pip-[^"#/]*?-py3-none-any\.whl)', html)
    if not links:
        return None

    def version_of(link: str) -> tuple[int, ...]:
        match = re.search(r"/pip-(\d+(?:\.\d+)*)-py3-none-any\.whl", link)
        return tuple(int(p) for p in match.group(1).split(".")) if match else (0,)

    best = max(links, key=version_of)
    return urllib.parse.urljoin(index_url, best)


def ensure_pip(python: Path) -> bool:
    """确保解释器里有 pip，全程不需要管理员权限。

    为什么要这一层：Ubuntu 22.04 干净装完既没有 pip，也没有 ensurepip，
    直接 `python -m venv` 会卡在 ensurepip 那步。让用户 sudo 装包对不懂命令行
    的人是道墙，所以这里自己补。两条路依次试：
      1. 官方 get-pip.py（境外网络顺畅时最快，国内常常连不上）；
      2. 从 PyPI 镜像下一个 pip wheel，直接把它当 pip 用（国内可用）。
    """
    if has_module(python, "pip"):
        return True

    say("  虚拟环境里没有 pip（Ubuntu/Debian 默认不带），正在补装…")
    if _pip_from_getpip(python) or _pip_from_wheel(python):
        return True

    say("  没能自动补上 pip。可以在终端里补两个系统包，然后重新启动：")
    say("    Ubuntu/Debian:  sudo apt install python3-venv python3-pip")
    return False


def _pip_from_getpip(python: Path) -> bool:
    """路线一：官方 get-pip.py。连不上就 10 秒放弃，不耽误后面换镜像。"""
    try:
        with urllib.request.urlopen("https://bootstrap.pypa.io/get-pip.py", timeout=10) as resp:
            payload = resp.read()
    except Exception:  # noqa: BLE001 - 连不上是常态，交给下一条路线
        return False

    script = Path(tempfile.gettempdir()) / "vr_get_pip.py"
    script.write_bytes(payload)
    result = subprocess.run(
        [str(python), str(script), "--no-warn-script-location"],
        cwd=str(ROOT),
    )
    script.unlink(missing_ok=True)
    return result.returncode == 0 and has_module(python, "pip")


def _pip_from_wheel(python: Path) -> bool:
    """路线二：从镜像抓 pip wheel，用 `python 某.whl/pip install` 自举。

    wheel 就是个 zip，`python xxx.whl/pip` 会执行包里的 pip/__main__.py，
    于是没装 pip 的解释器也能先把 pip 装进自己。
    """
    for index_url in WHEEL_INDEXES:
        try:
            wheel_url = _pip_wheel_url(index_url)
            if not wheel_url:
                continue
            say(f"  从镜像取 pip：{urllib.parse.urlsplit(wheel_url).netloc}")
            filename = urllib.parse.urlsplit(wheel_url).path.rsplit("/", 1)[-1]
            target = Path(tempfile.gettempdir()) / filename
            with urllib.request.urlopen(wheel_url, timeout=30) as resp:
                target.write_bytes(resp.read())
        except Exception:  # noqa: BLE001 - 换下一个镜像
            continue
        result = subprocess.run(
            [str(python), str(target / "pip"), "install", "--no-warn-script-location", str(target)],
            cwd=str(ROOT),
        )
        target.unlink(missing_ok=True)
        if result.returncode == 0 and has_module(python, "pip"):
            return True
    return False


def install(python: Path, packages: list[str]) -> bool:
    """装依赖。直连失败就换镜像，两个都不行才认输。

    注意：用户自己的 pip 可能已经配了全局镜像（pip.ini / PIP_INDEX_URL），
    那种情况下第一条命令实际走的就是那个镜像，所以这里的措辞只说「正在安装」。
    """
    if not ensure_pip(python):
        return False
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


def version_of(python: Path) -> tuple[int, int]:
    """问目标解释器自己是几版。

    必须问目标解释器而不是当前进程：3.10 上新建的 .venv 也是 3.10，
    但用户也可能在一个自己建的虚拟环境里跑本脚本，两者版本未必一样。
    """
    result = subprocess.run(
        [str(python), "-c", "import sys;print(sys.version_info[0], sys.version_info[1])"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    try:
        major, minor = result.stdout.split()
        return int(major), int(minor)
    except ValueError:
        return (0, 0)


def deps_for(python: Path, gui: bool) -> list[str]:
    """这个解释器需要装哪些包。3.10 没有标准库 tomllib，补一个 tomli。"""
    deps = list(GUI_DEPS if gui else CLI_DEPS)
    if version_of(python) < (3, 11):
        deps.append(TOMLI_DEP)
    return deps


def python_install_hint(need: str) -> list[str]:
    """去哪儿装 Python。三个系统的说法不一样，别让 Linux 用户去勾 Windows 的复选框。"""
    if IS_WINDOWS:
        return ["去 https://www.python.org/downloads/ 装一个，装的时候勾上 Add python.exe to PATH。"]
    if sys.platform == "darwin":
        return [f"macOS：brew install python@3.13，或去 https://www.python.org/downloads/ 下载 {need}+"]
    return [
        "Ubuntu/Debian：sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt install python3.11",
        f"或去 https://www.python.org/downloads/ 下载 {need}+ 的安装方式",
    ]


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
    say("vocab-reader 体检")
    say("")

    ver = sys.version_info
    ver_ok = ver[:2] >= MIN_VERSION
    say(f"[1/4] Python        {ver.major}.{ver.minor}.{ver.micro}  {ok(ver_ok)}")
    if not ver_ok:
        need = ".".join(map(str, MIN_VERSION))
        say(f"      需要 {need} 或更新。")
        for line in python_install_hint(need):
            say(f"      {line}")

    python = venv_python() if venv_python().exists() else Path(sys.executable)
    venv_ok = venv_python().exists() or in_venv()
    say(f"[2/4] 虚拟环境      {'.venv 已就绪' if venv_ok else '还没建（首次启动会自动建）'}  {ok(venv_ok)}")

    deps = deps_for(python, gui)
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
        for line in python_install_hint(need):
            say(line)
        return 1

    say("vocab-reader 启动器")
    python = ensure_venv()

    lacking = missing(python, deps_for(python, gui))
    if lacking:
        if not install(python, lacking):
            say("")
            say("依赖没装上，上面几行就是原因，别重复运行（结果一样）。")
            say("常见原因：没有网络、公司网络拦了 PyPI、这台机器缺 pip。")
            say("可以手动换镜像再试一次：")
            say(f'  "{python}" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \\')
            say(f'      {" ".join(lacking)}')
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