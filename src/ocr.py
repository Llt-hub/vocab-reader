"""截图 / 照片 → 词表（V0.7.19）。

两步，各管一件事：

1. **读字**：视觉模型把图上的文字读成纯文本。只认字，不做判断。
2. **认词**：把那段文本交给 `src/importer.py` 里已经用了很久的粘贴解析器，
   剥序号、音标、词性、中文释义、词组。

为什么不合成一步（让视觉模型直接吐 JSON 词表）：合成一步要它同时做「认字」和
「判断哪个是目标词」，错一次就没人知道错在哪；拆开之后哪一步坏了改哪一步，
而第二步是纯本地、零花费、有测试的。代价是多一层文本，几乎不算钱。

失败时宁可返回空词表也不要猜：读错的词进了词表，用户会拿一个根本不认识的词
去生成文章，比「没读出来，请你补一行」难查得多。
"""

from __future__ import annotations

import base64
import io
import re
import time
from dataclasses import dataclass, field, replace
from typing import Callable

from . import config, pricing
from .importer import Dropped, describe_dropped, parse_pasted
from .llm import LLMError, OpenAICompatBackend

# 专做 OCR 与文档解析，是百炼里最便宜的一档（北京区 0.3 / 0.5 元每百万 tokens）。
# 不选通用视觉模型：这里的活是「把每个字认对」，判断力不值钱，单价才是。
OCR_MODEL = "qwen-vl-ocr"

# 一次请求的输出上限。一屏生词本 10–50 行、每行几十字，2048 够；4096 留余量，
# 显式上限只在真用到时才计费。
OCR_MAX_TOKENS = 4096

# 图片体积上限。手机截图 100–800 KB，压在 6 MB 之内既够用又能挡住误传的原图。
MAX_IMAGE_BYTES = 6 * 1024 * 1024

# 只要求「照抄」。别让它翻译、别让它总结——它一总结，词表就没了。
#
# 这句必须**一字不改**用官方那句。2026-12-19 实测：同一个模型，四种写法里只有
# 「Read all the text in the image.」与「识别图中的文字。」走的是纯文本识别任务
# （10/10 词全对，输出 250 字）；凡是加了额外约束的自造长句（哪怕只多一句
# 「不要输出坐标」），都被判成另一个任务，退回「x1,y1,x2,y2,置信度」的框坐标，
# 883 字里一个单词都没有。它不是不听指令，是只认这几个任务名。
#
# 推论：想约束它（别翻译、别加解释）不能写在 prompt 里，只能写在代码里——
# 见 `looks_like_boxes()`。中文和数字本来就由 importer 丢掉。
OCR_PROMPT = "Read all the text in the image."


_MIME_BY_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


@dataclass(slots=True)
class ImageRead:
    """一张图读下来的结果。`ok=False` 时 `message` 是给人看的一句话。"""

    ok: bool
    text: str = ""
    words: list[str] = field(default_factory=list)
    dropped: list[Dropped] = field(default_factory=list)
    message: str = ""
    elapsed: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: float | None = None

    def dropped_note(self, limit: int = 8) -> str:
        return describe_dropped(self.dropped, limit=limit)


_BOX_LINE = re.compile(r"^\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*\d+\s*$")


def looks_like_boxes(text: str) -> bool:
    """判断返回的是不是「框坐标」而不是文字。

    `qwen-vl-ocr` 在一部分任务下会回 `x1,y1,x2,y2,置信度` 一行一个框，看着像
    数字表格，一个字都没有。正常文本里偶尔也会有「1,2,3」这种行，所以用比例
    判断：非空行里超过一半是纯五元组数字行，就当它没读出文字。
    """
    lines = [line for line in (text or "").splitlines() if line.strip()]
    if len(lines) < 3:
        return False
    boxed = sum(1 for line in lines if _BOX_LINE.match(line))
    return boxed / len(lines) > 0.5


def sniff_mime(data: bytes) -> str:
    """按文件头判断图片类型。认不出返回空串——调用方据此拒绝，而不是瞎猜。

    不用 Pillow：多一个依赖只为了读四个字节不划算，而 `st.file_uploader` 本来
    就给了类型，这里只是兜底（有人会把 .jpg 改名成 .png）。
    """
    for magic, mime in _MIME_BY_MAGIC:
        if data.startswith(magic):
            return mime
    # WebP：RIFF....WEBP
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def shrink_to_fit(data: bytes, limit: int = MAX_IMAGE_BYTES) -> tuple[bytes, str]:
    """超过上限的图按比例缩到能送进去，返回 (图, 一句说明)。

    owner 的规则是「上传不设卡、只提示」：门开到 66 MB（`server.maxUploadSize`），
    但模型这一侧吃不下几十 MB 的图（token 按分辨率算，一张 700 万像素的原图能烧掉
    好几毛）。所以在这里做一件很小的事——**只在超限时**等比缩，缩到塞得进 6 MB 就停。
    正常截图（100–800 KB）一个字节都不动。

    没有 Pillow 就原样返回：Pillow 是 streamlit 的依赖，不是本项目的依赖
    （`requirements.txt` 仍然 0 直接依赖），拿不到时交给 `read_text()` 的硬闸说话。
    """
    if len(data) <= limit:
        return data, ""
    try:
        from PIL import Image
    except Exception:  # pragma: no cover - 没装 Pillow 的环境
        return data, ""

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        img = img.convert("RGB")
    except Exception:
        return data, ""

    out = data
    for _ in range(8):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88, optimize=True)
        out = buf.getvalue()
        if len(out) <= limit:
            break
        width, height = img.size
        if max(width, height) <= 320:  # 再缩就认不出字了，别缩了
            break
        img = img.resize((max(1, int(width * 0.8)), max(1, int(height * 0.8))), Image.LANCZOS)

    note = (
        f"原图 {len(data) / 1024 / 1024:.1f} MB，超过读图能吃的 "
        f"{limit / 1024 / 1024:.0f} MB，已等比缩成 {len(out) / 1024 / 1024:.1f} MB 再读"
        "（字会略糊一点，认错的字母可以自己改）"
    )
    if len(out) > limit:
        note += "；缩不下来了，最好裁成只有词表那一块"
    return out, note


def ocr_backend(cfg: config.LLMConfig) -> OpenAICompatBackend:
    """按同一个地址与密钥，换一个模型名建后端。

    不要求用户单独配一套 OCR 的 key：同一家（千问）的同一个 key 就能调，
    地址也不用变。温度不发（OCR 不需要随机性，发了反而可能被平台拒）。
    """
    return OpenAICompatBackend(
        replace(cfg, model=OCR_MODEL, max_tokens=OCR_MAX_TOKENS, temperature=None)
    )


def read_text(
    data: bytes,
    *,
    backend: OpenAICompatBackend,
    timeout: float = 60.0,
    network_retries: int = 1,
    sleep: Callable[[float], None] = time.sleep,
) -> ImageRead:
    """把一张图读成纯文本。永不抛异常。"""
    if not data:
        return ImageRead(ok=False, message="这张图是空的，换一张试试")
    if len(data) > MAX_IMAGE_BYTES:
        size = len(data) / 1024 / 1024
        limit = MAX_IMAGE_BYTES / 1024 / 1024
        return ImageRead(
            ok=False, message=f"图片 {size:.1f} MB，超过 {limit:.0f} MB 上限，先裁一下再传"
        )

    mime = sniff_mime(data)
    if not mime:
        return ImageRead(ok=False, message="认不出这是图片（支持 PNG / JPG / WebP）")

    payload = base64.b64encode(data).decode("ascii")
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{payload}"}},
                {"type": "text", "text": OCR_PROMPT},
            ],
        }
    ]

    started = time.monotonic()
    last: LLMError | None = None
    for attempt in range(max(0, network_retries) + 1):
        try:
            result = backend.chat(messages, timeout=timeout)
        except LLMError as exc:
            last = exc
            if not exc.retryable or attempt >= network_retries:
                break
            sleep(1.5 * (2**attempt))
            continue
        except Exception as exc:  # 后端之外的意外，也别把页面打红
            return ImageRead(
                ok=False,
                message=f"读图失败：意外的错误（{str(exc)[:120]}）",
                elapsed=time.monotonic() - started,
            )

        text = (result.text or "").strip()
        elapsed = time.monotonic() - started
        if not text:
            return ImageRead(ok=False, message="读图失败：模型没读出任何文字", elapsed=elapsed)
        if looks_like_boxes(text):
            # 极少数情况下它还是回了框坐标。与其让人对着一堆数字发愣，
            # 不如明说这一步没成，让他换张清楚的图或用粘贴框。
            return ImageRead(
                ok=False,
                message="读图失败：模型返回的是文字位置而不是文字内容，换一张试试",
                elapsed=elapsed,
            )

        usage = result.usage or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        price = pricing.load_prices().get(OCR_MODEL)
        return ImageRead(
            ok=True,
            text=text,
            elapsed=elapsed,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost=pricing.cost(price, prompt_tokens, completion_tokens),
        )

    detail = getattr(last, "message_zh", "") or "未知原因"
    return ImageRead(
        ok=False, message=f"读图失败：{detail}", elapsed=time.monotonic() - started
    )


def read_words(
    data: bytes,
    *,
    backend: OpenAICompatBackend,
    timeout: float = 60.0,
    network_retries: int = 1,
    sleep: Callable[[float], None] = time.sleep,
) -> ImageRead:
    """读字 + 认词。`words` 为空时 `ok=False`，`message` 说明卡在哪一步。"""
    got = read_text(
        data, backend=backend, timeout=timeout, network_retries=network_retries, sleep=sleep
    )
    if not got.ok:
        return got

    words, dropped = parse_pasted(got.text)
    got.words = words
    got.dropped = dropped
    if not words:
        got.ok = False
        got.message = "读出了文字，但里面没有一个像英文单词的东西——是不是图里没有词表？"
    return got
