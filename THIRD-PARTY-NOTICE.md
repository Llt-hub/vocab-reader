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