/**
 * 「这一批学到哪了」——真机版：进度落在手机自己的 SQLite 里，复习顺序由 FSRS 决定。
 *
 * 四件事：
 * 1. 启动时先看有没有没背完的批次（`batch.done = 0`），有就照原样接上。
 * 2. 没有的话**先清债**：把流水重放成卡片，挑今天（含之前欠下）该复习的词，
 *    欠得最久的排前面，最多凑一批。这才是「背单词」该有的顺序——先复习，再学新词。
 * 3. 一个到期词都没有，才从四级词库随机抽一批新的。
 * 4. 每点一个档位，立刻改 `batch_word.result` 并往 `event` 追加一条；`event` 是唯一真相，
 *    卡片状态每次都是从它重放出来的（和网页版 `schedule.py` 的存储边界一致）。
 *
 * 落盘是「先改界面、再写库」：界面立刻进下一个词，写库在后台跑完。即使这一步
 * 写失败，最坏也是这条记录丢了，不会把界面卡住；错误会从句尾那行提示里露出来。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { useSQLiteContext } from "expo-sqlite";
import type { SQLiteDatabase } from "expo-sqlite";

import { dueWords, type ReviewEvent } from "./fsrs";
import { useStudyDb } from "./studyDb";
import { RESULTS, type Result, type Word } from "./types";

/** 一批多少词。与网页版 `study.py` 的默认批次保持一致。 */
const BATCH = 12;

/**
 * 「背错的」最多取几个词。
 *
 * 这个来源必须查 `event` 流水，不能看当前这一批的 `marks`：批次一换 marks 就重置了，
 * 而"我背错过哪些词"是跨批次的账。真机上第一次就是这么错的——owner 连标两轮
 * 「忘了 / 吃力」，生成页的「背错的」一直是空的。
 */
const WRONG_LIMIT = 12;

type BatchRow = { id: number };
type WordRow = {
  idx: number;
  word: string;
  pos: string;
  phonetic: string;
  definition: string;
  result: string | null;
};
type EventRow = { word: string; result: string; at: string };

export type Session = {
  loading: boolean;
  error: string | null;
  words: Word[];
  /** 每个词的结果，没答的是 null。长度始终等于 words。 */
  marks: (Result | null)[];
  /** 当前问到第几个（等于已答数量）。等于 words.length 就是这批背完了。 */
  index: number;
  /** 这一批是接着上次的（界面会挂个「续上次」）。 */
  resumed: boolean;
  /** 这一批是复习到期词还是新词。 */
  kind: "review" | "new";
  /** 今天（含欠下）到期多少个词，页脚显示用。 */
  dueCount: number;
  /** 到期的词（欠得最久在前）。「生成」页要用它当选词来源之一。 */
  dueWords: Word[];
  /** 历史上标过「忘了 / 吃力」的词（最近标过的在前）。同样给「生成」页用。 */
  wrongWords: Word[];
  /** 按词名取释义，SQLite 的 IN 不保序，这里按传入顺序补回来。 */
  lookup: (names: string[]) => Promise<Word[]>;
  /** 这台手机上累计记下的作答条数，用来证明真的落盘了。 */
  recorded: number;
  answer: (r: Result) => void;
  /**
   * 退回上一题：把那一题的作答**撤掉**，回到未答状态重新判一次。
   *
   * 为什么是撤销而不是「只看不改」：`event` 是唯一真相，卡片状态全由它重放。
   * 留一条错的流水，FSRS 就会把这个词推到很远的将来，改判等于没改。
   */
  back: () => void;
  /** 这一批已经答过至少一个词，可以退回。 */
  canBack: boolean;
  nextBatch: () => void;
};

function asResult(v: string | null): Result | null {
  return v !== null && (RESULTS as readonly string[]).includes(v) ? (v as Result) : null;
}

function nowIso(): string {
  return new Date().toISOString();
}

/** 读出全部流水交给 FSRS 重放。几千条以内是毫秒级，不必缓存。 */
export async function loadEvents(db: SQLiteDatabase): Promise<ReviewEvent[]> {
  const rows = await db.getAllAsync<EventRow>(
    "SELECT word, result, at FROM event ORDER BY at, id"
  );
  return rows.map((r) => ({ word: r.word, result: r.result as Result, at: r.at }));
}

/** 按给定词序取释义。SQLite 的 IN 不保证顺序，这里按传入顺序重排。 */
async function wordsByNames(db: SQLiteDatabase, names: string[]): Promise<Word[]> {
  if (names.length === 0) return [];
  const holes = names.map(() => "?").join(",");
  const rows = await db.getAllAsync<Word>(
    `SELECT word, pos, phonetic, definition FROM words WHERE word IN (${holes})`,
    names
  );
  const byWord = new Map(rows.map((r) => [r.word, r]));
  return names.map((n) => byWord.get(n)).filter((w): w is Word => Boolean(w));
}

export function useSession(count = BATCH): Session {
  const lexicon = useSQLiteContext();
  const study = useStudyDb();

  const [words, setWords] = useState<Word[]>([]);
  const [marks, setMarks] = useState<(Result | null)[]>([]);
  const [index, setIndex] = useState(0);
  const [resumed, setResumed] = useState(false);
  const [kind, setKind] = useState<"review" | "new">("new");
  const [dueCount, setDueCount] = useState(0);
  const [dueWordsState, setDueWordsState] = useState<Word[]>([]);
  const [wrongWordsState, setWrongWordsState] = useState<Word[]>([]);
  const [recorded, setRecorded] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const batchId = useRef<number | null>(null);
  /** 同步镜像当前 index：连点两下时不能靠 state 的闭包值，否则会写重同一个词。 */
  const indexRef = useRef(0);
  const started = useRef(false);

  const putIndex = (n: number) => {
    indexRef.current = n;
    setIndex(n);
  };

  const createBatch = useCallback(
    async (picked: Word[], source: "review" | "new") => {
      let newId = 0;
      await study.withTransactionAsync(async () => {
        const res = await study.runAsync(
          "INSERT INTO batch (created_at, size, done) VALUES (?, ?, 0)",
          [nowIso(), picked.length]
        );
        newId = res.lastInsertRowId;
        for (let i = 0; i < picked.length; i += 1) {
          const w = picked[i];
          await study.runAsync(
            `INSERT INTO batch_word (batch_id, idx, word, pos, phonetic, definition)
             VALUES (?, ?, ?, ?, ?, ?)`,
            [newId, i, w.word, w.pos ?? "", w.phonetic ?? "", w.definition ?? ""]
          );
        }
      });

      batchId.current = newId;
      setWords(picked);
      setMarks(picked.map(() => null));
      putIndex(0);
      setResumed(false);
      setKind(source);
    },
    [study]
  );

  /**
   * 重放流水，刷新三个派生值：今天到期几个、到期词的释义、背错过哪些词。
   * 答完一个词就会全变（答「忘了」的 10 分钟后又到期，也立刻进「背错的」）。
   */
  const refreshDerived = useCallback(async () => {
    const events = await loadEvents(study);
    const due = dueWords(events, new Date());
    setDueCount(due.length);
    // 顺手把到期的词连释义取回来：「生成」页要拿它们当来源，只存词名还得再查一次
    setDueWordsState(await wordsByNames(lexicon, due.map((d) => d.word).slice(0, count)));

    // 「背错的」走流水，不走当前批次：同一个词标过多次只算一个，取最近标的那次排前面
    const wrongRows = await study.getAllAsync<{ word: string }>(
      `SELECT word, MAX(at) AS last_at
         FROM event
        WHERE result IN ('unknown', 'hard')
        GROUP BY word
        ORDER BY last_at DESC
        LIMIT ?`,
      [WRONG_LIMIT]
    );
    setWrongWordsState(await wordsByNames(lexicon, wrongRows.map((r) => r.word)));

    return due;
  }, [study, lexicon, count]);

  const lookup = useCallback(
    async (names: string[]) => wordsByNames(lexicon, names),
    [lexicon]
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);

    /** 有到期词就先背到期词（欠得最久的在前），够不上就从新词补。 */
    const planBatch = async (dueNames: string[]): Promise<Word[]> => {
      if (dueNames.length > 0) {
        const picked = await wordsByNames(lexicon, dueNames.slice(0, count));
        if (picked.length > 0) return picked;
      }
      return lexicon.getAllAsync<Word>(
        `SELECT word, pos, phonetic, definition
           FROM words
          WHERE cet4 = 1
          ORDER BY RANDOM()
          LIMIT ?`,
        [count]
      );
    };

    try {
      const due = await refreshDerived();
      const dueNames = due.map((d) => d.word);

      const open = await study.getFirstAsync<BatchRow>(
        "SELECT id FROM batch WHERE done = 0 ORDER BY id DESC LIMIT 1"
      );

      if (open) {
        const rows = await study.getAllAsync<WordRow>(
          `SELECT idx, word, pos, phonetic, definition, result
             FROM batch_word
            WHERE batch_id = ?
            ORDER BY idx`,
          [open.id]
        );

        if (rows.length > 0) {
          const restored = rows.map((r) => asResult(r.result));
          batchId.current = open.id;
          setWords(
            rows.map((r) => ({
              word: r.word,
              pos: r.pos,
              phonetic: r.phonetic,
              definition: r.definition,
            }))
          );
          setMarks(restored);
          const firstOpen = restored.findIndex((x) => x === null);
          putIndex(firstOpen === -1 ? rows.length : firstOpen);
          setResumed(restored.some((x) => x !== null));
          // 续批的来源没在库里记，按「还有到期词就算复习」推，只影响界面上的一句措辞。
          setKind(dueNames.length > 0 ? "review" : "new");
        } else {
          await study.runAsync("UPDATE batch SET done = 1 WHERE id = ?", [open.id]);
          await createBatch(await planBatch(dueNames), dueNames.length > 0 ? "review" : "new");
        }
      } else {
        await createBatch(await planBatch(dueNames), dueNames.length > 0 ? "review" : "new");
      }

      const cnt = await study.getFirstAsync<{ n: number }>(
        "SELECT COUNT(*) AS n FROM event"
      );
      setRecorded(cnt?.n ?? 0);
    } catch (e: unknown) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }, [study, lexicon, count, refreshDerived, createBatch]);

  useEffect(() => {
    // StrictMode 下 effect 会跑两遍，这个开关保证只建一批、不会插两批词。
    if (started.current) return;
    started.current = true;
    void load();
  }, [load]);

  const answer = useCallback(
    (r: Result) => {
      const id = batchId.current;
      const i = indexRef.current;
      if (id === null || i >= words.length) return;

      const at = nowIso();
      const w = words[i];
      const isLast = i + 1 >= words.length;

      putIndex(i + 1);
      setMarks((m) => {
        const next = [...m];
        next[i] = r;
        return next;
      });
      setRecorded((n) => n + 1);

      // 三步写在一个事务里：退回重答时这一题可能已经有一条 event，
      // 先删掉旧的再插新的，保证「一个词在一批里只留最后一次判断」。
      // 这也让 answer 本身自带覆盖语义，不必依赖 back 删干净。
      study
        .withTransactionAsync(async () => {
          await study.runAsync("DELETE FROM event WHERE batch_id = ? AND word = ?", [
            id,
            w.word,
          ]);
          await study.runAsync(
            "UPDATE batch_word SET result = ?, answered_at = ? WHERE batch_id = ? AND idx = ?",
            [r, at, id, i]
          );
          await study.runAsync(
            "INSERT INTO event (batch_id, word, result, at) VALUES (?, ?, ?, ?)",
            [id, w.word, r, at]
          );
          if (isLast) {
            await study.runAsync("UPDATE batch SET done = 1 WHERE id = ?", [id]);
          }
        })
        .then(() => refreshDerived().then(() => null))
        .catch((e: unknown) => setError(String(e)));
    },
    [words, study, refreshDerived]
  );

  const back = useCallback(() => {
    const id = batchId.current;
    const i = indexRef.current;
    if (id === null || i <= 0) return;

    const target = i - 1;
    const w = words[target];
    if (!w) return;

    putIndex(target);
    setMarks((m) => {
      const next = [...m];
      next[target] = null;
      return next;
    });

    void (async () => {
      try {
        await study.withTransactionAsync(async () => {
          await study.runAsync("DELETE FROM event WHERE batch_id = ? AND word = ?", [
            id,
            w.word,
          ]);
          await study.runAsync(
            "UPDATE batch_word SET result = NULL, answered_at = NULL WHERE batch_id = ? AND idx = ?",
            [id, target]
          );
          // 在「这批背完了」那一屏点退回时，这批已经封口（done = 1）。
          // 不重新打开的话，杀掉进程重开会跳过它、接着开新批次，退回来的这题就丢了。
          await study.runAsync("UPDATE batch SET done = 0 WHERE id = ?", [id]);
        });
        const cnt = await study.getFirstAsync<{ n: number }>(
          "SELECT COUNT(*) AS n FROM event"
        );
        setRecorded(cnt?.n ?? 0);
        await refreshDerived();
      } catch (e: unknown) {
        setError(String(e));
      }
    })();
  }, [words, study, refreshDerived]);

  const nextBatch = useCallback(() => {
    void (async () => {
      setError(null);
      try {
        // 先把上一批封口，再重走一遍「有没有未完成批次 / 今天到期几个」的判断。
        if (batchId.current !== null) {
          await study.runAsync("UPDATE batch SET done = 1 WHERE id = ?", [batchId.current]);
        }
        await load();
      } catch (e: unknown) {
        setError(String(e));
      }
    })();
  }, [study, load]);

  return {
    loading,
    error,
    words,
    marks,
    index,
    resumed,
    kind,
    dueCount,
    dueWords: dueWordsState,
    wrongWords: wrongWordsState,
    lookup,
    recorded,
    answer,
    back,
    canBack: index > 0,
    nextBatch,
  };
}
