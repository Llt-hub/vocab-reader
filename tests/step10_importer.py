"""阶段 1 第 10 步验收：粘贴词表解析（importer）。

验收口径不是"能跑通"，而是**丢掉的东西能说出来**：每条不要的内容都要带原因与行号，
不做静默过滤。用例直接照着真实笔记的脏样子写。

全部离线，不发请求。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import cli, importer

# 一份混合了各种写法的真实笔记（序号 / 中文释义 / 括号 / 词性 / 大小写 / 重复 / 词组 / 中文行）
NOTE = """\
词汇积累 2026-12-16
1. abandon 放弃
2) ABANDON
3、ambiguous（adj. 模糊的）
4. compensate - v. 补偿
5）coherent adj. 连贯的
give up 放弃
实证的 empirical
naive, lasting; genuine
7. feasible	可行的
8. 这一步只有中文
9. aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
10. Ambiguous
"""


def main() -> int:
    print("1) 真实笔记：各种写法都能认出来")
    words, dropped = importer.parse_pasted(NOTE)
    assert words == [
        "abandon", "ambiguous", "compensate", "coherent",
        "empirical", "naive", "lasting", "genuine", "feasible",
    ], words
    print(f"  [ok] 解析出 {len(words)} 个词：{', '.join(words)}")

    print("2) 丢掉的东西必须带原因")
    reasons = {d.raw: d.reason for d in dropped}
    assert "重复" in reasons["ABANDON"], reasons
    assert "词组" in reasons["give up 放弃"], reasons
    assert "只有中文" in reasons["这一步只有中文"], reasons
    assert "太长" in reasons[[k for k in reasons if k.startswith("aaaa")][0]], reasons
    assert "重复" in reasons["Ambiguous"], reasons
    print(f"  [ok] {len(dropped)} 条被丢，且都说了为什么")
    for d in dropped:
        print(f"       {d.describe()}")

    print("3) 一行多个词：逗号 / 顿号 / 分号 / 制表符")
    many, none = importer.parse_pasted("naive, lasting、genuine；feasible\tcoherent")
    assert many == ["naive", "lasting", "genuine", "feasible", "coherent"], many
    assert none == [], none
    print(f"  [ok] 五个词一行也能拆开，且没有任何丢弃 → {many}")

    print("4) 词性标注不会被当成目标词")
    for line in ("abandon v. 放弃", "abandon vt. 放弃", "abandon - v 放弃", "ambiguous adj 模糊"):
        got, _d = importer.parse_pasted(line)
        assert got == [line.split()[0].lower()], (line, got)
    print("  [ok] v./vt./adj 都被识别为释义的一部分，不计入词表")

    print("5) 三种序号前缀都去掉")
    for line in ("1. naive", "(2) naive", "（3）naive", "4、naive", "[5] naive"):
        got, _d = importer.parse_pasted(line)
        assert got == ["naive"], (line, got)
    print("  [ok] 1. / (2) / （3） / 4、 / [5] 全部去掉")

    print("6) 词组明确拒绝，而不是只取第一个词")
    got, dropped = importer.parse_pasted("take off 起飞")
    assert got == [], got
    assert len(dropped) == 1 and "词组" in dropped[0].reason
    print(f"  [ok] take off → 整条丢弃并说明：{dropped[0].reason}")

    print("7) 空输入不抛异常，交给上层报错")
    assert importer.parse_pasted("") == ([], [])
    assert importer.parse_pasted("\n\n  \n") == ([], [])
    try:
        cli.parse_words("")
    except cli.CliError as exc:
        assert "没有解析出任何单词" in str(exc)
        print(f"  [ok] 空输入由 cli 报错：{exc.message}")
    else:
        raise AssertionError("空输入应当报 CliError")

    print("8) CLI 接线：丢弃清单会交到调用方手上，并且顺序与去重都对")
    seen: list = []
    words, source = cli.parse_words("1. naive\nnaive\n2. lasting", on_dropped=seen.extend)
    assert words == ["naive", "lasting"], words
    assert len(seen) == 1 and "重复" in seen[0].reason, seen
    assert source == cli.SOURCE_PASTE, source
    print(f"  [ok] 词表 {words}；重复那条通过回调交出：{seen[0].describe()}")

    print("9) 文件输入与命令行输入走同一条解析")
    tmp = Path(__file__).resolve().parent / ".tmp_records"
    tmp.mkdir(exist_ok=True)
    path = tmp / "words_note.txt"
    path.write_text(NOTE, encoding="utf-8")
    from_file, source = cli.parse_words(str(path))
    from_text, _ = cli.parse_words(NOTE)
    assert from_file == from_text
    assert source == cli.SOURCE_MANUAL, source
    print(f"  [ok] 同一个文件按路径传入解析结果一致（来源标记 {source}）")

    print("10) 带音标的词条（从词典 App 复制的真实格式）不再被当成词组")
    # 这是 owner 实际粘过的样子：斜杠音标紧贴词性，释义用逗号分开
    DICTIONARY = """\
1. ambiguous /æmˈbɪgjuəs/adj. 模糊不清的，模棱两可的
2. arbitrary /ˈɑːbɪtrəri/adj. 随意的，武断的
3. coherent /kəʊˈhɪərənt/adj. 连贯的，条理清晰的
4. compensate /ˈkɒmpenseɪt/v. 补偿，弥补
7. constitute /ˈkɒnstɪtjuːt/v. 构成，组成
8. controversy /ˈkɒntrəvɜːsi/n. 争论，争议
9. deteriorate /dɪˈtɪəriəreɪt/v. 恶化，变坏
10. diminish /dɪˈmɪnɪʃ/v. 减少，降低
11. eliminate /ɪˈlɪmɪneɪt/v. 消除，除去
"""
    got, drops = importer.parse_pasted(DICTIONARY)
    assert got == [
        "ambiguous", "arbitrary", "coherent", "compensate", "constitute",
        "controversy", "deteriorate", "diminish", "eliminate",
    ], got
    assert drops == [], [d.describe() for d in drops]
    print(f"  [ok] 9 个词全解析出来，0 条丢弃（释义里的中文片段不再算丢弃）")

    print("11) 音标的三种写法都剥掉")
    cases = {
        "abandon [əˈbændən] n. 放弃": "abandon",
        "feasible (ˈfiːzəbl) adj. 可行的": "feasible",
        "naive  naɪˈiːv adj. 天真的": "naive",       # 没有分隔符的裸音标
        "diminish/dɪˈmɪnɪʃ/v. 减少": "diminish",     # 词与音标之间没空格
        "coherent /kəʊˈhɪərənt/ adj. 连贯的": "coherent",
    }
    for line, expect in cases.items():
        got, drops = importer.parse_pasted(line)
        assert got == [expect], (line, got, [d.reason for d in drops])
    print(f"  [ok] 斜杠 / 方括号 / 圆括号 / 裸音标 / 无空格，五种都能认回单词")

    print("12) 括号里的中文释义与词性必须保留（别把释义一起剥了）")
    got, drops = importer.parse_pasted("abandon（放弃）\ncoherent（adj. 连贯的）")
    assert got == ["abandon", "coherent"], got
    assert drops == [], [d.describe() for d in drops]
    print("  [ok] （放弃）与（adj. 连贯的）都没造成错误丢弃")

    print("13) 项目符号被读成单个字母时不能把整行判成词组")
    # 手写笔记每行开头一个 △，OCR 把 △ 读成 D（还有 ○→O、□→A 的读法），
    # 于是「D guild n. 同一工作」成了两个英文词、整行被当词组丢掉。
    # 实测一张 10 个目标词的笔记只活下来 1 个（06 §2.40）。
    got, drops = importer.parse_pasted(
        "D guild n. 同一工作\n"
        "D vice n. 反对（黄赌毒罪）的\n"
        "D code n. 码，代码\n"
        "O sort v. 分类，整理\n"
        "A plot n. 故事情节\n"
    )
    assert got == ["guild", "vice", "code", "sort", "plot"], got
    print(f"  [ok] 段首单字母被剥掉，5 个词全部留下 → {', '.join(got)}")

    print("14) 真词组不因为剥单字母而变成单词")
    for line in ("a good habit 好习惯", "I am here", "give up 放弃"):
        got, drops = importer.parse_pasted(line)
        assert got == [], (line, got)
        assert any("词组" in d.reason for d in drops), (line, [d.reason for d in drops])
    print("  [ok] a good habit / I am here / give up 仍被判成词组，不会只取后半截")

    print("15) 词条行：单词 + 音标 + 一长串英文释义，只取行首那个词")
    # 课本与背词 App 的词条行是这个形状（06 §2.47）。剥掉音标后还剩七八个英文词，
    # 整行会被判成词组丢掉——词明明在行首，却被英文释义连累。
    cases = {
        "automotive /ˌɔːtəˈmɒtɪv/ a. connected with vehicles which are driven by engines 汽车的": "automotive",
        "loop /lʌp/ n. a shape like a curve or circle made by a line curving right round and crossing itself 环形": "loop",
        "clog [klɒɡ] v. to block something or to become blocked (使)阻塞,堵塞": "clog",
        "spotlight /ˈspɒtlaɪt/n. attention from newspapers, television and the public 媒体和公众注意": "spotlight",
    }
    for line, expect in cases.items():
        got, drops = importer.parse_pasted(line)
        assert got == [expect], (line, got, [d.reason for d in drops])
    print("  [ok] 4 个词条行都只认行首那个词，后面的英文释义不会把整行判成词组")

    print("16) 词条行规则不碰真词组")
    for line in ("take off /teɪk ɒf/ 起飞", "listen to /ˈlɪsn tuː/ 听"):
        got, drops = importer.parse_pasted(line)
        assert got == [], (line, got)
        assert any("词组" in d.reason for d in drops), (line, [d.reason for d in drops])
    print("  [ok] take off / listen to 带音标也仍是词组，不会被截成 take / listen")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
