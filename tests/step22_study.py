"""阶段 22（背单词 L1）验收脚本：词书、词池、批次、事件流水。

全部离线：自己造小词书与小事件文件，跑在临时目录里，
绝不往真的 data/study/events.jsonl 写一行（step11/step12 踩过这个坑）。
真词书只在最后读一次（存在才读）做冒烟。
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import lexicon, study  # noqa: E402
from tools import build_wordbook  # noqa: E402

BOOK = {
    "source": "test",
    "book": "cet4",
    "label": "四级词集",
    "tagged": 6,
    "count": 5,
    "excluded": {"proper_noun": 1},
    "note": "测试词书",
    "words": ["abandon", "coherent", "genuine", "naive", "tentative"],
}


def write_book(tmp: Path, payload: object, name: str = "cet4.json") -> Path:
    path = tmp / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def main() -> int:
    print("1) 词书加载：缺失 / 坏文件 / 空表都安静降级")
    assert study.load_wordbook("cet4", Path("__no_such_book__.json")) is None
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "cet4.json"
        bad.write_text("{不是 json", encoding="utf-8")
        assert study.load_wordbook("cet4", bad) is None, "坏文件必须当作没有，而不是抛异常"
        empty = write_book(Path(tmp), {**BOOK, "words": []})
        assert study.load_wordbook("cet4", empty) is None, "空词书等于没有"
    print("  [ok] 缺失 / 解析失败 / 空词表 → None")

    print("2) 词书加载：字段与归一")
    with tempfile.TemporaryDirectory() as tmp:
        book = study.load_wordbook("cet4", write_book(Path(tmp), {**BOOK, "words": ["Abandon", "coherent "]}))
        assert book is not None
        assert book.words == ("abandon", "coherent"), book.words
        assert book.label == "四级词集" and book.tagged == 6
        assert book.excluded == {"proper_noun": 1}
        assert len(book) == 2
    print("  [ok] 词名小写去空白、len(book) = 词数")

    print("3) 词池：内置 + 用户自贴，去重保序，用户词不被挤掉")
    pool = study.pool_from_sources(["abandon", "coherent"], ["  Coherent ", "well-known", "", "naive"])
    assert pool == ["abandon", "coherent", "well-known", "naive"], pool
    assert study.pool_from_sources([], []) == []
    assert study.pool_from_sources(["a", "b", "c"], limit=2) == ["a", "b"]
    print(f"  [ok] {pool}")

    print("4) 按词频排序：常用在前，没有排名的垫底且保持相对顺序")
    ranks = {"abandon": 3000, "coherent": 5000, "naive": 9000}
    ordered = study.order_by_frequency(["naive", "well-known", "abandon", "coherent", "up-to-date"], ranks)
    assert ordered == ["abandon", "coherent", "naive", "well-known", "up-to-date"], ordered
    print(f"  [ok] {ordered}")

    print("5) pick_batch：待学优先，已认识垫底")
    full = ["w1", "w2", "w3", "w4", "w5", "w6", "w7", "w8", "w9", "w10"]
    summary = {f"w{i}": {"last": "known"} for i in range(1, 7)}
    picked = study.pick_batch(full, 4, summary=summary, rng=random.Random(7))
    assert len(picked) == 4
    assert set(picked) == {"w7", "w8", "w9", "w10"}, f"待学的有 4 个，必须全取，实际 {picked}"
    print(f"  [ok] 6 个已认识时，4 个待学一个不落：{sorted(picked)}")

    print("6) pick_batch：池子不够 / 边界")
    mixed = study.pick_batch(["a", "b", "c"], 3, summary={"a": {"last": "known"}}, rng=random.Random(1))
    assert sorted(mixed) == ["a", "b", "c"], "池子只有 3 个、要 3 个，全给"
    assert study.pick_batch(full, 0) == []
    assert study.pick_batch([], 5) == []
    assert len(study.pick_batch(full, 99)) == len(full), "要的比池子多，就给整个池子"
    print("  [ok] n=0 / 空池 / n > 池长 都不炸")

    print("7) pick_batch：不认识的不排前面，但一定留在待学里")
    summary = {f"w{i}": {"last": "unknown"} for i in range(1, 4)}
    summary.update({f"w{i}": {"last": "known"} for i in range(4, 11)})
    seen = set()
    for seed in range(30):
        got = study.pick_batch(full, 3, summary=summary, rng=random.Random(seed))
        seen |= set(got)
        assert not (set(got) & {f"w{i}" for i in range(4, 11)}), "待学够 3 个时不该动用已认识的"
    assert {"w1", "w2", "w3"} <= seen
    a = study.pick_batch(full, 5, summary=summary, rng=random.Random(3))
    b = study.pick_batch(full, 5, summary=summary, rng=random.Random(3))
    assert a == b, "同一个 seed 必须给出同一批（可复现）"
    print("  [ok] 不认识+没学过都算待学、不同 seed 顺序会变、同 seed 可复现")

    print("8) EventLog：追加、读回、跳过坏行")
    with tempfile.TemporaryDirectory() as tmp:
        log = study.EventLog(Path(tmp) / "study" / "events.jsonl")
        assert log.read_all() == [], "文件不存在时是空列表，不是错误"
        assert log.summarize() == {}
        ts = datetime(2026, 12, 19, 10, 30, 0)
        log.append("Abandon", "b1", result="unknown", ts=ts)
        log.append("abandon", "b1", result="known", ts=ts)
        log.append("coherent", "b2", result="known", ts=ts)
        rows = log.read_all()
        assert len(rows) == 3, rows
        assert rows[0]["word_id"] == "abandon" and rows[0]["result"] == "unknown"
        assert rows[0]["event_ts"].startswith("2026-12-19")
        assert set(rows[0]) == {"word_id", "batch_id", "event_ts", "result", "context"}
        assert rows[0]["context"] == "study"

        with log.path.open("a", encoding="utf-8") as handle:
            handle.write("{坏行\n")
            handle.write('{"word_id": "x", "result": "maybe"}\n')
        assert len(log.read_all()) == 3, "坏行和非 known/unknown 的行都要跳过"

        stats = log.summarize()
        # V0.7.46 起汇总按四档计数（hard / easy 为 0 也要在，界面上直接取这几把键）
        assert stats["abandon"] == {
            "unknown": 1,
            "hard": 0,
            "known": 1,
            "easy": 0,
            "last": "known",
            "last_ts": rows[1]["event_ts"],
        }
        assert stats["coherent"]["last"] == "known"
        assert log.batch_stats("b1") == {"total": 2, "unknown": 1, "hard": 0, "known": 1, "easy": 0}
        assert log.batch_stats("nope") == {"total": 0, "unknown": 0, "hard": 0, "known": 0, "easy": 0}
        print(f"  [ok] {len(rows)} 行读回、坏行跳过、汇总 {stats['abandon']}")

    print("8b) EventLog.pending：跨批次累计「不认识」，标了认识就出池，最久没碰的在前")
    with tempfile.TemporaryDirectory() as tmp:
        log = study.EventLog(Path(tmp) / "events.jsonl")
        assert log.pending() == [], "没有流水时是空池"
        day = datetime(2026, 12, 19, 8, 0, 0)
        # 第一轮：a、b 不认识，c 认识
        log.append("a", "b1", result="unknown", ts=day.replace(hour=8, minute=0))
        log.append("b", "b1", result="unknown", ts=day.replace(hour=8, minute=1))
        log.append("c", "b1", result="known", ts=day.replace(hour=8, minute=2))
        assert log.pending() == ["a", "b"], log.pending()
        # 第二轮：a 又不认识（时刻刷新，排到后面）、c 改口说不认识（新入池）、d 也是
        log.append("a", "b2", result="unknown", ts=day.replace(hour=9, minute=0))
        log.append("c", "b2", result="unknown", ts=day.replace(hour=9, minute=1))
        log.append("d", "b2", result="unknown", ts=day.replace(hour=9, minute=2))
        assert log.pending() == ["b", "a", "c", "d"], log.pending()
        assert log.pending(limit=2) == ["b", "a"], "超上限先取最久没碰的"
        assert len(log.pending()) == len(set(log.pending())), "同一个词只能出现一次"
        # 第三轮把 b 点成认识：跨批次也要立刻出池
        log.append("b", "b3", result="known", ts=day.replace(hour=10, minute=0))
        assert log.pending() == ["a", "c", "d"], log.pending()
        # 坏行不影响累计口径
        with log.path.open("a", encoding="utf-8") as handle:
            handle.write("{坏行\n")
        assert log.pending() == ["a", "c", "d"], log.pending()
        print(f"  [ok] 两轮去重后 4 个、标认识立刻出池、limit 取最久没碰的、坏行不影响")

    print("9) EventLog：非法输入当场报错，不做静默容错")

    print("8c) BatchLog：批次计划落盘、latest 取最近一批、超 6 小时不续")
    with tempfile.TemporaryDirectory() as tmp:
        slog = study.BatchLog(Path(tmp) / "study" / "batches.jsonl")
        assert slog.read_all() == [] and slog.latest() is None, "没有批次时返回 None"
        now = datetime(2026, 12, 19, 10, 0, 0).astimezone()
        slog.start("b1", ["Abandon", "coherent ", ""], book="cet4", ts=now)
        row = slog.latest(now=now)
        assert row and row["batch_id"] == "b1" and row["words"] == ["abandon", "coherent"], row
        assert row["book"] == "cet4" and row["started_at"].startswith("2026-12-19T10:00")
        # 6 小时内还能续，超过就不续
        assert slog.latest(now=now.replace(hour=15, minute=59)) is not None
        assert slog.latest(now=now.replace(hour=16, minute=1)) is None, "超过 6 小时必须当作没有"
        # 第二批覆盖第一批：永远只续最近那一批
        slog.start("b2", ["naive"], ts=now.replace(hour=11))
        assert slog.latest(now=now.replace(hour=12))["batch_id"] == "b2"
        # 空批次拒绝、坏行跳过、时间戳读不出当作过期
        try:
            slog.start("b3", ["  "])
        except ValueError:
            pass
        else:
            raise AssertionError("空批次应当拒绝")
        with slog.path.open("a", encoding="utf-8") as handle:
            handle.write("{坏行\n")
        assert slog.latest(now=now.replace(hour=12))["batch_id"] == "b2", "坏行不该影响取最近一批"
        bad = Path(tmp) / "bad.jsonl"
        bad.write_text('{"batch_id": "b9", "words": ["x"], "started_at": "昨天"}\n', encoding="utf-8")
        assert study.BatchLog(bad).latest(now=now) is None, "时间戳解析不了就当作过期"
        print("  [ok] 落盘归一、latest 只取最近、6 小时边界、空批次拒绝、坏行与坏时间戳都安全降级")

    print("8d) BatchLog.attach：批次补上「生成过哪一篇」，恢复回来就知道")
    with tempfile.TemporaryDirectory() as tmp:
        slog = study.BatchLog(Path(tmp) / "batches.jsonl")
        now = datetime(2026, 12, 19, 10, 0, 0).astimezone()
        slog.start("b1", ["abandon", "breeze"], book="cet4", ts=now)
        slog.start("b2", ["naive"], ts=now.replace(hour=11))
        assert slog.attach("b9", record="x.md") is None, "找不到这一批就不写"
        assert len(slog.read_all()) == 2, "找不到批次不能顺手加一行"
        row = slog.attach(
            "b1",
            record=r"C:\logs\2026-12-19-1000-ab12.md",
            record_words=["Abandon", " "],
            ts=now.replace(minute=5),
        )
        assert row["record"] == "2026-12-19-1000-ab12.md", "只存文件名：线上容器路径每次都不一样"
        assert row["record_words"] == ["abandon"], row
        assert row["generated_at"].startswith("2026-12-19T10:05"), row
        latest = slog.latest(now=now.replace(hour=12))
        assert latest["batch_id"] == "b2" and "record" not in latest, "别的批次不能被带上"
        rows = slog.read_all()
        assert len(rows) == 2 and rows[0]["record"].endswith(".md"), "一批只占一行，补字段不新增行"
        assert rows[1]["words"] == ["naive"], "重写不能改坏另一行"
        assert not list(Path(tmp).glob("*.tmp")), "临时文件不留残渣"
        # 同一批再生成一次 = 覆盖，不是追加
        slog.attach("b1", record="new.md", record_words=["abandon"])
        rows = slog.read_all()
        assert len(rows) == 2 and [r for r in rows if r["batch_id"] == "b1"][0]["record"] == "new.md"
        print("  [ok] 补字段不新增行、只存文件名、找不到批次不写、临时文件不留残渣、再补是覆盖")

    print("9) EventLog：非法输入当场报错，不做静默容错")
    with tempfile.TemporaryDirectory() as tmp:
        log = study.EventLog(Path(tmp) / "events.jsonl")
        for bad_args in ({"word": "  ", "result": "known"}, {"word": "a", "result": "maybe"}):
            try:
                log.append(bad_args["word"], "b", result=bad_args["result"])
            except ValueError:
                pass
            else:
                raise AssertionError(f"应当拒绝：{bad_args}")
        assert log.read_all() == [], "报错的那两次不能留下半行"
    print("  [ok] 空词 / 非 known-unknown 都被拒绝")

    print("8e) EventLog.words_by_day：生词本按「最后一次标成哪种结果」那天归堆")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "events.jsonl"
        log = study.EventLog(path)
        # 同一个词连背三天都忘了：只该出现在最后一天，不能三行各来一次
        log.append("abandon", "b1", result="unknown", ts="2026-12-18T21:00:00+08:00")
        log.append("abandon", "b2", result="unknown", ts="2026-12-19T09:00:00+08:00")
        log.append("abandon", "b3", result="unknown", ts="2026-12-20T08:30:00+08:00")
        # 后来标了认识 → 从生词本消失（跟 pending() 一个口径）
        log.append("naive", "b1", result="unknown", ts="2026-12-18T21:05:00+08:00")
        log.append("naive", "b4", result="known", ts="2026-12-19T10:00:00+08:00")
        # 非 unknown 从不进生词本
        log.append("coherent", "b2", result="hard", ts="2026-12-19T09:10:00+08:00")
        # 日期取时间戳前 10 位 = 本地日期（流水按 +08:00 写）
        log.append("genuine", "b5", result="unknown", ts="2026-12-20T23:59:59+08:00")
        byday = log.words_by_day()
        assert byday == {"2026-12-20": ["abandon", "genuine"]}, byday
        assert sorted(byday) == ["2026-12-20"]
        assert study.EventLog(Path(tmp) / "none.jsonl").words_by_day() == {}
        # 口径由界面上的四档单选决定（V0.7.49）：往宽了走，「吃力」也该被翻出来
        assert log.words_by_day(results=("unknown", "hard")) == {
            "2026-12-19": ["coherent"],
            "2026-12-20": ["abandon", "genuine"],
        }, log.words_by_day(results=("unknown", "hard"))
        assert log.words_by_day(results=()) == {}
        assert log.words_by_day(results=("easy",)) == {}
        # 标成掌握后整组清空（历史页「标记为已掌握」走的就是这条）
        log.append("abandon", "history", result="known", ts="2026-12-20T12:00:00+08:00")
        log.append("genuine", "history", result="known", ts="2026-12-20T12:00:01+08:00")
        assert log.words_by_day() == {}
        # 但「全部」口径下它们还在（这就是为什么宽口径下禁用「标记为已掌握」）
        assert log.words_by_day(results=("unknown", "hard", "known", "easy")) == {
            "2026-12-19": ["coherent", "naive"],
            "2026-12-20": ["abandon", "genuine"],
        }, log.words_by_day(results=("unknown", "hard", "known", "easy"))
    print("  [ok] 一个词只归最后一天 / 标认识即出册 / hard 不进册 / 宽口径能连 hard 一起翻 / 清空后为空")

    print("10) build_wordbook：剔除清单生效，且规则过期能被发现")
    tagged = ["abandon", "coherent", "france", "reservior", "reservoir", "abandon"]
    words = {"abandon", "coherent", "france", "reservior", "reservoir"}
    kept, counts = build_wordbook.build("cet4", tagged, words)
    assert kept == ["abandon", "coherent", "reservoir"], kept
    assert counts == {"proper_noun": 1, "variant": 1}, counts
    problems = build_wordbook.check_exclusions({"abandon", "france", "reservior"}, {"abandon", "france", "reservior"})
    assert any("reservior" in p and "reservoir" in p for p in problems), "替换形式不在本级时必须留提醒"
    stale = build_wordbook.check_exclusions({"abandon"}, words)
    assert any("已不在词集里" in p for p in stale), "规则匹配不到任何词时要提示该删了"
    print(f"  [ok] 剔掉 {counts}；替换形式缺失的提醒已命中")

    print("11) 仓库里真词书的冒烟（存在才查）")
    real_dir = ROOT / "data" / "study"
    real = real_dir / "cet4.json"
    if real.exists():
        book = study.load_wordbook("cet4", real)
        assert book is not None
        raw = json.loads(real.read_text(encoding="utf-8"))
        assert book.count == len(book.words) == len(set(book.words)), "count / 去重必须自洽"
        assert raw["count"] == book.count, "文件里写的 count 必须等于词数"
        assert book.count == book.tagged - sum(book.excluded.values()), "tagged - 剔掉 = 词书词数"
        assert 3800 <= book.count <= book.tagged <= 3900, f"词数不合常理：{book.count}/{book.tagged}"
        assert list(book.words) == sorted(book.words), "文件里按字母序存，便于 diff"

        lex = lexicon.load(allow_nltk=False)
        tags = lexicon.exam_tags()
        if lex.available and tags:
            missing_def = [w for w in book.words[:300] if not (lex.get(w) and lex.get(w).definition)]
            not_tagged = [w for w in book.words[:300] if w not in tags["cet4"]]
            assert not missing_def, f"词书里有查不到释义的词：{missing_def[:5]}"
            assert not not_tagged, f"词书里有不带 cet4 标签的词：{not_tagged[:5]}"
            for word in build_wordbook.EXCLUDED:
                if word in tags["cet4"]:
                    assert word not in book.words, f"{word} 该被剔掉却还在词书里"
            assert "france" not in book.words and "reservior" not in book.words
            print(f"  [ok] 抽前 300 词：释义齐全、标签一致；剔了 {len(build_wordbook.EXCLUDED) - 1} 类样例"
                  f"（reservior 等仍在 cet4 里但已不在词书）")

        csv_path = real_dir / "wordbook-excluded.csv"
        assert csv_path.exists(), "剔除理由必须单独留档"
        lines = csv_path.read_text(encoding="utf-8-sig").splitlines()
        assert len(lines) > 1 and "词" in lines[0] and "理由" in lines[0], lines[:2]
        print(f"  [ok] {book.label} {book.count} 词（标 {book.tagged}，剔 {sum(book.excluded.values())}）；"
              f"剔除清单 {len(lines) - 1} 行")
    else:
        print("  [skip] data/study/cet4.json 不存在（tools/build_wordbook.py 还没跑）")

    print("8f) 改档位：同一批同一个词只改写最后一条，不追加（V0.7.52）")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "events.jsonl"
        log = study.EventLog(path)
        log.append("abandon", "b1", result="unknown", ts="2026-12-20T10:00:00+08:00")
        log.append("abandon", "b1", result="hard", ts="2026-12-20T10:05:00+08:00")
        log.append("naive", "b1", result="unknown", ts="2026-12-20T10:06:00+08:00")
        log.append("abandon", "b0", result="easy", ts="2026-12-19T10:00:00+08:00")
        lines_before = len(path.read_text(encoding="utf-8").splitlines())

        # 改的是「本批最后一条」，别的批次那条不动
        row = log.revise("abandon", "b1", result="known", ts="2026-12-20T10:07:00+08:00")
        assert row and row["result"] == "known", row
        lines_after = path.read_text(encoding="utf-8").splitlines()
        assert len(lines_after) == lines_before, f"改档位不该多出行：{len(lines_before)} → {len(lines_after)}"
        rows = log.read_all()
        b1_abandon = [r for r in rows if r["word_id"] == "abandon" and r["batch_id"] == "b1"]
        assert len(b1_abandon) == 2, "只该改最后一条，前面那条保持原样"
        assert b1_abandon[0]["result"] == "unknown" and b1_abandon[1]["result"] == "known", b1_abandon
        assert b1_abandon[1]["event_ts"] == "2026-12-20T10:07:00+08:00"
        assert [r["result"] for r in rows if r["batch_id"] == "b0"] == ["easy"], "别的批次不许被改"
        print(f"  [ok] 改写后仍是 {len(lines_after)} 行；b1 的 abandon = unknown → known，b0 未动")

        # 找不到对应行 → None（调用方据此改为追加）
        assert log.revise("zest", "b1", result="easy") is None
        assert log.revise("abandon", "b9", result="easy") is None
        # 档位写错要报错，而不是静默写进去
        try:
            log.revise("abandon", "b1", result="perfect")
        except ValueError:
            pass
        else:
            raise AssertionError("非法 result 应该抛 ValueError")
        assert len(path.read_text(encoding="utf-8").splitlines()) == lines_before
        print("  [ok] 没有对应行返回 None、非法档位抛错，文件行数不变")

        # 坏行要原样留着（跟 read_all 同一条规矩），改档位不能顺手清掉它
        with path.open("a", encoding="utf-8") as handle:
            handle.write("{这不是 json\n")
        log.revise("naive", "b1", result="hard")
        text = path.read_text(encoding="utf-8")
        assert "{这不是 json" in text, "坏行被清掉了"
        print("  [ok] 坏行原样保留")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
