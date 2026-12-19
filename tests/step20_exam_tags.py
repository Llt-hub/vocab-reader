"""阶段 8（考试标签）验收脚本：tags.json 索引与「这批词里几个是四六级词」。

全部离线：自己造一个小 tags.json 与一小段 stardict.csv，不依赖仓库里那份数据、
不联网、不花 token。跑完读一次真文件（存在才读）做冒烟。
"""

from __future__ import annotations

import csv
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import lexicon  # noqa: E402
from tools import build_tags  # noqa: E402

TAGS = {
    "source": "test",
    "cet4": ["abandon", "Coherent", "run"],
    "cet6": ["abandon", "ambiguous", "coherent"],
}


def write_tags(tmp: Path, payload: object) -> Path:
    path = tmp / "tags.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def main() -> int:
    print("1) 索引缺失 / 坏掉时安静降级")
    assert lexicon.exam_tags(Path("__no_such_tags__.json")) is None
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "tags.json"
        bad.write_text("{不是 json", encoding="utf-8")
        assert lexicon.exam_tags(bad) is None, "坏文件必须当作没有，而不是抛异常"
        empty = write_tags(Path(tmp), {"source": "test", "cet4": [], "cet6": []})
        assert lexicon.exam_tags(empty) is None, "全空也当作没有（否则界面上会是『0 个』的噪音）"
    print("  [ok] 缺失 / 解析失败 / 全空 → None")

    print("2) 正常加载与大小写归一")
    with tempfile.TemporaryDirectory() as tmp:
        tags = lexicon.exam_tags(write_tags(Path(tmp), TAGS))
        assert tags is not None
        assert isinstance(tags["cet4"], frozenset)
        assert "coherent" in tags["cet4"] and "Coherent" not in tags["cet4"], "词名统一小写存"
        assert tags["cet6"] == frozenset({"abandon", "ambiguous", "coherent"})
    print("  [ok] frozenset、全部小写")

    print("3) exam_tag_counts：只数在表里的，不把『没标签』当负例")
    with tempfile.TemporaryDirectory() as tmp:
        tags = lexicon.exam_tags(write_tags(Path(tmp), TAGS))
        counts = lexicon.exam_tag_counts(["Abandon", "coherent", "zebra", "China", ""], tags)
        assert counts["cet4"] == 2, f"cet4 应为 2，实际 {counts}"
        assert counts["cet6"] == 2, f"cet6 应为 2，实际 {counts}"
        # zebra / China 不在任何表里，也不该出现在返回值的负数、也不是错误
        assert set(counts) == {"cet4", "cet6"}
        assert lexicon.exam_tag_counts([], tags) == {"cet4": 0, "cet6": 0}
        assert lexicon.exam_tag_counts(["", "  "], tags) == {"cet4": 0, "cet6": 0}
    print("  [ok] 大小写不敏感、空输入不炸、键固定为 EXAM_KEYS")

    print("4) build_tags.collect：白名单过滤 + untagged 计数")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "stardict.csv"
        with src.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["word", "phonetic", "tag"])
            writer.writeheader()
            writer.writerow({"word": "abandon", "phonetic": "ə'bændən", "tag": "cet4 cet6 ky"})
            writer.writerow({"word": "Coherent", "phonetic": "", "tag": "cet4 cet6"})
            writer.writerow({"word": "zebra", "phonetic": "", "tag": ""})
            writer.writerow({"word": "notinlexicon", "phonetic": "", "tag": "cet4"})
        keep = {"abandon", "coherent", "zebra"}
        buckets, untagged = build_tags.collect(src, keep, ("cet4", "cet6"))
        assert buckets["cet4"] == {"abandon", "coherent"}, buckets
        assert buckets["cet6"] == {"abandon", "coherent"}, buckets
        assert untagged == 1, f"zebra 没有任何标签，应为 1，实际 {untagged}"
    print("  [ok] 不在词库里的词被丢掉；untagged 只数词库内的无标签词")

    print("5) 仓库里那份真索引的冒烟（存在才查）")
    real = ROOT / "data" / "lexicon" / "tags.json"
    if real.exists():
        payload = json.loads(real.read_text(encoding="utf-8"))
        tags = lexicon.exam_tags(real)
        assert tags is not None
        assert len(tags["cet6"]) > 4000 and len(tags["cet4"]) > 3000, "四六级词数不合常理"
        assert payload["untagged_words"] > 0, "note 里必须交代有多少词没标签"
        counts = lexicon.exam_tag_counts(
            ["abandon", "ambiguous", "coherent", "naive", "genuine"], tags
        )
        print(f"  [ok] cet4 {len(tags['cet4'])} 词 / cet6 {len(tags['cet6'])} 词；"
              f"样例命中 {counts}；无标签 {payload['untagged_words']} 词")
    else:
        print("  [skip] data/lexicon/tags.json 不存在（tools/build_tags.py 还没跑）")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
