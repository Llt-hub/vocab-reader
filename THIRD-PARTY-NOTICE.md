# 第三方数据声明

本项目的词库数据 `data/lexicon/lexicon.json` 由 [ECDICT](https://github.com/skywind3000/ECDICT)
（作者 skywind）的 `stardict.csv` 裁剪而来，仅保留单词头、音标、词性、中文释义四个字段。
ECDICT 以 **MIT License** 发布（Copyright (c) 2017 Linwei），其 `LICENSE` 原文随仓库可查。

- 原始数据不随本项目仓库分发（见 `.gitignore` 的 `Dictionary_Database/` 与 `data/*`）；
  需要重建词库时，自行从 ECDICT 仓库下载 `stardict.7z`，解压得到 `stardict.csv`。
  **当前仓库里没有一键重建脚本**：`lexicon.json`（58,185 条）是项目早期用一次性脚本裁的，
  那个脚本没有入库。按下面的规格自己裁即可得到等价文件：
  `word` → 键；`phonetic` → `phonetic`；`pos` → `pos`；`translation` → `definition`（中文释义，
  不是 `definition` 列）；`exchange` 中以 `0:` 开头的项 → `lemma`。清洗规则：统一 IPA 音标字符、
  丢弃没有中文释义的条目、去掉词条首尾空白。
- 生成物与本声明一同再分发时，请保留本文件与 ECDICT 的 MIT 版权声明。
- 四六级/考研等考试标签（`tag` 字段）未写入 `lexicon.json`，如需使用请同样注明来自 ECDICT。