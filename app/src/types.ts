/** 词条：与网页版 `src/lexicon.py` 的字段一一对应，字段名保持英文小写，方便两个端对账。 */
export type Word = {
  word: string;
  pos: string;
  phonetic: string;
  definition: string;
};

/** 四个记忆档位，顺序与网页版 `src/study.py` 的 `RESULTS` 一致，不要改顺序。 */
export const RESULTS = ["unknown", "hard", "known", "easy"] as const;
export type Result = (typeof RESULTS)[number];

export const RESULT_LABELS: Record<Result, string> = {
  unknown: "忘了",
  hard: "吃力",
  known: "认识",
  easy: "简单",
};
