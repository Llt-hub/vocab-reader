"""托管模式（Streamlit Community Cloud）要的两件事：把平台 Secrets 接到现有配置链路，以及按访客限流。

为什么放在这里而不是散进 app.py：
- 本机跑（双击 `启动.bat`）时这两件事都应该安静地不生效——本地那份 `secrets.toml` 是用户自己填的，
  被云端模板顶掉是灾难；本地也不该有「每天几篇」这种限制。
- 判断依据只有一个：平台 Secrets 里写了 `hosted = true`（或环境变量 `VOCAB_READER_HOSTED=1`）。

密钥不落日志、不落仓库：`secrets.toml` 已在 `.gitignore` 里；`data/` 同样被忽略，用量记录只留本机。
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import paths

DEFAULT_LIMIT = 0  # 0 = 不限次（开发期默认放开；想限额在平台 Secrets 里写 daily_limit = 4）
USAGE_DIR = paths.DATA_DIR / "usage"


@dataclass(slots=True)
class Quota:
    """一位访客今天的用量。`granted` 才是「这一次放不放行」，`used` 只用于展示。

    分开两个字段是因为「第 5 次」和「第 6 次」的 used 都是 5：光看数字分不出
    这一篇到底是刚用掉的，还是被拦下来的。
    """

    visitor: str
    used: int
    limit: int
    day: str
    granted: bool = True

    @property
    def limited(self) -> bool:
        """有没有设上限。`limit <= 0` 就是不限次。"""
        return self.limit > 0

    @property
    def allowed(self) -> bool:
        return self.granted

    @property
    def remaining(self) -> int:
        if not self.limited:
            return 0  # 不限次时没有「还剩」这回事，界面别拿它算数字
        return max(0, self.limit - self.used)


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "是", "开")


def is_hosted(raw: dict | None) -> bool:
    """是不是跑在托管平台上。本地默认 False，限额、共 key 提示都不出现。"""
    if isinstance(raw, dict) and _truthy(raw.get("hosted")):
        return True
    return _truthy(os.environ.get("VOCAB_READER_HOSTED"))


def daily_limit(raw: dict | None, default: int = DEFAULT_LIMIT) -> int:
    """平台 Secrets 里可以用 `daily_limit = 8` 调；写 `0` 表示不限次。

    写坏了（不是数字、负数）按「不限」处理：宁可多放行一次，
    也不要因为一个手误让人打不开页面。
    """
    value = (raw or {}).get("daily_limit", default)
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, limit)


def translate_daily_limit(raw: dict | None, default: int = 0) -> int:
    """翻译次数单独一道闸（`translate_daily_limit`），默认 `0` = 不限次。

    为什么不并进 `daily_limit`：生成一篇算「一篇」，翻译一次算「一次请求」，
    量纲不一样，混在一个数字里，读者会觉得「我只点了两下翻译，怎么篇数没了」。
    但翻译花的是同一把 key，宣传期流量一来，没有独立上限就是个无底洞——
    这个开关负责那道闸，不填就维持现在的不限。
    """
    value = (raw or {}).get("translate_daily_limit", default)
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, limit)


ENV_PREFIX = "VOCAB_READER_"


def env_secrets(environ: dict[str, str] | None = None) -> dict:
    """把平台的环境变量翻译成和 Secrets 一样的三层结构。

    为什么要有这一层：Streamlit Community Cloud 给的是 `st.secrets`，魔搭创空间、
    大部分国内平台给的是环境变量。翻译成同一个字典之后，`toml_from_secrets`、
    `is_hosted`、`config` 全都不用改，两边的代码路径完全一样。

    认这几个名字（前缀统一，避免和别的应用撞车）：
    - `VOCAB_READER_HOSTED=1`            开托管模式（限额、共 key 提示）
    - `VOCAB_READER_DAILY_LIMIT=0`       每位访客每天几篇，`0`/不填 = 不限次
    - `VOCAB_READER_TRANSLATE_DAILY_LIMIT=0`  每位访客每天几次翻译请求，`0`/不填 = 不限次
    - `VOCAB_READER_PROVIDER=qwen`       用哪一家，不填按 qwen
    - `VOCAB_READER_API_KEY=sk-...`      密钥，填了才算配好
    - `VOCAB_READER_BASE_URL=...`        可选，兼容接口的地址
    - `VOCAB_READER_MODEL=...`           可选，模型名

    两个限额键还认**不带前缀的原名**（`daily_limit`、`translate_daily_limit`）：
    有的平台把密钥面板里的名字原样当环境变量注入，前缀那一列填的是 `translate_daily_limit`，
    只认带前缀的那份就会读到 0——V0.7.53 线上「设了却没生效」就是这条路。
    只放开这两个原因，不放开 `api_key` / `model` / `provider`：它们太通用，
    环境里撞名的概率远大于帮上忙的概率。
    """
    env = os.environ if environ is None else environ
    raw: dict = {}

    if _truthy(env.get(f"{ENV_PREFIX}HOSTED")):
        raw["hosted"] = True
    limit = ((env.get(f"{ENV_PREFIX}DAILY_LIMIT") or "").strip()
             or (env.get("daily_limit") or "").strip())
    if limit:
        raw["daily_limit"] = limit
    tlimit = ((env.get(f"{ENV_PREFIX}TRANSLATE_DAILY_LIMIT") or "").strip()
              or (env.get("translate_daily_limit") or "").strip())
    if tlimit:
        raw["translate_daily_limit"] = tlimit

    api_key = (env.get(f"{ENV_PREFIX}API_KEY") or "").strip()
    if not api_key:
        return raw  # 没密钥就当没配，别写出半截 [provider.x]

    name = (env.get(f"{ENV_PREFIX}PROVIDER") or "").strip() or "qwen"
    entry: dict = {"api_key": api_key}
    base_url = (env.get(f"{ENV_PREFIX}BASE_URL") or "").strip()
    model = (env.get(f"{ENV_PREFIX}MODEL") or "").strip()
    if base_url:
        entry["base_url"] = base_url
    if model:
        entry["model"] = model
    raw["llm"] = {"provider": name}
    raw["provider"] = {name: entry}
    return raw


def fingerprint(text: str) -> str:
    """访客标识只存指纹：日志/用量文件里不该出现真实 IP。"""
    digest = hashlib.sha256(text.strip().lower().encode("utf-8")).hexdigest()
    return digest[:16]


def _scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def toml_from_secrets(raw: dict, *, skip: tuple[str, ...] = ("hosted", "daily_limit")) -> str:
    """把平台 Secrets 的字典拼成 secrets.toml 文本。

    只认三层结构（`[llm]`、`[provider.名字]`、以及少量顶层开关），够覆盖
    `secrets.example.toml` 里的全部写法；更深的结构原样丢弃，而不是拼出坏文件。

    `llm` / `provider` 是保留表名：万一平台把它们传成了字符串（测试工具会这样），
    宁可不写这一项，也不能写出一行 `llm = "..."` 把配置读崩。
    """
    if not isinstance(raw, dict):
        return ""

    reserved = {"llm", "provider"}

    def is_section(value: object) -> bool:
        return isinstance(value, dict)

    lines: list[str] = []
    for key, value in raw.items():
        if key in skip or key in reserved or is_section(value):
            continue
        if isinstance(value, (dict, list, tuple)):
            continue
        lines.append(f"{key} = {_scalar(value)}")

    for table, section in raw.items():
        if not is_section(section):
            continue
        nested = {k: v for k, v in section.items() if is_section(v)}
        if nested:
            for name, inner in nested.items():
                lines.append("")
                lines.append(f"[{table}.{name}]")
                for key, value in inner.items():
                    if is_section(value) or isinstance(value, (list, tuple)):
                        continue
                    lines.append(f"{key} = {_scalar(value)}")
        else:
            lines.append("")
            lines.append(f"[{table}]")
            for key, value in section.items():
                if is_section(value) or isinstance(value, (list, tuple)):
                    continue
                lines.append(f"{key} = {_scalar(value)}")

    return ("\n".join(lines).strip() + "\n") if lines else ""


def adopt_secrets(raw: dict | None, target: Path | None = None) -> str:
    """托管平台上把 Secrets 落成 `secrets.toml`，让 config / cli 一行都不用改。

    返回一句给页面看的状态（空字符串 = 什么都没做）。
    **已存在目标文件时绝不覆盖**：本地那份是用户自己填的。
    """
    if not raw:
        return ""
    path = target or paths.SECRETS_FILE
    if path.exists():
        return ""
    text = toml_from_secrets(raw)
    if not text.strip():
        return ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:  # 只读文件系统：不拦启动，把话说清楚
        return f"没能把平台密钥写进 {path.name}（{exc}），这次可能只能用离线示例。"
    return f"已从平台 Secrets 生成 {path.name}，本次不涉及仓库。"


# ---------- 用量 ----------

def _usage_file(day: str, root: Path | None = None) -> Path:
    folder = Path(root) if root is not None else USAGE_DIR
    return folder / f"{day}.json"


def _read_usage(day: str, root: Path | None = None) -> dict[str, int]:
    path = _usage_file(day, root)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # 写坏了就从 0 数起，宁可多放行一次，也不要让人打不开页面
    if not isinstance(data, dict):
        return {}
    return {str(k): int(v) for k, v in data.items() if isinstance(v, (int, float))}


def _write_usage(day: str, data: dict[str, int], root: Path | None = None) -> None:
    path = _usage_file(day, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def used(visitor: str, *, day: str | None = None, root: Path | None = None) -> int:
    today = day or date.today().isoformat()
    return _read_usage(today, root).get(visitor, 0)


def consume(
    visitor: str,
    limit: int = DEFAULT_LIMIT,
    *,
    day: str | None = None,
    root: Path | None = None,
) -> Quota:
    """记一次并返回当前状态。超额时不累加，保证配额只会停在 limit。

    `limit <= 0` 表示不限次：照样记数（日志和用量文件还要看），但永不拦。
    """
    today = day or date.today().isoformat()
    data = _read_usage(today, root)
    current = data.get(visitor, 0)
    if limit <= 0:
        data[visitor] = current + 1
        _write_usage(today, data, root)
        return Quota(visitor=visitor, used=data[visitor], limit=0, day=today, granted=True)
    if current >= limit:
        return Quota(visitor=visitor, used=current, limit=limit, day=today, granted=False)
    data[visitor] = current + 1
    _write_usage(today, data, root)
    return Quota(visitor=visitor, used=data[visitor], limit=limit, day=today, granted=True)


TRANSLATE_PREFIX = "t:"


def translate_used(visitor: str, *, day: str | None = None, root: Path | None = None) -> int:
    """今天已经翻了几次（和「生成了几篇」分开记，不互相算数）。"""
    today = day or date.today().isoformat()
    return _read_usage(today, root).get(TRANSLATE_PREFIX + visitor, 0)


def consume_translate(
    visitor: str,
    limit: int = 0,
    *,
    times: int = 1,
    day: str | None = None,
    root: Path | None = None,
) -> Quota:
    """翻译前扣次数；`times` 是这一次要发几个请求（分篇整篇翻 = 篇数）。

    `limit <= 0` 表示不限：照样记数，但永不拦。**一次请求都不许发的情况**
    （剩 1 次却要发 3 次）整笔拒掉、一次也不扣——否则读者被扣了次数又没拿到译文。
    """
    key = TRANSLATE_PREFIX + visitor
    today = day or date.today().isoformat()
    data = _read_usage(today, root)
    current = data.get(key, 0)
    times = max(1, int(times))
    if limit <= 0:
        data[key] = current + times
        _write_usage(today, data, root)
        return Quota(visitor=visitor, used=data[key], limit=0, day=today, granted=True)
    if current + times > limit:
        return Quota(visitor=visitor, used=current, limit=limit, day=today, granted=False)
    data[key] = current + times
    _write_usage(today, data, root)
    return Quota(visitor=visitor, used=data[key], limit=limit, day=today, granted=True)
