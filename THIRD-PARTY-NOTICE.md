# 第三方数据声明

本项目的词库数据 `data/lexicon/lexicon.json` 由 [ECDICT](https://github.com/skywind3000/ECDICT)
（作者 skywind）的 `stardict.csv` 裁剪而来，仅保留单词头、音标、词性、中文释义四个字段。
ECDICT 以 **MIT License** 发布（Copyright (c) 2017 Linwei），其 `LICENSE` 原文随仓库可查。

- 原始数据不随本项目仓库分发（见 `.gitignore` 的 `Dictionary_Database/` 与 `data/*`）；
  需要重建词库时，自行从 ECDICT 仓库下载 `stardict.7z`，解压得到 `stardict.csv`，然后

  ```
  python tools/build_lexicon.py --src Dictionary_Database/stardict.csv --out data/lexicon/lexicon.json
  ```

  实测这条命令能一字不差地重建仓库里那份（58,185 词，逐条比对 0 处差异，耗时约 17 秒）。
  脚本只读 `stardict.csv`、不联网；字段映射为 `word` → 键、`phonetic` → `phonetic`、
  `pos` → `pos`、**`translation` → `definition`**（中文释义取自 `translation` 列，不是 `definition` 列）、
  `exchange` 中以 `0:` 开头的项 → `lemma`；清洗规则见脚本里的 `_PHON_REPLACE` 与词条过滤。
- 生成物与本声明一同再分发时，请保留本文件与 ECDICT 的 MIT 版权声明。
- 四六级/考研等考试标签（`tag` 字段）未写入 `lexicon.json`，如需使用请同样注明来自 ECDICT。
  本项目把这一列单独抽成了 `data/lexicon/tags.json`（`tools/build_tags.py`），它是 ECDICT 的衍生数据，
  随 MIT 一并分发，再分发时同样保留本文件与版权声明。
- `data/lexicon/freq.json`（`tools/build_freq.py`）取自 ECDICT 的 `bnc`、`frq` 两列，同理属于衍生数据。
  说明一点边界：这两列是 BNC / COCA 语料的**统计结果**（词的排名），本项目只把它当作
  「这个词有多常见」的数值使用——本地算比例、界面显示百分比，不分发语料原文、不提供语料检索。
  语料本身的条款与 MIT 不是一回事，这个区别留在这里，免得以后有人以为 MIT 覆盖了全部来源。
- `data/study/cet4.json` / `cet6.json`（`tools/build_wordbook.py`）是从上面那份 `tags.json`
  再筛一遍得到的词名子集（只留词名，不含释义与排名），同属 ECDICT 的衍生数据，随 MIT 一并分发。
  `data/study/wordbook-excluded.csv` 记录了被剔掉的 11 个词与理由，也一并随 MIT 分发。

## 运行时依赖里的第三方代码

下面这些随 `pip install -r requirements.txt` 一起装上，**不在本仓库内分发**，各自的许可照原样适用。

- **Py-FSRS**（`fsrs`，https://github.com/open-spaced-repetition/py-fsrs）—— FSRS-6 间隔重复算法的 Python 实现，
  **MIT License**（Copyright (c) 2024 open-spaced-repetition）。本项目只用它算「这个词下次该哪天再见」
  （`src/schedule.py`）：用官方 21 个默认参数、**不训练、不修改其代码**，
  并显式关掉学习步（`learning_steps=()`）与间隔抖动（`enable_fuzzing=False`）——这两处是本项目自己的选择，
  不是库的默认行为，别拿本项目的用法去推测上游默认值。
- **Streamlit**（MIT）、**streamlit-js-eval**（MIT，仅用于浏览器备份）同属依赖；许可随各自发行包附带。
