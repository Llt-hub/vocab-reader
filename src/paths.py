"""项目内所有路径的唯一推导入口。不读系统剪贴板、不弹对话框、不出现绝对路径。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = ROOT / "data"
LEXICON_DIR = DATA_DIR / "lexicon"
LEXICON_FILE = LEXICON_DIR / "lexicon.json"
VOCAB_DIR = DATA_DIR / "vocab"
RECORDS_DIR = DATA_DIR / "records"
TRANSLATE_DIR = DATA_DIR / "translate"
REVIEWS_FILE = DATA_DIR / "reviews.jsonl"

# 背单词：词书（生成物，入库）与学习事件流水（运行期数据，不入库）
STUDY_DIR = DATA_DIR / "study"
STUDY_EVENTS_FILE = STUDY_DIR / "events.jsonl"
# 每一批「计划背哪几个词」单独一行（V0.7.42）：事件只记「标了什么」，恢复一次半途的批次
# 还需要知道「这一批本来是哪 12 个、按什么顺序」——不落这份，刷新后就只剩标过的词。
STUDY_BATCHES_FILE = STUDY_DIR / "batches.jsonl"

EXAMPLES_DIR = ROOT / "examples"
LOG_DIR = ROOT / "log"

SECRETS_FILE = ROOT / ".streamlit" / "secrets.toml"
SECRETS_EXAMPLE_FILE = ROOT / ".streamlit" / "secrets.example.toml"

# 横评用的模型候选清单。只放模型标识，不放密钥；密钥统一在 secrets.toml 或环境变量里
MODELS_FILE = ROOT / "models.toml"


def ensure_dirs() -> None:
    for d in (DATA_DIR, LEXICON_DIR, VOCAB_DIR, RECORDS_DIR, TRANSLATE_DIR, STUDY_DIR, EXAMPLES_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)
