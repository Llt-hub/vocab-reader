/**
 * 「这一批学到哪了」——真机版：进度落在手机自己的 SQLite 里。
 *
 * 三件事：
 * 1. 启动时先找有没有没背完的批次（`batch.done = 0`），有就照原样接上：
 *    同一批词、同样的作答结果、跳到第一个没答的词。
 * 2. 没有就从词库抽一批新的，把词和释义快照写进 `batch_word`。
 * 3. 每点一个档位，立刻改 `batch_word.result` 并往 `event` 追加一条。
 *
 * 落盘是「先改界面、再写库」：界面立刻进下一个词，写库在后台跑完。即使这一步
 * 写失败，最坏也是这条记录丢了，不会把界面卡住；错误会从句尾那行提示里露出来。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { useSQLiteContext } from "expo-sqlite";

import { useStudyDb } from "./studyDb";
import { RESULTS, type Result, type Word } from "./types";

/** 一批多少词。与网页版 `study.py` 的默认批次保持一致。 */
const BATCH = 12;

type BatchRow = { id: number };
type WordRow = {
  idx: number;
  word: string;
  pos: string;
  phonetic: string;
  definition: string;
  result: string | null;
};

export type Session = {
  loading: boolean;
  error: string | null;
  words: Word[];
  /** 每个词的结果，没答的是 null。长度始终等于 words。 */
  marks: (Result | null)[];
  /** 当前问到第几个（等于已答数量）。等于 words.length 就是这批背完了。 */
  index: number;
  /** 这一批是从上次的数据库里接上的（界面会挂个「续上次」）。 */
  resumed: boolean;
  /** 这台手机上累计记下的作答条数，用来证明真的落盘了。 */
  recorded: number;
  answer: (r: Result) => void;
  nextBatch: () => void;
};

function asResult(v: string | null): Result | null {
  return v !== null && (RESULTS as readonly string[]).includes(v) ? (v as Result) : null;
}

function nowIso(): string {
  return new Date().toISOString();
}

export function useSession(count = BATCH): Session {
  const lexicon = useSQLiteContext();
  const study = useStudyDb();

  const [words, setWords] = useState<Word[]>([]);
  const [marks, setMarks] = useState<(Result | null)[]>([]);
  const [index, setIndex] = useState(0);
  const [resumed, setResumed] = useState(false);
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

  const createBatch = useCallback(async () => {
    const picked = await lexicon.getAllAsync<Word>(
      `SELECT word, pos, phonetic, definition
         FROM words
        WHERE cet4 = 1
        ORDER BY RANDOM()
        LIMIT ?`,
      [count]
    );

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
  }, [lexicon, study, count]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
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
        } else {
          await createBatch();
        }
      } else {
        await createBatch();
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
  }, [study, createBatch]);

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

      study
        .runAsync(
          "UPDATE batch_word SET result = ?, answered_at = ? WHERE batch_id = ? AND idx = ?",
          [r, at, id, i]
        )
        .then(() =>
          study.runAsync(
            "INSERT INTO event (batch_id, word, result, at) VALUES (?, ?, ?, ?)",
            [id, w.word, r, at]
          )
        )
        .then(() => (isLast ? study.runAsync("UPDATE batch SET done = 1 WHERE id = ?", [id]) : null))
        .catch((e: unknown) => setError(String(e)));
    },
    [words, study]
  );

  const nextBatch = useCallback(() => {
    const id = batchId.current;
    const run = async () => {
      setError(null);
      try {
        // 先把上一批封口，再建新的；否则中途退出会把它当成「没背完」又接回来。
        if (id !== null) {
          await study.runAsync("UPDATE batch SET done = 1 WHERE id = ?", [id]);
        }
        await createBatch();
      } catch (e: unknown) {
        setError(String(e));
      }
    };
    void run();
  }, [study, createBatch]);

  return { loading, error, words, marks, index, resumed, recorded, answer, nextBatch };
}
