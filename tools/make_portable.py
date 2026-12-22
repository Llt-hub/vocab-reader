"""打一个「双击就能开」的便携包：自带 Python + 依赖，不装任何东西（V0.7.62）。

产物（`dist/vocab-reader-portable/`）：

    ｜- 启动.bat                    ← 双击这个
    ｜- runtime/python/             ← 官方 embeddable 解释器 + 依赖
    ｜- app.py / src/ / tools/      ← 项目本体
    ｜- data/lexicon/               ← 词典（只带词库，不带你的记录）
    ｜- examples/                   ← 离线示例文章
    ｜- .streamlit/config.toml      ← 主题与端口

**为什么是「拷解释器 + 拷依赖」而不是 PyInstaller 单文件**：

1. `streamlit-js-eval` 是自研组件，自己有前端 bundle，PyInstaller 的 hook 里漏一个
   资源，症状是「进度备份静默失效」——这种错不崩、只少一个功能，最难查；
2. 便携包里代码是明文，用户能翻 `src/`、能改 `secrets.toml`，和开源这件事自洽；
3. 同一个 `tools/bootstrap.py` 两处复用：系统里有 Python 走 venv，便携包里有
   `runtime/python` 就直接用它，不再联网装依赖。

**两个前提**（脚本会自己检查）：

- 构建机上的 `.venv` 和便携解释器必须是**同一版 Python**（依赖里带编译好的 `.pyd`，
  跨小版本会 import 失败）。脚本按当前解释器版本去下载对应 embeddable 包。
- 只支持 Windows x64（embeddable 包的形状就是 win-amd64）；其它平台仍用
  `tools/bootstrap.py` 那条路。

用法：

    .venv\\Scripts\\python.exe tools\\make_portable.py
    .venv\\Scripts\\python.exe tools\\make_portable.py --skip-deps   # 只重打项目文件
"""

from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "build" / "cache"
DIST = ROOT / "dist" / "vocab-reader-portable"

# 依赖镜像按「国内能用」排序；官方站放最后（这台机器实测 11.5MB 要 152 秒）
PYTHON_MIRRORS = [
    "https://mirrors.huaweicloud.com/python/{ver}/python-{ver}-embed-amd64.zip",
    "https://registry.npmmirror.com/-/binary/python/{ver}/python-{ver}-embed-amd64.zip",
    "https://www.python.org/ftp/python/{ver}/python-{ver}-embed-amd64.zip",
]

# 只带运行期要的东西；`.venv` 里的测试用包一律不带
EXCLUDE_TOP = {
    "playwright",
    "pyinstaller",
    "PyInstaller",
    "_pyinstaller_hooks_contrib",
    "pytest",
    "_pytest",
    "iniconfig",
    "pip",
}

FILES = [
    "app.py",
    "models.toml",
    "prices.toml",
    "requirements.txt",
    "LICENSE",
    "THIRD-PARTY-NOTICE.md",
    "README.md",
    "start.sh",
    "start.command",
]
DIRS = ["src", "tools", "examples", "data/lexicon"]

LAUNCHER = r"""@echo off
rem vocab-reader portable launcher (Windows).
rem Keep this file ASCII-only: cmd.exe renders UTF-8 Chinese unreliably,
rem all user-facing Chinese lives in tools\bootstrap.py.
chcp 65001 >nul
cd /d "%~dp0"

if not exist "runtime\python\python.exe" (
  echo.
  echo [vocab-reader] runtime\python\python.exe is missing.
  echo   This folder was not copied completely. Re-generate it with:
  echo     python tools\make_portable.py
  echo.
  pause
  exit /b 1
)

"runtime\python\python.exe" "tools\bootstrap.py" %*
if errorlevel 1 pause
"""


def say(msg: str = "") -> None:
    print(msg, flush=True)


def version_tag() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"


def fetch_embed(ver: str) -> Path:
    """下载（或复用缓存）官方 embeddable 包。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / f"python-{ver}-embed-amd64.zip"
    if target.exists() and zipfile.is_zipfile(target):
        say(f"  复用缓存：{target.name}（{target.stat().st_size / 1e6:.1f}MB）")
        return target
    errors = []
    for pattern in PYTHON_MIRRORS:
        url = pattern.format(ver=ver)
        say(f"  下载 {url}")
        try:
            with urllib.request.urlopen(url, timeout=90) as resp, target.open("wb") as fh:
                shutil.copyfileobj(resp, fh, length=1 << 20)
            if zipfile.is_zipfile(target):
                say(f"    完成 {target.stat().st_size / 1e6:.1f}MB")
                return target
            errors.append(f"{url} → 下载下来不是 zip")
        except Exception as exc:  # 换下一个镜像
            errors.append(f"{url} → {exc}")
            target.unlink(missing_ok=True)
    raise SystemExit("下载失败：\n  " + "\n  ".join(errors))


def write_pth(python_dir: Path) -> Path:
    """让 embeddable 解释器认识 Lib\\site-packages。

    默认的 `python3xx._pth` 只列 `python3xx.zip` 和 `.`，而且把 `import site`
    注释掉了——不打开它，site-packages 里的包一个都 import 不到。
    """
    tag = f"python{sys.version_info.major}{sys.version_info.minor}"
    pth = python_dir / f"{tag}._pth"
    pth.write_text(
        f"{tag}.zip\n.\nLib\\site-packages\n\nimport site\n", encoding="ascii"
    )
    return pth


def copy_deps(python_dir: Path) -> int:
    """把当前解释器 site-packages 里的包拷进便携包，返回拷了多少个顶层条目。"""
    source = Path(sys.prefix) / "Lib" / "site-packages"
    if not source.is_dir():
        raise SystemExit(f"找不到依赖目录：{source}")
    target = python_dir / "Lib" / "site-packages"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    count = 0
    for item in sorted(source.iterdir()):
        if item.name in EXCLUDE_TOP or item.name.lower().startswith("pyinstaller"):
            continue
        if item.name.endswith(".pth") and "distutils" not in item.name.lower():
            # 构建机 venv 的路径条目（editable install 之类）指回原机器，带过去只会误导
            continue
        if item.is_dir():
            shutil.copytree(item, target / item.name, symlinks=False)
        else:
            shutil.copy2(item, target / item.name)
        count += 1
    return count


def copy_project() -> None:
    """带运行期需要的项目文件；**不带**你的记录、日志和密钥。"""
    for name in FILES:
        source = ROOT / name
        if source.exists():
            shutil.copy2(source, DIST / name)
    for name in DIRS:
        source = ROOT / name
        if not source.exists():
            continue
        shutil.copytree(
            source,
            DIST / name,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.tmp"),
        )
    # `.streamlit` 只带主题配置和示例；secrets.toml（真 key）绝不进包
    conf = DIST / ".streamlit"
    conf.mkdir(parents=True, exist_ok=True)
    for name in ("config.toml", "secrets.example.toml"):
        source = ROOT / ".streamlit" / name
        if source.exists():
            shutil.copy2(source, conf / name)
    (DIST / "启动.bat").write_text(LAUNCHER, encoding="ascii", newline="\r\n")


def size_mb(path: Path) -> float:
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return total / 1e6


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="打便携包（Windows x64）")
    parser.add_argument("--skip-deps", action="store_true", help="跳过 Python 与依赖，只重打项目文件")
    parser.add_argument("--keep", action="store_true", help="保留上一版 dist，不先清空")
    args = parser.parse_args(argv)

    if sys.platform != "win32":
        say("便携包目前只支持 Windows x64（embeddable 包就是 win-amd64 的形状）。")
        say("其它平台请继续用 tools/bootstrap.py。")
        return 1

    ver = version_tag()
    say(f"vocab-reader 便携包构建（Python {ver}）")
    if not args.keep and DIST.exists():
        say(f"  清空 {DIST}")
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True, exist_ok=True)

    python_dir = DIST / "runtime" / "python"
    if not args.skip_deps:
        say("[1/4] 取 embeddable 解释器")
        archive = fetch_embed(ver)
        python_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(python_dir)
        pth = write_pth(python_dir)
        say(f"  已解压并写好 {pth.name}（放开 Lib\\site-packages + import site）")

        say("[2/4] 拷依赖（排除 playwright / pytest / pip）")
        count = copy_deps(python_dir)
        say(f"  {count} 个顶层条目，{size_mb(python_dir):.0f}MB")
    else:
        say("[1-2/4] 跳过解释器与依赖")

    say("[3/4] 拷项目文件（不带 data/records、data/study、log、secrets.toml）")
    copy_project()
    say(f"  启动.bat + {len(FILES)} 个文件 + {len(DIRS)} 个目录")

    say("[4/4] 自检")
    python = python_dir / "python.exe"
    if python.exists():
        probe = (
            "import sys, streamlit, pandas;"
            "print('py', sys.version.split()[0], '| streamlit', streamlit.__version__)"
        )
        import subprocess

        result = subprocess.run([str(python), "-c", probe], capture_output=True, text=True)
        out = (result.stdout or result.stderr).strip().splitlines()
        say("  " + (out[-1] if out else "(没有输出)"))

    say("")
    say(f"完成：{DIST}")
    say(f"  体积 {size_mb(DIST):.0f}MB")
    say("  双击「启动.bat」即可，不需要装 Python、不需要联网装依赖。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
