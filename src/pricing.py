"""把 token 用量换算成钱。

单价在根目录 `prices.toml`，代码里不写任何价格数字：
价格会变，账单对不上时改那个文件即可（`04` §6.2）。
单价单位统一是「元 / 百万 tokens」。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import paths
from ._toml import TOMLDecodeError, load

PRICES_FILE = paths.ROOT / "prices.toml"
PER = 1_000_000


@dataclass(slots=True)
class Price:
    input: float
    output: float
    cache_hit: float | None = None
    note: str = ""


def load_prices(path: Path | None = None) -> dict[str, Price]:
    """读价格表。文件缺失或条目坏掉都返回空表，不阻断生成——算不出钱总比跑不出文章好。"""
    target = path or PRICES_FILE
    try:
        with open(target, "rb") as fh:
            data = load(fh)
    except (OSError, TOMLDecodeError):
        return {}

    prices: dict[str, Price] = {}
    for name, item in (data.get("price") or {}).items():
        if not isinstance(item, dict):
            continue
        try:
            prices[str(name)] = Price(
                input=float(item.get("input", 0.0)),
                output=float(item.get("output", 0.0)),
                cache_hit=(
                    float(item["cache_hit"]) if item.get("cache_hit") is not None else None
                ),
                note=str(item.get("note") or ""),
            )
        except (TypeError, ValueError):
            continue
    return prices


def cost(
    price: Price | None, prompt_tokens: int, completion_tokens: int
) -> float | None:
    """算出这一次请求的钱（元）。没价格就返回 None，调用方显示「—」。

    这里一律按「输入未命中缓存」计价，所以是花费上限；命中缓存只会更便宜。
    """
    if price is None:
        return None
    return (prompt_tokens * price.input + completion_tokens * price.output) / PER


def format_yuan(value: float | None) -> str:
    """统一用「元」，别用「分」——0.6 分这种说法要读者自己换算一遍，容易看成 6 毛。"""
    if value is None:
        return "—"
    if value == 0:
        return "免费"
    if value >= 1:
        return f"{value:.2f} 元"
    if value >= 0.01:
        return f"{value:.3f} 元"
    return f"{value:.4f} 元"
