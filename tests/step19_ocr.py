"""第 19 组：截图入口（V0.7.19）——全部离线，假后端，不花钱。

真请求的那部分没法进离线测试：判据（读对几成、几秒、几分）只能拿真图跑，
数据记在 docs/06。这里钉的是那些一改就会悄悄坏掉的地方：

1. 文件头判断：png / jpg / webp 认得出，别的认不出（宁可拒，别瞎猜）；
2. 框坐标识别：`x1,y1,x2,y2,置信度` 一行一个框时不能当正文；
3. 正常文本 → 词表：序号、音标、词性、中文释义、词组都不该进词表；
4. 空图 / 超大图 / 非图片：直接给一句人话，不发请求；
5. 可重试的错误重试一次，不可重试的错误不重试（省钱）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import ocr  # noqa: E402
from src.llm import ChatResult, LLMError  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
JPG = b"\xff\xd8\xff\xe0" + b"0" * 64
WEBP = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"0" * 64

APP_LIST_TEXT = """< 生词本·今日复习

2026年12月19日 已完成6/10

01 ambiguous /æmˈbɪɡjuːs/ adj. 模糊不清的；有歧义的
02 coherent /kəʊˈhɪərənt/ adj. 连贯的；条理清楚的
03 empirical /ɪmˈpɪrɪkl/ adj. 以经验为依据的；实证的
04 compensate /ˈkɒmpensət/ v. 补偿；弥补
05 reluctant /rɪˈlʌktənt/ adj. 不情愿的；勉强的
06 concede /kənˈsiːd/ v. 让步
give up 放弃
第 3 页
"""

BOX_TEXT = "\n".join(
    ["220,40,27,329,90", "158,94,21,247,90", "880,92,21,167,90", "84,142,17,35,90"]
)


class Fake:
    """假后端：按顺序吐出预设的结果，同时记下被调用了几次。"""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = 0

    def chat(self, messages, *, timeout=60.0, on_delta=None):
        self.calls += 1
        item = self.responses[min(self.calls - 1, len(self.responses) - 1)]
        if isinstance(item, Exception):
            raise item
        if item == "__EMPTY__":
            return ChatResult(text="", backend="fake", model="fake", usage={}, finish_reason="stop")
        return ChatResult(
            text=item,
            backend="fake",
            model="fake",
            usage={"prompt_tokens": 2134, "completion_tokens": 255},
            finish_reason="stop",
        )


def main() -> None:
    print("1) 文件头判断")
    assert ocr.sniff_mime(PNG) == "image/png"
    assert ocr.sniff_mime(JPG) == "image/jpeg"
    assert ocr.sniff_mime(WEBP) == "image/webp"
    assert ocr.sniff_mime(b"%PDF-1.7") == ""
    assert ocr.sniff_mime(b"") == ""
    print("   png/jpg/webp 认得出，pdf 与空串认不出")

    print("2) 框坐标识别")
    assert ocr.looks_like_boxes(BOX_TEXT) is True
    assert ocr.looks_like_boxes(APP_LIST_TEXT) is False
    # 正常文本里偶尔有数字行，不该被误判
    assert ocr.looks_like_boxes("ambiguous 模糊的\ncoherent 连贯的\n1,2,3") is False
    print("   框坐标判得出，正常文本不误判")

    print("3) 正常文本 → 词表")
    got = ocr.read_words(PNG, backend=Fake(APP_LIST_TEXT))
    assert got.ok is True
    assert got.words == ["ambiguous", "coherent", "empirical", "compensate", "reluctant", "concede"], got.words
    assert got.cost is not None and got.cost < 0.002, got.cost
    dropped = [d.raw for d in got.dropped]
    assert any("give up" in raw for raw in dropped), dropped
    print(f"   6 个词（音标/释义/词组/页码全被挡掉），本张约 {got.cost * 100:.2f} 分")

    print("4) 该拒的直接拒，一个请求都不发")
    empty = Fake(APP_LIST_TEXT)
    r = ocr.read_words(b"", backend=empty)
    assert r.ok is False and "空" in r.message and empty.calls == 0
    r = ocr.read_words(b"%PDF-1.7 not an image", backend=empty)
    assert r.ok is False and "认不出" in r.message and empty.calls == 0
    big = Fake(APP_LIST_TEXT)
    r = ocr.read_words(PNG + b"0" * (ocr.MAX_IMAGE_BYTES + 1), backend=big)
    assert r.ok is False and "上限" in r.message and big.calls == 0
    print("   空图 / 非图片 / 6 MB 以上：0 请求")

    print("5) 框坐标不猜")
    boxed = Fake(BOX_TEXT)
    r = ocr.read_words(PNG, backend=boxed)
    assert r.ok is False and "位置" in r.message and boxed.calls == 1
    print("   返回框坐标时报「没读出文字」，不把数字当词表")

    print("6) 空正文 / 无英文单词")
    r = ocr.read_words(PNG, backend=Fake("__EMPTY__"))
    assert r.ok is False and "没读出任何文字" in r.message
    r = ocr.read_words(PNG, backend=Fake("第 3 页\n今天要背的："))
    assert r.ok is False and "没有一个像英文单词" in r.message
    print("   两种都给人话，不留空词表")

    print("7) 重试策略")
    transient = LLMError("net", "连不上", "查网络", retryable=True)
    flaky = Fake(transient, APP_LIST_TEXT)
    r = ocr.read_words(PNG, backend=flaky, sleep=lambda _s: None)
    assert r.ok is True and flaky.calls == 2
    fatal = LLMError("bad_request", "模型名写错了", "改模型名", retryable=False)
    hard = Fake(fatal, APP_LIST_TEXT)
    r = ocr.read_words(PNG, backend=hard, sleep=lambda _s: None)
    assert r.ok is False and hard.calls == 1
    print("   可重试的重试一次（共 2 次），不可重试的只发 1 次")

    print("8) 手写笔记：△ 被读成 D 也必须能提出词")
    # 真图（06 §2.40）：每行一个 △，OCR 读成 D，修好前一张 10 词的笔记只活下来 1 个
    HANDNOTE = """No. Date.
D guild n. 同一工作、共理或目标的协会
D vice n. 反对（黄赌毒罪）的
like a bad habit）pref. 行为准则，法规
D code n. 码，代码
D collect v. 收集，收纳
D affair n. 事，事情
D plot n. 故事情节
D sort v. 分类，整理，分类处理
"""
    r = ocr.read_words(PNG, backend=Fake(HANDNOTE))
    assert r.ok is True
    assert r.words == ["guild", "vice", "code", "collect", "affair", "plot", "sort"], r.words
    print(f"   7 个词全提出来：{', '.join(r.words)}（注释那行的词组被挡掉）")

    print("9) 超限的图先等比缩小，正常图一个字节都不动")
    small = PNG
    same, note = ocr.shrink_to_fit(small)
    assert same == small and note == "", "正常图不该被重编码"
    # 用很小的 limit 模拟「超过 6 MB」：真造一张 7 MB 的图太慢，判据一样
    try:
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (900, 700), "white").save(buf, format="PNG")
        picture = buf.getvalue()
    except Exception:
        picture = b""
    if picture:
        squeezed, note = ocr.shrink_to_fit(picture, limit=len(picture) // 2)
        assert note and "缩" in note, note
        assert len(squeezed) <= len(picture) // 2, (len(squeezed), len(picture))
        print(f"   {len(picture)/1024:.0f} KB → {len(squeezed)/1024:.0f} KB，说明：{note[:40]}…")
    else:
        print("   没有 Pillow，跳过（线上 Pillow 是 streamlit 的依赖，一定有）")

    print("\n全部通过")


if __name__ == "__main__":
    main()
