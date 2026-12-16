"""把一批词在一组候选模型上各跑一遍，得到可比较的行。

这里只做“跑 + 记录”，不做判断：谁更好由人看报告决定。
单个模型失败不影响其余模型——横评最怕跑一半全废。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from . import candidates, pricing, retry
from .llm import LLMBackend, LLMError, OpenAICompatBackend
from .models import GenOutcome, GenParams, VocabPack


@dataclass(slots=True)
class SweepRow:
    label: str
    model: str
    repeat: int = 1
    ok: bool = False
    first_rate: float = 0.0
    final_rate: float = 0.0
    attempts: int = 0
    seconds: float = 0.0
    truncated_rounds: int = 0
    missed: list[str] = field(default_factory=list)
    total_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # 这一次生成（含修复轮）一共花了多少钱；没配单价时为 None
    cost: float | None = None
    error: str = ""
    # 正文也带上：否则报告里只有数字，没法判断“读起来自不自然”
    article: str = ""

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "model": self.model,
            "repeat": self.repeat,
            "ok": self.ok,
            "first_rate": self.first_rate,
            "final_rate": self.final_rate,
            "attempts": self.attempts,
            "seconds": round(self.seconds, 2),
            "truncated_rounds": self.truncated_rounds,
            "missed": list(self.missed),
            "total_tokens": self.total_tokens,
            "cost": None if self.cost is None else round(self.cost, 6),
            "error": self.error,
        }


def _usage(outcome: GenOutcome) -> tuple[int, int, int]:
    """把各轮的 usage 加起来：(总, 输入, 输出)。

    思考型模型的思考 token 已经算在输出里，所以这里不用另外加。
    """
    total = prompt = completion = 0
    for h in outcome.history:
        usage = h.get("usage") or {}
        if not isinstance(usage, dict):
            continue
        for key, acc in (
            ("total_tokens", "total"),
            ("prompt_tokens", "prompt"),
            ("completion_tokens", "completion"),
        ):
            value = usage.get(key)
            if isinstance(value, (int, float)):
                if acc == "total":
                    total += int(value)
                elif acc == "prompt":
                    prompt += int(value)
                else:
                    completion += int(value)
    return total, prompt, completion


def _tokens(outcome: GenOutcome) -> int:
    return _usage(outcome)[0]


def sweep(
    pack: VocabPack,
    params: GenParams,
    specs: list[candidates.ModelSpec],
    base_cfg,
    *,
    providers: dict[str, object] | None = None,
    repeats: int = 1,
    max_attempts: int = retry.DEFAULT_MAX_ATTEMPTS,
    timeout: float = 60.0,
) -> list[SweepRow]:
    """对每个候选跑 repeats 次。返回逐次的行，便于看稳定性。"""
    rows: list[SweepRow] = []
    prices = pricing.load_prices()
    for spec in specs:
        try:
            cfg = spec.to_config(base_cfg, providers)
            backend: LLMBackend = OpenAICompatBackend(cfg)
        except Exception as exc:  # 配置问题就地记下，不中断整轮
            rows.append(SweepRow(label=spec.key, model=spec.model, error=f"配置问题：{exc}"))
            continue

        for i in range(1, repeats + 1):
            started = time.perf_counter()
            try:
                outcome = retry.generate(
                    pack, params, backend, max_attempts=max_attempts, timeout=timeout
                )
            except LLMError as exc:
                rows.append(
                    SweepRow(
                        label=spec.key,
                        model=spec.model,
                        repeat=i,
                        seconds=time.perf_counter() - started,
                        error=str(exc),
                    )
                )
                continue
            total_tokens, prompt_tokens, completion_tokens = _usage(outcome)
            rows.append(
                SweepRow(
                    label=spec.key,
                    model=spec.model,
                    repeat=i,
                    ok=True,
                    first_rate=outcome.history[0]["rate"] if outcome.history else 0.0,
                    final_rate=outcome.report.rate,
                    attempts=outcome.attempts,
                    seconds=time.perf_counter() - started,
                    truncated_rounds=outcome.truncated_rounds,
                    missed=list(outcome.report.miss),
                    total_tokens=total_tokens,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cost=pricing.cost(prices.get(spec.model), prompt_tokens, completion_tokens),
                    article=outcome.article,
                )
            )
    return rows


def summarize(rows: list[SweepRow]) -> list[dict]:
    """按 label 聚合成一行一个模型，便于横向对比。"""
    groups: dict[str, list[SweepRow]] = {}
    for row in rows:
        groups.setdefault(row.label, []).append(row)

    out: list[dict] = []
    for label, items in groups.items():
        good = [r for r in items if r.ok]
        costs = [r.cost for r in good if r.cost is not None]
        out.append(
            {
                "label": label,
                "model": items[0].model,
                "runs": len(items),
                "ok_runs": len(good),
                "first_rate": sum(r.first_rate for r in good) / len(good) if good else 0.0,
                "final_rate": sum(r.final_rate for r in good) / len(good) if good else 0.0,
                "worst_rate": min((r.final_rate for r in good), default=0.0),
                "attempts": sum(r.attempts for r in good) / len(good) if good else 0.0,
                "seconds": sum(r.seconds for r in good) / len(good) if good else 0.0,
                "prompt_tokens": sum(r.prompt_tokens for r in good) / len(good) if good else 0.0,
                "completion_tokens": (
                    sum(r.completion_tokens for r in good) / len(good) if good else 0.0
                ),
                "cost": (sum(costs) / len(costs)) if costs else None,
                "truncated": sum(r.truncated_rounds for r in items),
                "tokens": sum(r.total_tokens for r in items),
                "errors": [r.error for r in items if r.error],
            }
        )
    return out


def render_markdown(rows: list[SweepRow], *, words: list[str], params: GenParams) -> str:
    lines = [
        "# 模型横评记录",
        "",
        f"- 词表（{len(words)} 个）：{', '.join(words)}",
        f"- 参数：level={params.level}，genre={params.genre}，min_coverage={params.min_coverage:.0%}",
        f"- 调用次数：{len(rows)}",
        "",
        "| 模型 | 运行 | 首轮覆盖率 | 最终覆盖率 | 轮数 | 耗时(s) | 截断轮 | 输入tokens | 输出tokens | 花费 | 缺失词 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        if not r.ok:
            lines.append(
                f"| {r.label} | {r.repeat} | — | — | — | {r.seconds:.1f} | — | — | — | — "
                f"| {r.error} |"
            )
            continue
        lines.append(
            f"| {r.label} | {r.repeat} | {r.first_rate:.0%} | {r.final_rate:.0%} | {r.attempts} "
            f"| {r.seconds:.1f} | {r.truncated_rounds} | {r.prompt_tokens} "
            f"| {r.completion_tokens} | {pricing.format_yuan(r.cost)} "
            f"| {'、'.join(r.missed) if r.missed else '无'} |"
        )
    lines += [
        "",
        "> 说明：覆盖率由 `checker` 机械统计，不能证明文章读起来自然。"
        "最后一列要人工读几篇再补，别只看数字挑模型。",
        "",
    ]

    # 平均值单独一张表：这是“一篇多少钱、多久”的直接答案
    stats = summarize(rows)
    lines += [
        "## 平均（每生成一篇，含修复轮）",
        "",
        "| 模型 | 平均耗时(s) | 平均输入 tokens | 平均输出 tokens | 平均花费 | 单价（元/百万 tokens 输入·输出） |",
        "|---|---|---|---|---|---|",
    ]
    prices = pricing.load_prices()
    for s in stats:
        price = prices.get(s["model"])
        unit = f"{price.input}·{price.output}" if price else "未配"
        lines.append(
            f"| {s['label']} | {s['seconds']:.1f} | {s['prompt_tokens']:.0f} "
            f"| {s['completion_tokens']:.0f} | {pricing.format_yuan(s['cost'])} | {unit} |"
        )
    lines += [
        "",
        "> 花费按「输入未命中缓存」计价，是上限；命中缓存更便宜。"
        "单价在根目录 `prices.toml`，改那里即可，不必动代码。",
        "",
    ]

    # 正文附录只放每个模型的第一次，避免文件过长；要看全部就多跑几次分别看
    seen: set[str] = set()
    appendix: list[str] = []
    for r in rows:
        if not r.ok or not r.article or r.label in seen:
            continue
        seen.add(r.label)
        appendix += [
            f"### {r.label}（{r.model}）",
            "",
            f"覆盖率 {r.final_rate:.0%}，{r.attempts} 轮，{r.seconds:.1f}s",
            "",
            r.article.strip(),
            "",
        ]
    if appendix:
        lines += ["## 正文（每个模型第 1 次）", ""] + appendix

    return "\n".join(lines)


def run(
    pack: VocabPack,
    params: GenParams,
    specs: list[candidates.ModelSpec],
    base_cfg,
    *,
    providers: dict[str, object] | None = None,
    repeats: int = 1,
    max_attempts: int = retry.DEFAULT_MAX_ATTEMPTS,
    timeout: float = 60.0,
    on_row: Callable[[SweepRow], None] | None = None,
) -> list[SweepRow]:
    """同 sweep()，但每跑完一次就回调，方便命令行实时打印进度。"""
    rows: list[SweepRow] = []
    for i in range(repeats):
        for row in sweep(pack, params, specs, base_cfg, providers=providers, repeats=1,
                         max_attempts=max_attempts, timeout=timeout):
            row.repeat = i + 1
            rows.append(row)
            if on_row:
                on_row(row)
    return rows
