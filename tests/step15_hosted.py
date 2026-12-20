"""托管模式（Streamlit Cloud）验收：Secrets 桥接与按访客每日限额。

离线，不发请求、不碰真实密钥：key 全是假的，只验「拼出来的 toml 能不能被 config 读懂」
「已存在的 secrets.toml 会不会被覆盖」「第 6 次是不是真的被拦下来」这三类行为。

验五件事：
- 桥接：st.secrets 字典 → secrets.toml → config.load_providers / load_config 全部对得上；
- 不覆盖：本地已有 secrets.toml 时 adopt_secrets 什么都不做；
- 限额：5 篇放行、第 6 篇拦下，且用量停在 5（不会越拦越涨）；
- 隔离：换一位访客从 0 数起；换一天也从 0 数起；
- 开关：没写 hosted 时 is_hosted() 为 False，daily_limit 写坏了回落到默认值。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import config, hosted  # noqa: E402

FAKE_SECRETS = {
    "hosted": True,
    "daily_limit": 5,
    "llm": {"provider": "qwen", "backend": "auto", "temperature": 0.8},
    "provider": {
        "qwen": {
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "model": "qwen3.8-flash",
            "api_key": "sk-fake-fake-fake",
        }
    },
}


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        # ---- 1. 字典 → toml ----
        text = hosted.toml_from_secrets(FAKE_SECRETS)
        assert "[llm]" in text and "[provider.qwen]" in text, text
        assert "hosted" not in text, "平台开关不该写进配置文件"
        assert 'api_key = "sk-fake-fake-fake"' in text, text
        print("  [ok] 拼出的 toml 有 [llm] / [provider.qwen]，平台开关被排除")

        # ---- 2. 桥接后 config 读得懂 ----
        target = tmp_path / "secrets.toml"
        notice = hosted.adopt_secrets(FAKE_SECRETS, target=target)
        assert notice and "已从平台 Secrets 生成" in notice, notice
        providers = config.load_providers(target)
        assert set(providers) == {"qwen"}, providers
        assert providers["qwen"].model == "qwen3.8-flash", providers["qwen"]
        cfg = config.load_config(target)
        assert cfg.provider == "qwen", cfg
        assert cfg.base_url.endswith("/compatible-mode/v1"), cfg.base_url
        assert cfg.api_key == "sk-fake-fake-fake", cfg.api_key
        assert cfg.model == "qwen3.8-flash", cfg.model
        assert cfg.temperature == 0.8, cfg.temperature
        print("  [ok] 桥接出来的文件，config 能直接读出地址/密钥/模型")

        # ---- 3. 已存在就不覆盖 ----
        target.write_text("# 用户自己填的\n", encoding="utf-8")
        again = hosted.adopt_secrets(FAKE_SECRETS, target=target)
        assert again == "", again
        assert target.read_text(encoding="utf-8") == "# 用户自己填的\n"
        print("  [ok] 本地已有 secrets.toml 时，桥接不覆盖")

        # ---- 4. 限额 ----
        usage_root = tmp_path / "usage"
        me = hosted.fingerprint("1.2.3.4")
        assert len(me) == 16 and me.isdigit() is False
        for i in range(1, 6):
            q = hosted.consume(me, 5, day="2026-12-17", root=usage_root)
            assert q.allowed and q.used == i and q.remaining == 5 - i, q
        q = hosted.consume(me, 5, day="2026-12-17", root=usage_root)
        assert not q.allowed, q
        assert q.used == 5, "被拦下的那次不该继续累加"
        assert hosted.used(me, day="2026-12-17", root=usage_root) == 5
        print("  [ok] 5 篇放行、第 6 篇拦下，用量停在 5")

        # ---- 5. 访客隔离 + 跨天重置 ----
        other = hosted.fingerprint("5.6.7.8")
        assert hosted.used(other, day="2026-12-17", root=usage_root) == 0
        assert hosted.used(me, day="2026-12-18", root=usage_root) == 0
        q = hosted.consume(me, 5, day="2026-12-18", root=usage_root)
        assert q.allowed and q.used == 1, q
        print("  [ok] 换访客、换一天都从 0 数起")

        # ---- 6. 开关与容错 ----
        assert hosted.is_hosted({"hosted": True}) is True
        assert hosted.is_hosted({}) is False
        assert hosted.is_hosted(None) is False
        assert hosted.daily_limit({"daily_limit": 8}) == 8
        assert hosted.daily_limit({"daily_limit": "壞了"}) == hosted.DEFAULT_LIMIT
        assert hosted.daily_limit({}) == hosted.DEFAULT_LIMIT
        print("  [ok] hosted 开关与 daily_limit 的容错都对")

        # ---- 7. 用量文件被写坏也不炸 ----
        broken = usage_root / "2026-12-19.json"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_text("{ 这不是 json", encoding="utf-8")
        q = hosted.consume(me, 5, day="2026-12-19", root=usage_root)
        assert q.allowed and q.used == 1, q
        print("  [ok] 用量文件损坏时从 0 数起，不抛异常")

        # ---- 8. 不限次（limit = 0）：照记数，但永不拦 ----
        assert hosted.daily_limit({"daily_limit": 0}) == 0
        assert hosted.daily_limit({"daily_limit": "0"}) == 0
        assert hosted.daily_limit({"daily_limit": -3}) == 0, "负数按不限处理，不该回落到默认"
        for i in range(1, 8):
            q = hosted.consume(me, 0, day="2026-12-20", root=usage_root)
            assert q.allowed and q.used == i and not q.limited, q
        assert hosted.used(me, day="2026-12-20", root=usage_root) == 7
        print("  [ok] 不限次时连开 7 篇都放行，用量仍如实累加")

        # ---- 9. 翻译单独一道闸（V0.7.18）：和篇数互不算数 ----
        d = "2026-12-21"
        assert hosted.translate_daily_limit({"translate_daily_limit": 3}) == 3
        assert hosted.translate_daily_limit({}) == 0, "不填就是不限，别默认拦人"
        assert hosted.translate_daily_limit({"translate_daily_limit": "壞了"}) == 0
        assert hosted.translate_used(me, day=d, root=usage_root) == 0
        q = hosted.consume_translate(me, 5, day=d, root=usage_root)
        assert q.allowed and q.used == 1, q
        assert hosted.used(me, day=d, root=usage_root) == 0, "翻译不该吃掉生成篇数"
        q = hosted.consume(me, 5, day=d, root=usage_root)
        assert q.allowed and q.used == 1, "生成也不该被翻译次数影响"
        assert hosted.translate_used(me, day=d, root=usage_root) == 1
        print("  [ok] 翻译与生成各记一本账，互不消耗")

        # ---- 10. 分篇整篇翻一次要 N 次：凑不够就整笔拒，一次也不扣 ----
        q = hosted.consume_translate(me, 3, times=3, day=d, root=usage_root)
        assert not q.allowed and q.used == 1, q            # 1 + 3 > 3，整笔拒
        assert hosted.translate_used(me, day=d, root=usage_root) == 1, "拒掉的那笔不能扣"
        q = hosted.consume_translate(me, 3, times=2, day=d, root=usage_root)
        assert q.allowed and q.used == 3, q                # 1 + 2 = 3，刚好用光
        q = hosted.consume_translate(me, 3, day=d, root=usage_root)
        assert not q.allowed and q.used == 3, q
        print("  [ok] 3 次额度：凑不够的整篇翻整笔拒、不扣数，刚好凑上才放行")

        # ---- 11. 不限次时翻译也只记数 ----
        for i in range(1, 4):
            q = hosted.consume_translate(me, 0, day="2026-12-22", root=usage_root)
            assert q.allowed and q.used == i and not q.limited, q
        print("  [ok] 没配 translate_daily_limit 时永不拦")

        # ---- 12. 平台把密钥名原样注入（无前缀）时也要认（V0.7.54）----
        # 线上那次「密钥里设了、页面读到 0」：平台注入的是 translate_daily_limit，
        # 而 env_secrets 只认 VOCAB_READER_ 前缀，于是谁都没读到。
        plain = hosted.env_secrets({"translate_daily_limit": "20", "daily_limit": "66"})
        assert hosted.translate_daily_limit(plain) == 20, plain
        assert hosted.daily_limit(plain) == 66
        prefixed = hosted.env_secrets({
            "VOCAB_READER_TRANSLATE_DAILY_LIMIT": "5",
            "translate_daily_limit": "20",
        })
        assert hosted.translate_daily_limit(prefixed) == 5, "两个都在时，带前缀的优先"
        assert hosted.daily_limit({"daily_limit": "0"}) == 0, "无前缀的 0 也要当真（不限）"
        print("  [ok] 无前缀的原名也认，带前缀的优先")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
