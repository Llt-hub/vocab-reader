"""命令行入口：词表 → Prompt → 生成 → 覆盖率 → 落盘。

    python -m src.cli --words naive,lasting,genuine --level AUTO --genre 说明
    python -m src.cli --words words.txt
    python -m src.cli --words "..." --sweep --repeats 2   # 按 models.toml 横评多个模型

默认走 auto：配好密钥就用真实接口，什么都没配就用 demo_static（离线示例，不发请求）。
命令行的 --backend / --provider / --model 都可以临时改，不必动配置文件。
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from . import candidates, checker, chunks, config, highlight, importer, paths, pricing, prompt_builder, retry, sweep
from .llm import ChatResult, DemoStaticBackend, LLMBackend, LLMError, OpenAICompatBackend
from .models import (
    SOURCE_MANUAL,
    SOURCE_PASTE,
    GenParams,
    GenRecord,
    VocabPack,
)

class CliError(Exception):
    """面向用户的错误：message 是结论，next_action 是下一步做什么。"""

    def __init__(self, message: str, next_action: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.next_action = next_action

    def __str__(self) -> str:
        return f"{self.message} {self.next_action}".strip()


def parse_words(spec: str, *, on_dropped=None) -> tuple[list[str], str]:
    """指令行/文件里的词表 → (词表, 来源)。

    解析交给 importer：序号、中文释义、括号、词性标注、大小写、一行多个词、重复，
    它都认。**被丢掉的东西通过 on_dropped 交出来**，由调用方决定怎么展示；
    没有回调时就不打扰（内部预解析走这条路）。
    """
    path = Path(spec)
    source = SOURCE_PASTE
    if path.is_file():
        spec = path.read_text(encoding="utf-8", errors="replace")
        source = SOURCE_MANUAL

    words, dropped = importer.parse_pasted(spec)
    if on_dropped and dropped:
        on_dropped(dropped)
    if not words:
        hint = importer.describe_dropped(dropped)
        raise CliError(
            "没有解析出任何单词。"
            + (f" 丢弃原因：{hint}" if hint else ""),
            "用法：--words naive,lasting,genuine 或 --words 词表.txt；"
            "粘贴的笔记里每行一个词即可，序号与中文释义会被自动忽略。",
        )
    return words, source


def make_pack(words: list[str], source: str, *, date: str) -> VocabPack:
    return VocabPack(words=words, batch_date=date, source=source)


def build_backend(name: str, cfg: config.LLMConfig) -> LLMBackend:
    if name == config.BACKEND_DEMO:
        return DemoStaticBackend()
    if name == config.BACKEND_OPENAI:
        return OpenAICompatBackend(cfg)
    raise CliError(
        f"后端 {name!r} 还没实现。当前可用：{config.BACKEND_DEMO}、{config.BACKEND_OPENAI}。"
    )


def resolve_config(name: str, *, provider: str = "", model: str = "") -> config.LLMConfig:
    """demo_static 不需要配置；其余后端在这里就把配置错误暴露出来，不等到生成时。

    provider / model 是命令行覆盖项：secrets.toml 里配了多家 key 之后，换一家只是换个名字。
    name 为 auto 时按配置自行判断：有可用的密钥就走真实接口，否则退回离线示例。
    """
    try:
        if name == config.BACKEND_AUTO:
            name = _auto_backend(provider=provider)
        if name == config.BACKEND_DEMO:
            return config.LLMConfig(backend=config.BACKEND_DEMO)
        # provider / model 会覆盖这两项，所以先不因为空值拒绝，覆盖之后再完整校验一次
        cfg = config.load_config(
            require_model=not model, require_transport=not provider
        )
        # 命令行显式指定了后端，就覆盖文件里的默认值，避免两处打架；覆盖后重新校验一遍
        cfg.backend = name
        if provider:
            config.apply_provider(cfg, config.load_providers(), provider)
        if model:
            cfg.model = model
        return config.validate(cfg)
    except config.ConfigError as exc:
        raise CliError(f"配置有问题：{exc}") from exc


def _auto_backend(*, provider: str = "") -> str:
    """auto 的判定：命令行指定了 provider、或配置里有能用的地址+密钥，就走真实接口。

    这里把「选了一家但那段还没填 key」当成**还没配**（走离线示例），而不是报错：
    刚 clone 下来照着 README 复制模板、还没填 key 的时候，这是唯一正常的中间状态。
    真写坏的配置（TOML 语法、填了 key 没填 base_url）仍然照原样抛出——
    悄悄退回离线示例会让人以为「模型生成的文章」其实是示例文件。
    """
    if provider:
        return config.BACKEND_OPENAI
    cfg = config.load_config(
        require_model=False, require_transport=False, skip_missing_provider=True
    )
    if cfg.base_url and cfg.api_key:
        return config.BACKEND_OPENAI
    return config.BACKEND_DEMO


def generate(
    pack: VocabPack,
    params: GenParams,
    backend: LLMBackend,
    *,
    timeout: float = 60.0,
    max_attempts: int = retry.DEFAULT_MAX_ATTEMPTS,
    on_delta=None,
    on_round=None,
):
    return retry.generate(
        pack,
        params,
        backend,
        max_attempts=max_attempts,
        timeout=timeout,
        on_delta=on_delta,
        on_round=on_round,
    )


def render_markdown(
    record: GenRecord,
    *,
    note: str,
    history: list[dict] | None = None,
    highlight_style: str = "markdown",
) -> str:
    total = len(record.pack.words)
    hit = total - len(record.missed)
    lines = [
        f"# {record.ts[:10]} · {total} 词 · {record.params.level}",
        "",
        f"- 来源：{note}",
        f"- 后端：{record.backend} / {record.model}",
        *([f"- 模式：{record.mode}"] if record.mode else []),
        f"- 覆盖率：{record.coverage:.0%}（{hit}/{total}）",
        f"- 缺失词：{'、'.join(record.missed) if record.missed else '无'}",
        f"- 生成轮数：{record.attempts}",
        # 分篇生成时，总覆盖率是几篇合起来的账；各篇自己的账放在每篇标题上，别只给一个总数
        *(
            [
                f"- 分篇：{len(record.parts)} 篇（"
                + "/".join(str(len(p["words"])) for p in record.parts)
                + " 词）"
            ]
            if record.parts
            else []
        ),
        f"- 参数：level={record.params.level}，genre={record.params.genre}",
        f"- 词表：{', '.join(record.pack.words)}",
    ]
    if record.truncated_rounds:
        lines.append(
            f"- ⚠️ 输出被截断：{record.truncated_rounds} 轮（finish_reason=length）。"
            "这是 max_tokens 太小，不是模型问题；覆盖率偏低请先调大 max_tokens 再判断。"
        )
    if history:
        trail = "；".join(
            f"第{h['attempt']}轮 {h.get('kind', '')} {h['rate']:.0%}" for h in history
        )
        lines.append(f"- 过程：{trail}")
    lines += ["", "## 正文", ""]
    if record.parts:
        for part in record.parts:
            part_hit = len(part["words"]) - len(part["missed"])
            lines += [
                f"### 第 {part['index']} 篇 · {len(part['words'])} 词 · "
                f"覆盖 {part['coverage']:.0%}（{part_hit}/{len(part['words'])}）",
                "",
                highlight.mark(part["article"], part["words"], highlight_style).strip(),
                "",
            ]
    else:
        lines += [
            highlight.mark(record.article, record.pack.words, highlight_style).strip(),
            "",
        ]
    return "\n".join(lines)


def save_markdown(text: str, *, records_dir: Path | None = None) -> Path:
    target_dir = records_dir or paths.RECORDS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = target_dir / f"{stamp}.md"
    n = 2
    while path.exists():
        path = target_dir / f"{stamp}-{n}.md"
        n += 1
    path.write_text(text, encoding="utf-8")
    return path


def run(
    words_spec: str,
    *,
    level: str = "AUTO",
    genre: str = "说明",
    backend_name: str = config.BACKEND_AUTO,
    records_dir: Path | None = None,
    max_attempts: int = retry.DEFAULT_MAX_ATTEMPTS,
    provider: str = "",
    model: str = "",
    think: bool | None = None,
    min_coverage: float | None = None,
    chunk_size: int | None = None,
    on_dropped=None,
    on_delta=None,
    on_round=None,
    on_part=None,
) -> tuple[GenRecord, Path, str]:
    """chunk_size > 0 时把词表切成每篇不超过它的小组，各篇独立生成、独立校验。
    on_part(第几篇, 共几篇, 该篇词表) 在每篇开始前调一次，界面用它打小标题。
    """
    now = datetime.now()
    words, source = parse_words(words_spec, on_dropped=on_dropped)
    pack = make_pack(words, source, date=now.strftime("%Y-%m-%d"))

    try:
        params = GenParams(level=level, genre=genre)
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    if min_coverage is not None:
        params.min_coverage = min_coverage

    cfg = resolve_config(backend_name, provider=provider, model=model)
    # 思考开关优先于配置：一次生成的临时选择，不写回 secrets.toml
    # False → 发 reasoning_effort="none"；True → 不发该字段，用平台默认（DeepSeek 即开思考）
    if think is not None:
        cfg.reasoning_effort = "" if think else "none"
    # 用 cfg.backend 而不是命令行传进来的名字：auto 已经在这里被解析成具体后端了
    backend = build_backend(cfg.backend, cfg)

    diagnosis = backend.probe()
    if not diagnosis.ok:
        raise CliError(diagnosis.describe())

    try:
        # 离线示例没有流式可言，仍然一次性返回，随后由 main 整段打印
        live = backend.name != config.BACKEND_DEMO
        if not live:
            # 示例文本是固定的，重试只会重复同一段话，还会让人误以为模型在努力。
            # 覆盖率在 demo 下必然偏低（文本与词表无关），一次就够，告诉用户别当真。
            max_attempts = 1
        # 开思考时把单次等待预算抬高：思考链算在输出里，60 秒不够（06 §2.49 实测 56 秒才回）。
        thinking = cfg.reasoning_effort != "none"
        gen_timeout = max(cfg.timeout, retry.THINK_TIMEOUT) if thinking else cfg.timeout
        groups = chunks.split_words(words, chunk_size or 0)
        outcomes = []
        for index, group in enumerate(groups, 1):
            if on_part:
                on_part(index, len(groups), group)
            outcomes.append(
                generate(
                    make_pack(group, source, date=pack.batch_date),
                    params,
                    backend,
                    max_attempts=max_attempts,
                    timeout=gen_timeout,
                    on_delta=on_delta if live else None,
                    on_round=on_round if live else None,
                )
            )
    except LLMError as exc:
        raise CliError(str(exc)) from exc

    # 分篇时把几篇的账合起来算：有几篇、每篇各覆盖多少，都交给 record.parts
    parts = []
    if len(outcomes) > 1:
        for index, (group, outcome) in enumerate(zip(groups, outcomes), 1):
            parts.append(
                {
                    "index": index,
                    "words": list(group),
                    "article": outcome.article,
                    "coverage": outcome.report.rate,
                    "missed": list(outcome.report.miss),
                    "attempts": outcome.attempts,
                }
            )
    article = "\n\n".join(outcome.article for outcome in outcomes)
    missed = [word for outcome in outcomes for word in outcome.report.miss]
    hit = len(words) - len(missed)
    coverage = hit / len(words) if words else 0.0
    if not article.strip():
        raise CliError("后端返回了空正文。若用的是离线示例，检查 examples/ 里的文件是否为空。")

    note = "离线示例，非本次生成" if backend.name == config.BACKEND_DEMO else "AI 实时生成 · 刚刚"
    record = GenRecord(
        id=now.strftime("%Y%m%d%H%M%S"),
        ts=now.isoformat(timespec="seconds"),
        pack=pack,
        params=params,
        article=article,
        coverage=coverage,
        missed=missed,
        attempts=sum(outcome.attempts for outcome in outcomes),
        model=outcomes[0].model,
        backend=outcomes[0].backend,
        truncated_rounds=sum(outcome.truncated_rounds for outcome in outcomes),
        # 离线示例不经过模型，「思考档位」对它没有意义，留空
        mode="" if backend.name == config.BACKEND_DEMO else config.thinking_label(cfg),
        parts=parts,
    )
    text = render_markdown(
        record,
        note=note,
        history=outcomes[0].history if len(outcomes) == 1 else None,
    )
    path = save_markdown(text, records_dir=records_dir)
    return record, path, note


def run_sweep(
    words_spec: str,
    *,
    level: str = "AUTO",
    genre: str = "说明",
    repeats: int = 1,
    max_attempts: int = retry.DEFAULT_MAX_ATTEMPTS,
    models_file: Path | None = None,
    records_dir: Path | None = None,
    on_dropped=None,
) -> Path:
    """按 models.toml 的清单把同一批词跑一遍，结果写进 data/records/sweep-*.md。"""
    if repeats < 1:
        raise CliError("--repeats 至少为 1。")
    words, source = parse_words(words_spec, on_dropped=on_dropped)
    pack = make_pack(words, source, date=datetime.now().strftime("%Y-%m-%d"))
    try:
        params = GenParams(level=level, genre=genre)
    except ValueError as exc:
        raise CliError(str(exc)) from exc

    try:
        specs = candidates.load_candidates(models_file)
    except candidates.CandidateError as exc:
        raise CliError(str(exc)) from exc

    # 横评一定走真实接口：清单只有模型名，没有离线替代品
    # model 这里不要求填：模型名来自 models.toml，secrets 里那一行在横评时是多余的
    # base_url/api_key 也不强制要求：用了 provider 的候选自带地址与密钥，全都不用 [llm] 也能跑
    try:
        cfg = config.load_config(require_model=False, require_transport=False)
        cfg.backend = config.BACKEND_OPENAI
        providers = config.load_providers()
        if not providers and not cfg.base_url:
            raise config.ConfigError(
                "既没有 [llm].base_url，也没有任何 [provider.名字] 段。",
                "至少配一家：在 secrets.toml 写 [provider.deepseek] 后跟 base_url 与 api_key。",
            )
    except config.ConfigError as exc:
        raise CliError(f"横评的配置还不完整：{exc}") from exc

    def report(row: sweep.SweepRow) -> None:
        if row.ok:
            cost = pricing.format_yuan(row.cost)
            print(
                f"  {row.label} #{row.repeat}：首轮 {row.first_rate:.0%} → 最终 "
                f"{row.final_rate:.0%}，{row.attempts} 轮，{row.seconds:.1f}s，花费 {cost}"
            )
        else:
            print(f"  {row.label} #{row.repeat}：失败 —— {row.error}")

    # 清单里引用了没配置的 provider，直接跳过：不为一条缺 key 的候选去发请求
    usable = []
    for spec in specs:
        if spec.provider and spec.provider not in providers:
            known = "、".join(sorted(providers)) or "（一家都没配）"
            print(f"  跳过 {spec.label}：没有配置 [provider.{spec.provider}]（已配：{known}）")
            continue
        usable.append(spec)
    if not usable:
        raise CliError(
            "清单里的候选全都没有可用的 provider。",
            "在 secrets.toml 里补 [provider.名字] 段，或把候选的 provider 字段改成已配的那家。",
        )

    print(f"按 {models_file or paths.MODELS_FILE} 跑 {len(usable)} 个模型 × {repeats} 次")
    rows = sweep.run(
        pack, params, usable, cfg, providers=providers,
        repeats=repeats, max_attempts=max_attempts, on_row=report
    )

    text = sweep.render_markdown(rows, words=pack.words, params=params)
    return save_markdown(text, records_dir=records_dir)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m src.cli",
        description="把一批单词变成一篇可读的英文短文，并报告目标词覆盖率。",
    )
    p.add_argument("--words", "-w", required=True, help="逗号分隔的单词，或一个词表文件路径")
    p.add_argument("--level", "-l", default="AUTO", help="AUTO（默认，不约束水平）/ CET4 / CET6")
    p.add_argument("--genre", "-g", default="说明", help="文体：说明 / 叙事 / 议论 …")
    p.add_argument(
        "--backend", "-b", default=config.BACKEND_AUTO,
        choices=[config.BACKEND_AUTO, config.BACKEND_DEMO, config.BACKEND_OPENAI],
        help=(
            "auto（默认，配了密钥就用真实接口，没配就用离线示例）/ "
            "demo_static（离线示例，不发请求）/ openai_compat（真实 API）"
        ),
    )
    p.add_argument(
        "--max-attempts", "-a", type=int, default=retry.DEFAULT_MAX_ATTEMPTS,
        help=f"最多生成几轮（含首次），默认 {retry.DEFAULT_MAX_ATTEMPTS}",
    )
    p.add_argument(
        "--provider", "-p", default="",
        help="用 secrets.toml 里 [provider.名字] 那一家的地址与密钥（不填则用 [llm] 的）",
    )
    p.add_argument("--model", "-m", default="", help="临时指定模型标识，覆盖配置里的 model")
    p.add_argument(
        "--sweep", action="store_true",
        help="横评模式：按 models.toml 的清单把同一批词在各模型上各跑一遍",
    )
    p.add_argument("--repeats", type=int, default=1, help="横评时每个模型重复几次，默认 1")
    p.add_argument(
        "--models-file", type=Path, default=None,
        help=f"候选清单路径，默认 {paths.MODELS_FILE.name}",
    )
    p.add_argument(
        "--no-stream", action="store_true",
        help="不要边生成边打印，等整篇回来再显示（脚本调用、看完整结构时更方便）",
    )
    p.add_argument(
        "--no-highlight", action="store_true",
        help="不把目标词加粗/染色（默认只在终端里上色，重定向到文件时自动关掉）",
    )
    think_group = p.add_mutually_exclusive_group()
    think_group.add_argument(
        "--think", dest="think", action="store_true", default=None,
        help="本次强制开启思考链：覆盖率更稳，但慢 2–4 倍（DeepSeek 20 词约 10–13 秒）",
    )
    think_group.add_argument(
        "--no-think", dest="think", action="store_false", default=None,
        help="本次强制关闭思考链：快（20 词约 4 秒），单轮覆盖率略低，缺口由补轮补回",
    )
    p.add_argument(
        "--min-coverage", type=float, default=None,
        help=(
            "补轮门槛，默认 1.0（每个词都要出现，漏了就带着缺失词重写，最多 3 轮）。"
            "想省一轮、容忍漏一两个词就填 0.9"
        ),
    )
    p.add_argument(
        "--chunk", type=int, default=None, metavar="N",
        help=(
            "分篇：每篇最多 N 个词，超过就切开发给模型，最后汇总覆盖率。"
            "推荐 17（实测 5/5 全中、1 轮；不分篇的 50 词只有 2/3）。默认不分篇"
        ),
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    def show_dropped(dropped) -> None:
        print(
            f"注意：{len(dropped)} 条没有当成目标词 —— {importer.describe_dropped(dropped)}",
            file=sys.stderr,
        )

    if args.sweep:
        try:
            path = run_sweep(
                args.words,
                level=args.level,
                genre=args.genre,
                repeats=args.repeats,
                max_attempts=args.max_attempts,
                models_file=args.models_file,
                on_dropped=show_dropped,
            )
        except CliError as exc:
            print(f"出错了：{exc}", file=sys.stderr)
            return 2
        print(f"\n横评记录已保存：{path}")
        print("注意：覆盖率只能证明词都用上了，读起来自不自然要你自己读几篇。")
        return 0

    streamed = {"on": False}
    state = {"cur": 1, "total": 1}
    use_color = (not args.no_highlight) and sys.stdout.isatty()
    # 用词表在这里就要拿到，才能边流边标；先按同样的解析规则取一次
    try:
        words_for_color = parse_words(args.words)[0]
    except CliError as exc:
        # 与 run() 里的报错路径保持一致：解析不出来就退 2，不往下走
        print(f"出错了：{exc}", file=sys.stderr)
        return 2
    painter = highlight.StreamHighlighter(
        words_for_color, "ansi" if use_color else "none"
    )

    def on_part(index: int, total: int, group: list[str]) -> None:
        # 分篇时每篇开头给一行小标题并把上一段的半个词吐完；只有一篇就不打扰
        state.update(cur=index, total=total)
        if total <= 1:
            return
        sys.stdout.write(painter.finish())
        print(f"\n\n—— 第 {index}/{total} 篇（{len(group)} 词）：{'、'.join(group)} ——\n")

    def on_round(attempt: int, kind: str) -> None:
        if attempt == 1:
            if state["total"] <= 1:
                print("生成中：正文一到就打出来（前面这段等待是模型在打草稿）…")
                print()
        else:
            sys.stdout.write(painter.finish())  # 把上一轮末尾没吐完的半个词吐掉
            print(f"\n\n—— 第 {attempt} 轮：补缺失词，重写全文 ——\n")

    def on_delta(piece: str) -> None:
        streamed["on"] = True
        sys.stdout.write(painter.feed(piece))
        sys.stdout.flush()

    try:
        record, path, note = run(
            args.words,
            level=args.level,
            genre=args.genre,
            backend_name=args.backend,
            max_attempts=args.max_attempts,
            provider=args.provider,
            model=args.model,
            think=args.think,
            min_coverage=args.min_coverage,
            chunk_size=args.chunk,
            on_dropped=show_dropped,
            on_delta=None if args.no_stream else on_delta,
            on_round=None if args.no_stream else on_round,
            on_part=None if args.no_stream else on_part,
        )
    except CliError as exc:
        print(f"出错了：{exc}", file=sys.stderr)
        return 2

    total = len(record.pack.words)
    hit = total - len(record.missed)
    print()
    if streamed["on"]:
        sys.stdout.write(painter.finish())
        if record.attempts > 1 and not record.parts:
            print("（上面最后一版是修补后的最终稿，前几稿已作废）")
        print()
    elif record.parts:
        # 不分篇只有一篇，走下面的单篇分支；分篇时逐篇打印，别把几篇连成一段
        for part in record.parts:
            print(
                f"—— 第 {part['index']} 篇（{len(part['words'])} 词 · 覆盖 "
                f"{part['coverage']:.0%}）——"
            )
            print(highlight.mark(part["article"], part["words"], "ansi" if use_color else "none").strip())
            print()
    else:
        print(highlight.mark(record.article, record.pack.words, "ansi" if use_color else "none").strip())
        print()
    print("—" * 40)
    print(f"来源：{note}")
    if record.backend == config.BACKEND_DEMO:
        print("注意：这是内置示例文本，与你的词表无关，所以覆盖率不作数；")
        print("      在 .streamlit/secrets.toml 填一家 api_key 后才会按你的词真的写。")
    else:
        print(f"模式：{record.mode}")
    if record.parts:
        print("分篇：" + "；".join(
            f"第{p['index']}篇 {len(p['words'])} 词 {p['coverage']:.0%}" for p in record.parts
        ))
    print(f"覆盖率：{record.coverage:.0%}（{hit}/{total}，分篇合计）" if record.parts else f"覆盖率：{record.coverage:.0%}（{hit}/{total}）")
    print(f"缺失词：{'、'.join(record.missed) if record.missed else '无'}")
    print(f"生成轮数：{record.attempts}" + ("（各篇相加）" if record.parts else ""))
    if record.truncated_rounds:
        print(f"注意：{record.truncated_rounds} 轮输出被截断（max_tokens 偏小），覆盖率偏低未必是模型的问题。")
    print(f"已保存：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
