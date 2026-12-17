"""TOML 读取的兼容层。

标准库 `tomllib` 是 Python 3.11 才有的。Ubuntu 22.04 这类长期支持版默认带
的是 3.10，macOS 自带的也常常偏旧——为了不把这些人挡在门外，3.10 上回落到
第三方 `tomli`（包本身是标准库实现的原作者写的，接口一模一样）。

调用方只用两样东西：`load()` 和 `TOMLDecodeError`，两者在两个库里同名同义。
"""

from __future__ import annotations

try:  # Python 3.11+
    import tomllib as _toml
except ModuleNotFoundError:  # pragma: no cover - 只有 3.10 及更早走到这里
    import tomli as _toml  # type: ignore[no-redef]

load = _toml.load
TOMLDecodeError = _toml.TOMLDecodeError
