/**
 * 「这一批学到哪了」——浏览器预览版：只在内存里，刷新就从头开始。
 *
 * web 上没有 SQLite（`expo-sqlite` 在浏览器里要 WASM + 跨域隔离头），而浏览器
 * 只是用来在电脑上看布局，不做记录。接口与 `session.native.ts` 完全一致，
 * 界面代码一行都不用分叉。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { Result, Word } from "./types";
import preview from "../assets/lexicon-preview.json";

const ALL: Word[] = (preview as { words: Word[] }).words;
const BATCH = 12;

export type Session = {
  loading: boolean;
  error: string | null;
  words: Word[];
  marks: (Result | null)[];
  index: number;
  resumed: boolean;
  /** 浏览器里没有历史流水，所以永远是新词、没有到期复习。 */
  kind: "review" | "new";
  dueCount: number;
  /** 浏览器里没有流水，永远没有到期词。 */
  dueWords: Word[];
  /** 没有流水可查，只能看当前这一批里标过的（浏览器只用来预览布局，够用）。 */
  wrongWords: Word[];
  /** 从预览词表里按词名过滤（对应 native 的查库）。 */
  lookup: (names: string[]) => Promise<Word[]>;
  recorded: number;
  answer: (r: Result) => void;
  /** 退回上一题并撤掉那一题的判断（浏览器只动内存）。 */
  back: () => void;
  canBack: boolean;
  nextBatch: () => void;
};

export function useSession(count = BATCH): Session {
  const [words, setWords] = useState<Word[]>([]);
  const [marks, setMarks] = useState<(Result | null)[]>([]);
  const [index, setIndex] = useState(0);
  const [recorded, setRecorded] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const indexRef = useRef(0);
  const started = useRef(false);

  const draw = useCallback(() => {
    try {
      const pool = [...ALL];
      const picked: Word[] = [];
      for (let i = 0; i < Math.min(count, pool.length); i += 1) {
        picked.push(pool.splice(Math.floor(Math.random() * pool.length), 1)[0]);
      }
      indexRef.current = 0;
      setWords(picked);
      setMarks(picked.map(() => null));
      setIndex(0);
    } catch (e: unknown) {
      setError(String(e));
    }
  }, [count]);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    draw();
    setLoading(false);
  }, [draw]);

  const answer = useCallback(
    (r: Result) => {
      const i = indexRef.current;
      if (i >= words.length) return;
      indexRef.current = i + 1;
      setIndex(i + 1);
      setMarks((m) => {
        const next = [...m];
        next[i] = r;
        return next;
      });
      setRecorded((n) => n + 1);
    },
    [words]
  );

  const back = useCallback(() => {
    const i = indexRef.current;
    if (i <= 0) return;
    const target = i - 1;
    indexRef.current = target;
    setIndex(target);
    setMarks((m) => {
      const next = [...m];
      next[target] = null;
      return next;
    });
    setRecorded((n) => Math.max(0, n - 1));
  }, []);

  const nextBatch = useCallback(() => {
    draw();
  }, [draw]);

  const lookup = useCallback(async (names: string[]) => {
    const wanted = new Set(names.map((n) => n.trim().toLowerCase()).filter(Boolean));
    return ALL.filter((w) => wanted.has(w.word.toLowerCase()));
  }, []);

  const wrongWords = useMemo(
    () =>
      words.filter((_, i) => {
        const m = marks[i];
        return m === "unknown" || m === "hard";
      }),
    [words, marks]
  );

  return {
    loading,
    error,
    words,
    marks,
    index,
    resumed: false,
    kind: "new",
    dueCount: 0,
    dueWords: [],
    wrongWords,
    lookup,
    recorded,
    answer,
    back,
    canBack: index > 0,
    nextBatch,
  };
}
