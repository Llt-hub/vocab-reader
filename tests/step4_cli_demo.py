"""阶段 1 第 4 步验收：cli + demo_static 端到端。离线，不发请求，不污染 data/records。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import cli, config, paths
from src.llm import DemoStaticBackend

B1 = "naive, lasting, genuine, distant, casual, calculate, multiple, assure, treasure, meaningful"
B2 = "assume, contrast, deliberate, hesitate, justify, modest, persist, reluctant, subtle, vulnerable"


def main() -> int:
    print("1) 词表解析")
    words, source = cli.parse_words("naive, LANDING ,, naive\n genuine、assure  ")
    assert words == ["naive", "landing", "genuine", "assure"], words
    print(f"  [ok] 逗号/顿号/换行/空格混排去重 → {words}")

    print("2) 空输入明确报错")
    try:
        cli.parse_words(" , , \n ")
    except cli.CliError as exc:
        print(f"  [ok] 报错 → {exc}")
    else:
        raise AssertionError("空输入应当报错")

    print("3) 离线示例后端")
    backend = DemoStaticBackend()
    probe = backend.probe()
    assert probe.ok, probe.describe()
    print(f"  [ok] {probe.describe()}")
    assert backend.name == config.BACKEND_DEMO

    print("4) 端到端：两批词各挑到对得上的样例")
    with tempfile.TemporaryDirectory() as tmp:
        records = Path(tmp)
        # 显式指定离线后端：默认是 auto，本机配了密钥时会去调真实接口，这组用例要的偏偏是不发请求
        rec1, path1, note1 = cli.run(
            B1, level="AUTO", genre="叙事", backend_name=config.BACKEND_DEMO, records_dir=records
        )
        assert rec1.coverage == 1.0, (rec1.coverage, rec1.missed)
        assert not rec1.missed
        assert "离线示例" in note1
        print(f"  [ok] B1 覆盖率 {rec1.coverage:.0%}，样例匹配 {rec1.model}")

        rec2, _, _ = cli.run(
            B2, level="CET6", genre="叙事", backend_name=config.BACKEND_DEMO, records_dir=records
        )
        assert rec2.coverage == 1.0, (rec2.coverage, rec2.missed)
        print(f"  [ok] B2 覆盖率 {rec2.coverage:.0%}，样例匹配 {rec2.model}")
        assert rec1.model != rec2.model, "两批词应命中不同样例"

        print("5) 落盘文件内容完整")
        text = path1.read_text(encoding="utf-8")
        for must in ("来源：", "覆盖率：100%", "缺失词：无", "level=AUTO", "## 正文", "naive"):
            assert must in text, must
        assert "<!--" not in text
        print("  [ok] 含来源/覆盖率/缺失词/参数/词表/正文，且不含示例的词标记")

    print("6) 同秒多次生成不覆盖")
    with tempfile.TemporaryDirectory() as tmp:
        records = Path(tmp)
        p1 = cli.save_markdown("a", records_dir=records)
        p2 = cli.save_markdown("b", records_dir=records)
        assert p1 != p2 and p1.exists() and p2.exists()
    print(f"  [ok] 重名自动加后缀 → {p1.name} / {p2.name}")

    print("7) 非法水平与未实现后端")
    for call, kind in (
        (lambda: cli.run(B1, level="考研"), "非法水平"),
    ):
        try:
            call()
        except cli.CliError as exc:
            print(f"  [ok] {kind} → {exc}")
        else:
            raise AssertionError(f"{kind} 应当报错")
    try:
        cli.run(B1, backend_name="ollama")
    except cli.CliError as exc:
        print(f"  [ok] 未实现后端 → {exc}")
    else:
        raise AssertionError("未实现的后端应当报错")

    print("8) 空示例目录给出人话")
    with tempfile.TemporaryDirectory() as tmp:
        empty = DemoStaticBackend(Path(tmp))
        d = empty.probe()
        assert not d.ok and "为空" in d.message_zh
        print(f"  [ok] {d.describe()}")

    print("9) main() 退出码与默认参数")
    with tempfile.TemporaryDirectory() as tmp:
        old = cli.paths.RECORDS_DIR
        cli.paths.RECORDS_DIR = Path(tmp)
        try:
            assert cli.main(["--words", B1]) == 0
            assert cli.main(["--words", ""]) == 2
        finally:
            cli.paths.RECORDS_DIR = old
    print("  [ok] 正常返回 0，错误返回 2")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
