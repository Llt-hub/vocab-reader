"""step16：生成记录的解析、日期分组与按词找回（全离线）。

用临时目录造三篇结构真实的记录，验证界面「历史」页依赖的四件事：
能解析、按日期分组且新在前、按词表里的词能找到、词表里没有但正文里有的也能找到并排在后面。
不碰网络、不碰真 `data/records`。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import records  # noqa: E402

REC_A = """# 2026-12-17 · 3 词 · CET4

- 来源：离线示例，非本次生成
- 后端：demo_static / offline-example.txt
- 覆盖率：67%（2/3）
- 缺失词：coherent
- 生成轮数：1
- 参数：level=CET4，genre=说明
- 词表：ambiguous, feasible, coherent

## 正文

Studies about **ambiguous** claims are rarely simple.
"""

REC_B = """# 2026-12-18 · 2 词 · AUTO

- 来源：真实接口
- 后端：openai_compat / qwen3.8-flash
- 覆盖率：100%（2/2）
- 缺失词：无
- 生成轮数：2
- 参数：level=AUTO，genre=说明
- 词表：legitimate, compensate

## 正文

A **legitimate** concern was raised, and the team had to compensate for it.
"""

REC_C = """# 2026-12-18 · 1 词 · AUTO

- 来源：真实接口
- 后端：openai_compat / qwen3.8-flash
- 覆盖率：100%（1/1）
- 缺失词：无
- 词表：vivid

## 正文

The sky was vivid, and the description was vivid too.
"""


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "20261217-090000.md").write_text(REC_A, encoding="utf-8")
        (folder / "20261218-101500.md").write_text(REC_B, encoding="utf-8")
        (folder / "20261218-120000.md").write_text(REC_C, encoding="utf-8")
        # 干扰项：名字不合规、没有标题的旧文件，必须被静默跳过而不是让界面崩
        (folder / "note.md").write_text("# 随手记\n", encoding="utf-8")
        (folder / "20261219-080000.md").write_text("没有标题的一坨文本\n", encoding="utf-8")

        metas = records.scan(folder)
        assert [m.stem for m in metas] == [
            "20261218-120000", "20261218-101500", "20261217-090000",
        ], [m.stem for m in metas]
        print("1) 扫描：跳过坏文件，新→旧排序")

        a = [m for m in metas if m.time == "090000"][0]
        assert a.words == ["ambiguous", "feasible", "coherent"], a.words
        assert abs(a.coverage - 0.67) < 1e-9, a.coverage
        assert a.missed == ["coherent"], a.missed
        assert a.level == "CET4", a.level
        assert a.when() == "2026-12-17 09:00", a.when()
        print("2) 解析：词表 / 覆盖率 / 缺失词 / 水平 / 时间都对")

        b = [m for m in metas if m.time == "101500"][0]
        assert b.missed == [], "「无」应解析成空列表"
        assert abs(b.coverage - 1.0) < 1e-9
        print("3) 「缺失词：无」不会变成 ['无']")

        groups = records.group_by_date(metas)
        assert [d for d, _ in groups] == ["2026-12-18", "2026-12-17"], groups
        assert [len(rows) for _, rows in groups] == [2, 1], groups
        print("4) 日期分组：两天两组，18 号两篇、17 号一篇")

        hit = records.search(metas, "FEAS")
        assert [m.stem for m in hit] == ["20261217-090000"], [m.stem for m in hit]
        print("5) 按词表的词找回：大小写与部分匹配都认")

        hit = records.search(metas, "sky")
        assert [m.stem for m in hit] == ["20261218-120000"], [m.stem for m in hit]
        print("6) 词表里没有、正文里有的词也能找到")

        hit = records.search(metas, "vivid")
        assert [m.stem for m in hit][0] == "20261218-120000"
        # 「a」三篇正文里都有；词表里含 a 的两篇（ambiguous / legitimate）必须排在
        # 只在正文里出现的那篇（vivid 那篇）前面，组内仍按时间倒序
        hit = records.search(metas, "a")
        assert [m.stem for m in hit] == [
            "20261218-101500", "20261217-090000", "20261218-120000",
        ], [m.stem for m in hit]
        print("7) 命中的排前面：词表命中优先于正文命中，组内保持时间倒序")

        assert records.search(metas, "  ") == metas
        print("8) 空查询等于不过滤")

        body = records.body(REC_B)
        assert not body.startswith("# "), body[:20]
        assert body.startswith("- 来源："), body[:20]
        assert "## 正文" in body and "legitimate" in body
        assert records.body("没有标题的文本\n").startswith("没有标题")
        print("9) 去掉标题行：折叠标题已经写了日期，正文里不再来一个大标题")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
