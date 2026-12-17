"""阶段 1 第 13 步验收：一键启动的下载源顺序（`tools/bootstrap.py`）。

离线，不联网、不装任何东西：把 `subprocess.run` 换成记录器，只看它**准备怎么装**。
验的是三件在真机上很难复现的事：
- 顺序：国内镜像在前、官方 PyPI 最后（原来反着，国内首跑白等约 40 秒）；
- 备份：一个镜像失败会自动换下一个，全挂才认输；
- 可控：用户可以用 `VR_PIP_INDEX` 指定自己的源，排在最前面试。

另外每个源都要带 `--timeout` / `--retries`——不带的话 pip 默认「15 秒 × 5 次」，
四个源全挂要等五分钟，用户看到的就是卡死。
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import bootstrap  # noqa: E402


class Recorder:
    """替掉 subprocess.run：记下命令，按预设的返回码依次回应。"""

    def __init__(self, codes: list[int]) -> None:
        self.codes = list(codes)
        self.cmds: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        self.cmds.append([str(c) for c in cmd])
        code = self.codes.pop(0) if self.codes else 1

        class Result:
            returncode = code

        return Result()


class FakeResp:
    """替掉 urlopen：只回一段假脚本，不联网。"""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload

    def __enter__(self) -> "FakeResp":
        return self

    def __exit__(self, *exc) -> bool:
        return False


def with_env(value: str | None):
    """临时设置/清掉 VR_PIP_INDEX。"""
    old = os.environ.get(bootstrap.INDEX_ENV)
    if value is None:
        os.environ.pop(bootstrap.INDEX_ENV, None)
    else:
        os.environ[bootstrap.INDEX_ENV] = value
    return old


def restore_env(old: str | None) -> None:
    if old is None:
        os.environ.pop(bootstrap.INDEX_ENV, None)
    else:
        os.environ[bootstrap.INDEX_ENV] = old


def quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def main() -> int:
    print("1) 顺序：国内镜像在前，官方 PyPI 最后")
    old = with_env(None)
    try:
        plan = bootstrap.pip_indexes()
        labels = [label for label, _ in plan]
        assert plan[0][1].startswith("https://pypi.tuna.tsinghua.edu.cn"), plan[0]
        assert plan[-1][1] is None and "官方" in plan[-1][0], plan[-1]
        assert len(plan) == len(bootstrap.PIP_MIRRORS) + 1, len(plan)
        assert all(url for _, url in plan[:-1]), "镜像位都应有 url"
        print(f"  [ok] {len(plan)} 个源：{labels[0]} → … → {labels[-1]}")
    finally:
        restore_env(old)

    print("2) 备份：一个镜像失败就换下一个，任意一个成功即停")
    old = with_env(None)
    saved_run, saved_pip = bootstrap.subprocess.run, bootstrap.ensure_pip
    try:
        rec = Recorder([1, 1, 0])  # 前两个源失败，第三个成功
        bootstrap.subprocess.run = rec
        bootstrap.ensure_pip = lambda python: True
        assert quiet(bootstrap.install, Path("python"), ["requests"]) is True
        assert len(rec.cmds) == 3, len(rec.cmds)
        used = [cmd[cmd.index("-i") + 1] for cmd in rec.cmds]
        assert used == [url for _, url in bootstrap.PIP_MIRRORS[:3]], used
        for cmd in rec.cmds:
            assert "--timeout" in cmd and cmd[cmd.index("--timeout") + 1] == bootstrap.PIP_TIMEOUT
            assert "--retries" in cmd and cmd[cmd.index("--retries") + 1] == bootstrap.PIP_RETRIES
        print(f"  [ok] 试了 3 个源才成功，每条命令都带 --timeout {bootstrap.PIP_TIMEOUT} / --retries {bootstrap.PIP_RETRIES}")

        print("3) 全挂：把所有源试完才认输，官方那份不带 -i")
        rec = Recorder([1] * len(bootstrap.pip_indexes()))
        bootstrap.subprocess.run = rec
        assert quiet(bootstrap.install, Path("python"), ["requests"]) is False
        assert len(rec.cmds) == len(bootstrap.pip_indexes()), len(rec.cmds)
        assert "-i" not in rec.cmds[-1], rec.cmds[-1]
        print(f"  [ok] 试满 {len(rec.cmds)} 个源后返回失败；最后一个走官方、不加 -i")

        print("4) 没有 pip 就不装（先补 pip，别让 pip 报一堆看不懂的错）")
        called = Recorder([])
        bootstrap.subprocess.run = called
        bootstrap.ensure_pip = lambda python: False
        assert quiet(bootstrap.install, Path("python"), ["requests"]) is False
        assert called.cmds == [], called.cmds
        print("  [ok] ensure_pip 失败时一次 pip 都不发")
    finally:
        bootstrap.subprocess.run, bootstrap.ensure_pip = saved_run, saved_pip
        restore_env(old)

    print("5) 用户指定自己的源：排最前面试，失败后仍继续走镜像")
    old = with_env("https://mirror.example.com/simple")
    saved_run, saved_pip = bootstrap.subprocess.run, bootstrap.ensure_pip
    try:
        plan = bootstrap.pip_indexes()
        assert plan[0][1] == "https://mirror.example.com/simple", plan[0]
        assert bootstrap.INDEX_ENV in plan[0][0], plan[0][0]
        assert plan[-1][1] is None, "官方仍要留在最后兜底"
        rec = Recorder([1, 0])
        bootstrap.subprocess.run = rec
        bootstrap.ensure_pip = lambda python: True
        assert quiet(bootstrap.install, Path("python"), ["streamlit"]) is True
        assert len(rec.cmds) == 2 and rec.cmds[0][rec.cmds[0].index("-i") + 1] == plan[0][1]
        print(f"  [ok] 先试 {plan[0][1]}，失败自动回到 {plan[1][0]}")
    finally:
        bootstrap.subprocess.run, bootstrap.ensure_pip = saved_run, saved_pip
        restore_env(old)

    print("6) 全挂时的话：说清原因、怎么换源、还能找谁")
    old = with_env(None)
    try:
        hint = "\n".join(bootstrap.install_failed_hint(Path("python"), ["requests"]))
        for must in (
            "别重复运行",
            bootstrap.INDEX_ENV,
            bootstrap.PIP_MIRRORS[0][1],
            "DEPLOY-WITH-AI.md",
            "豆包",
        ):
            assert must in hint, must
        print("  [ok] 提到环境变量、具体镜像、以及「让豆包代装」这条路")
    finally:
        restore_env(old)

    print("7) 源码里不再有「先直连」的旧顺序")
    text = (ROOT / "tools" / "bootstrap.py").read_text(encoding="utf-8")
    assert "PIP_INDEXES" not in text, "旧常量应已删除"
    assert "[None," not in text, "不该再把 None（直连）写在列表第一位"
    print("  [ok] 旧常量已清掉")

    print("8) 补 pip：镜像 wheel 先、get-pip 兜底，兜底自己也带镜像和短超时")
    saved = (
        bootstrap._pip_from_wheel,
        bootstrap._pip_from_getpip,
        bootstrap.subprocess.run,
        bootstrap.has_module,
        bootstrap.urllib.request.urlopen,
    )
    try:
        # 8.1 镜像 wheel 成功时，根本不该去碰 get-pip
        called: list[str] = []
        bootstrap.has_module = lambda python, module: False
        bootstrap._pip_from_wheel = lambda python: True
        bootstrap._pip_from_getpip = lambda python: called.append("getpip") or True
        assert quiet(bootstrap.ensure_pip, Path("python")) is True
        assert called == [], "wheel 成功了还去拉 get-pip，等于白等"
        print("  [ok] 镜像 wheel 成功即停，get-pip 一次都不调用")

        # 8.2 走 get-pip 时，命令里必须带镜像 + --timeout/--retries
        bootstrap._pip_from_getpip = saved[1]  # 8.1 里替成了假的，这里换回真身
        rec = Recorder([0])
        bootstrap.subprocess.run = rec
        bootstrap.has_module = lambda python, module: True
        bootstrap.urllib.request.urlopen = lambda url, timeout=0: FakeResp(b"# fake get-pip")
        assert quiet(bootstrap._pip_from_getpip, Path("python")) is True
        assert len(rec.cmds) == 1, rec.cmds
        cmd = rec.cmds[0]
        assert cmd[cmd.index("--index-url") + 1] == bootstrap.PIP_MIRRORS[0][1], cmd
        assert cmd[cmd.index("--timeout") + 1] == bootstrap.PIP_TIMEOUT, cmd
        assert cmd[cmd.index("--retries") + 1] == bootstrap.PIP_RETRIES, cmd
        assert not (Path(tempfile.gettempdir()) / "vr_get_pip.py").exists(), "临时脚本要删掉"
        print(f"  [ok] get-pip 也带 -i {bootstrap.PIP_MIRRORS[0][1]} 和 --timeout {bootstrap.PIP_TIMEOUT}")

        # 8.3 兜底不该自己也变成五分钟：只试 GETPIP_ATTEMPTS 个源
        rec = Recorder([1, 1, 1, 1, 1])
        bootstrap.subprocess.run = rec
        bootstrap.has_module = lambda python, module: False
        assert quiet(bootstrap._pip_from_getpip, Path("python")) is False
        assert len(rec.cmds) == bootstrap.GETPIP_ATTEMPTS, len(rec.cmds)
        print(f"  [ok] 兜底最多试 {bootstrap.GETPIP_ATTEMPTS} 个源就收手")
    finally:
        (
            bootstrap._pip_from_wheel,
            bootstrap._pip_from_getpip,
            bootstrap.subprocess.run,
            bootstrap.has_module,
            bootstrap.urllib.request.urlopen,
        ) = saved

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
