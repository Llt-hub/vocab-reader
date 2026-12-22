#!/usr/bin/env python3
"""一键启动：检查 Python → 建 .venv → 装依赖 → 起界面。

为什么有这个文件：一个不写代码的人把项目拿到本地，会卡在「虚拟环境」「pip install」
「用哪个 python」这三件事上，而这些事机器自己就能判断。把判断全收在这里，
启动入口就只剩「双击一个文件」。

三种用法（`启动.bat` / `start.sh` 都是调第一个）：
    python tools/bootstrap.py            起界面（需要 streamlit）
    python tools/bootstrap.py check      只体检，不改任何东西，退出码 0 表示能跑
    python tools/bootstrap.py cli --words "..."   不装任何第三方包，把参数转给 src.cli

设计约束：
- 不做任何需要联网才能完成的判断：依赖装没装、venv 在不在，都本地查；
- 不打印任何密钥：只回答「填了没填」，不回答「填的是什么」；
- 装依赖按「国内镜像 → 官方 PyPI」依次试，镜像之间互为备份；用户可用环境变量
  `VR_PIP_INDEX` 指定自己的源（公司内网、或某个镜像挂了想换一个）；
- 已经在一个 venv 里运行时不再套一层，直接用当前解释器。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = ROOT / ".venv"

MIN_VERSION = (3, 10)  # 标准库 tomllib 是 3.11 才有的；3.10 由 pip 装 tomli 顶上
IS_WINDOWS = sys.platform == "win32"

# 下载源：国内镜像优先，官方 PyPI 放最后兜底。
# 顺序依据（06 §2.12 实测）：直连 PyPI 在国内基本必败——files.pythonhosted.org 读超时 15 秒、
# pypi.org 20 秒只下了 99 KB，首跑白等约 40 秒；镜像实测 4.7 MB/s。
# 早先把「直连」放第一位是怕镜像缺少最新版本，但本项目只装 streamlit / tomli
# 这两个成熟包，这个担心不成立。前四个是镜像，任一个挂了会自动换下一个。
PIP_MIRRORS = [
    ("清华镜像", "https://pypi.tuna.tsinghua.edu.cn/simple"),
    ("阿里云镜像", "https://mirrors.aliyun.com/pypi/simple"),
    ("腾讯云镜像", "https://mirrors.cloud.tencent.com/pypi/simple"),
    ("中科大镜像", "https://pypi.mirrors.ustc.edu.cn/simple"),
]
PIP_OFFICIAL = ("官方 PyPI（境外）", None)
# 想用自己的源（公司内网镜像、或某个镜像挂了想换一个）就设这个环境变量：
#   Windows PowerShell:  $env:VR_PIP_INDEX = "https://你的镜像/simple"
#   macOS / Linux:       export VR_PIP_INDEX=https://你的镜像/simple
# 它会排在最前面试，失败后仍会继续走上面的镜像列表。
INDEX_ENV = "VR_PIP_INDEX"
# 每个源给 pip 多少耐心：单次连接/读取最多 10 秒、只重试 1 次。
# 不设的话 pip 默认 15 秒 × 5 次重试，四个源全挂要等五分钟，看着像死机。
PIP_TIMEOUT = "10"
PIP_RETRIES = "1"
# get-pip.py 是最后一道兜底：最多试两个源就收手，别让「兜底」自己变成五分钟的等待
GETPIP_ATTEMPTS = 2

# 补 pip 时只认镜像：官方 get-pip.py 在境外，国内实测直接连不上。
WHEEL_INDEXES = [
    "https://pypi.tuna.tsinghua.edu.cn/simple/pip/",
    "https://mirrors.aliyun.com/pypi/simple/pip/",
    "https://mirrors.cloud.tencent.com/pypi/simple/pip/",
    "https://pypi.mirrors.ustc.edu.cn/simple/pip/",
    "https://pypi.org/simple/pip/",
]

CLI_DEPS: list[str] = []           # 命令行一条 pip 都不用跑：HTTP 走标准库 urllib（06 §2.13）
GUI_DEPS = ["streamlit"]           # 界面模式才需要第三方包
TOMLI_DEP = "tomli"                # 只有 3.10 需要（3.11+ 用标准库 tomllib）


def say(msg: str = "") -> None:
    print(msg, flush=True)


def in_venv() -> bool:
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


def venv_python() -> Path:
    """venv 里的解释器路径。Windows 在 Scripts，其余在 bin。"""
    return VENV_DIR / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def bundled_python() -> Path | None:
    """便携包自带的解释器（V0.7.62）。有它就不再找系统 Python、不建 venv、不装依赖。

    判断只看「文件在不在」：便携包的结构由 `tools/make_portable.py` 生成，
    `runtime/python/python.exe` 存在就等于「解释器和依赖都已经带好」。
    坏掉的包不该在这里猜——`missing()` 会把缺的模块名字念出来。
    """
    name = "python.exe" if IS_WINDOWS else "bin/python3"
    candidate = ROOT / "runtime" / "python" / name
    return candidate if candidate.exists() else None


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
    import venv  # 只在这条路上需要：embeddable 解释器里本来就没有 venv 模块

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
    的人是道墙，所以这里自己补。两条路依次试，先后顺序由实测定（06 §2.12.1）：
      1. 从 PyPI 镜像下一个 pip wheel，直接把它当 pip 用——首跑 10 秒级；
      2. 官方 get-pip.py——脚本本身下得到，但它内部去 files.pythonhosted.org
         拉 pip/setuptools/wheel，国内是 15 秒读超时 × 5 次重试：一次实测把首跑
         从 30 秒拖成 335 秒，屏幕上只有一条 28.6 kB/s 的进度条。所以放最后。
    """
    if has_module(python, "pip"):
        return True

    say("  虚拟环境里没有 pip（Ubuntu/Debian 默认不带），正在补装…")
    if _pip_from_wheel(python) or _pip_from_getpip(python):
        return True

    say("  没能自动补上 pip。可以在终端里补两个系统包，然后重新启动：")
    say("    Ubuntu/Debian:  sudo apt install python3-venv python3-pip")
    return False


def _pip_from_getpip(python: Path) -> bool:
    """兜底路线：官方 get-pip.py，但强制走镜像、短超时、最多试两个源。

    光「下到脚本」不算成功：脚本执行时用的是 pip 自己的默认参数（15 秒超时 ×
    5 次重试）去 files.pythonhosted.org 拉包，国内会安静地卡上五分钟，屏幕上看
    起来像卡死。所以这里把 -i / --timeout / --retries 一并传进去——get-pip.py
    会把不认识的参数原样转给 pip install。
    """
    try:
        with urllib.request.urlopen("https://bootstrap.pypa.io/get-pip.py", timeout=10) as resp:
            payload = resp.read()
    except Exception:  # noqa: BLE001 - 连不上是常态，交给上一条路线
        return False

    script = Path(tempfile.gettempdir()) / "vr_get_pip.py"
    script.write_bytes(payload)
    indexes = pip_indexes()[:GETPIP_ATTEMPTS]
    try:
        for number, (label, index) in enumerate(indexes, 1):
            cmd = [
                str(python), str(script), "--no-warn-script-location",
                "--timeout", PIP_TIMEOUT, "--retries", PIP_RETRIES,
            ]
            if index:
                cmd += ["--index-url", index]
            say(f"  用官方脚本补 pip（第 {number}/{len(indexes)} 个源：{label}）")
            if subprocess.run(cmd, cwd=str(ROOT)).returncode == 0 and has_module(python, "pip"):
                return True
            say(f"  {label} 这次没成功…")
    finally:
        script.unlink(missing_ok=True)
    return False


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


def pip_indexes() -> list[tuple[str, str | None]]:
    """本次按顺序要试的下载源：(给人看的名字, index-url)。None 表示不加 -i（走官方）。

    VR_PIP_INDEX 指定的源排第一——用户既然写了，就说明他知道自己的网络该走哪个；
    它失败后不会直接认输，仍会继续试镜像列表，最后才是官方 PyPI。
    """
    plan: list[tuple[str, str | None]] = list(PIP_MIRRORS)
    custom = os.environ.get(INDEX_ENV, "").strip()
    if custom:
        plan.insert(0, ("你指定的源（VR_PIP_INDEX）", custom))
    plan.append(PIP_OFFICIAL)
    return plan


def install(python: Path, packages: list[str]) -> bool:
    """装依赖：镜像 → 镜像 → … → 官方 PyPI，任一个成功就停。

    两个细节是实测换来的（06 §2.12）：
    - 每个源都带 --timeout/--retries，别让 pip 默认的「15 秒 × 5 次」把四个源拖成五分钟；
    - 每次都把「第几个源、叫什么」打出来，用户看到进度就不会以为卡死。
    用户自己的 pip 若配了全局镜像（pip.ini / PIP_INDEX_URL），加了 -i 时以命令行为准；
    所以措辞只说「正在安装」，不断言实际走了哪个源。
    """
    if not packages:
        return True  # 3.11+ 的命令行模式没有任何第三方包，别让 pip 空跑一次再报「缺参数」
    if not ensure_pip(python):
        return False
    indexes = pip_indexes()
    for number, (label, index) in enumerate(indexes, 1):
        cmd = [
            str(python), "-m", "pip", "install",
            "--disable-pip-version-check",
            "--timeout", PIP_TIMEOUT, "--retries", PIP_RETRIES,
            *packages,
        ]
        if index:
            cmd += ["-i", index]
        say(
            f"  正在安装：{' '.join(packages)}"
            f"（第 {number}/{len(indexes)} 个源：{label}；第一次要下几十 MB，请稍等）"
        )
        result = subprocess.run(cmd, cwd=str(ROOT))
        if result.returncode == 0:
            return True
        say(f"  {label} 这次没成功，换下一个源…")
    return False


def install_failed_hint(python: Path, packages: list[str]) -> list[str]:
    """所有源都失败后要说的话：原因、怎么自己换源、以及还能找谁。

    写成一个函数是为了能离线测——真正的 main() 里会先建 venv，测试不想碰那些副作用。
    """
    first_mirror = PIP_MIRRORS[0][1]
    return [
        "依赖没装上，上面几行是每个源各自失败的原因，别重复运行（结果一样）。",
        "常见原因：没联网、公司或学校网络拦了 PyPI、需要代理。",
        "",
        "想换一个源再试（比如上面哪个镜像你也连不上），设一个环境变量后重新启动：",
        f'  Windows PowerShell：$env:{INDEX_ENV} = "https://你的镜像/simple"',
        f"  macOS / Linux：    export {INDEX_ENV}=https://你的镜像/simple",
        "  然后重新运行启动脚本；也可以在命令里直接指定：",
        f'  "{python}" -m pip install -i {first_mirror} {" ".join(packages)}',
        "",
        "不想自己查：把这一屏报错原样复制给豆包（或照 DEPLOY-WITH-AI.md 让它代装），",
        "让它替你把这一页跑完——它只动这个目录，不需要管理员权限。",
    ]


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

    bundled = bundled_python()
    if bundled is not None:
        python = bundled
        venv_ok = True
        say(f"[2/4] 运行环境      便携包自带 runtime\\python  {ok(True)}")
    else:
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

    bundled = bundled_python()
    if bundled is not None:
        # 便携包：解释器 + 依赖都在包里。**不联网、不建 venv**——这一条是「双击就能开」
        # 的全部意义，任何一次 pip 都可能因为断网失败，所以这里连试都不试。
        say("  Python：用便携包自带的（不需要系统里装过 Python）")
        python = bundled
        lacking = missing(python, deps_for(python, gui))
        if lacking:
            say("  便携包不完整，缺：" + "、".join(lacking))
            say("  重新生成便携包：python tools/make_portable.py")
            return 1
        say("  依赖齐了，跳过安装")
    else:
        python = ensure_venv()
        lacking = missing(python, deps_for(python, gui))
        if lacking:
            if not install(python, lacking):
                say("")
                for line in install_failed_hint(python, lacking):
                    say(line)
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