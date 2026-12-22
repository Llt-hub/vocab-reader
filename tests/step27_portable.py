"""阶段 27（便携包）验收：解释器探测 / 启动器纯 ASCII / `._pth` / 依赖排除清单。

纯离线：不下载、不打包、不动 dist。对应 docs/06 §2.78。

钉住的是三个**已经踩过的坑**，而不是「打包能不能跑」（那个要真跑一次）：

1. `tools/bootstrap.py` 顶层 `import venv` —— embeddable 解释器里没有 venv 模块，
   顶层导入会让便携包一启动就 `ModuleNotFoundError`，停在 traceback 上；
2. `启动.bat` 里出现非 ASCII —— cmd.exe 用 GBK 解 UTF-8，中文注释会变乱码甚至吃掉下一行命令；
3. `._pth` 少写 `import site` —— site-packages 里的包一个都 import 不到，症状是「streamlit 没装」。
"""

from __future__ import annotations

import ast
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import bootstrap  # noqa: E402
import make_portable  # noqa: E402

print("1) bootstrap 顶层不导入 venv（embeddable 里没有这个模块）")
tree = ast.parse((ROOT / "tools" / "bootstrap.py").read_text(encoding="utf-8-sig"))
top_imports = set()
for node in tree.body:
    if isinstance(node, ast.Import):
        top_imports.update(a.name.split(".")[0] for a in node.names)
    elif isinstance(node, ast.ImportFrom) and node.module:
        top_imports.add(node.module.split(".")[0])
assert "venv" not in top_imports, "venv 又回到顶层了：便携包会 ModuleNotFoundError"
assert "venv" in (ROOT / "tools" / "bootstrap.py").read_text(encoding="utf-8-sig"), \
    "局部 import 也没了？ensure_venv() 建环境时要用它"

print("2) bundled_python()：认 runtime\\python，没有就退回 None")
real_root = bootstrap.ROOT
try:
    with tempfile.TemporaryDirectory() as tmp:
        bootstrap.ROOT = Path(tmp)
        assert bootstrap.bundled_python() is None, "空目录不该认成便携包"
        exe = Path(tmp) / "runtime" / "python" / ("python.exe" if bootstrap.IS_WINDOWS else "bin/python3")
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")  # 只验「文件在不在」，不看内容
        got = bootstrap.bundled_python()
        assert got is not None and got == exe, got
finally:
    bootstrap.ROOT = real_root

print("3) 启动器是纯 ASCII（cmd 用 GBK 解中文会乱码吞命令）")
bad = [c for c in make_portable.LAUNCHER if ord(c) > 127]
assert not bad, f"启动器里有非 ASCII 字符：{bad[:5]}"
assert "runtime\\python\\python.exe" in make_portable.LAUNCHER
assert "tools\\bootstrap.py" in make_portable.LAUNCHER
assert 'chcp 65001' in make_portable.LAUNCHER and 'cd /d "%~dp0"' in make_portable.LAUNCHER

print("4) ._pth 必须放开 site-packages 并恢复 import site")
with tempfile.TemporaryDirectory() as tmp:
    pth = make_portable.write_pth(Path(tmp))
    text = pth.read_text(encoding="ascii")
    assert "Lib\\site-packages" in text, text
    assert any(line.strip() == "import site" for line in text.splitlines()), text
    assert pth.name.startswith("python") and pth.suffix == "._pth", pth

print("5) 依赖排除清单：测试用包不进便携包")
for name in ("playwright", "pytest", "_pytest", "pip"):
    assert name in make_portable.EXCLUDE_TOP, f"{name} 没被排除，包会白白大一圈"

print("6) 项目文件清单不含用户数据与密钥")
joined = " ".join(make_portable.DIRS + make_portable.FILES)
for forbidden in ("data/records", "data/study", "secrets.toml", ".venv"):
    assert forbidden not in joined, f"{forbidden} 混进了打包清单"
assert "data/lexicon" in make_portable.DIRS, "词典必须在包里，否则首屏没有释义"
assert "examples" in make_portable.DIRS, "离线示例必须在包里，否则没 key 时页面是空的"

print("\nstep27 全部通过（6 组）")
