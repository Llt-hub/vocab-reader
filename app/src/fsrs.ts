/**
 * FSRS 调度：把「每回答一次」的流水重放成「这个词下次该哪天再见」。
 *
 * 这是网页版 `src/schedule.py`（py-fsrs）的逐行移植，**有意不用 ts-fsrs**。
 * 试过 ts-fsrs 6.0.1，同一份流水有 3 / 4 个词对不上，两处根因：
 *
 * 1. `enable_short_term: false` 把「重学」也一起关掉了，而 py-fsrs 只关掉了
 *    `learning_steps`，`relearning_steps` 仍是默认的 10 分钟 —— 所以答「忘了」
 *    之后，网页版是 10 分钟后到期，ts-fsrs 是直接排到几天后。
 * 2. 两边算「经过几天」的取整不同（py 用 `timedelta.days`，整数天），
 *    连带 stability 都会算出不同的值。
 *
 * 与其在两处差异上打补丁，不如照抄公式：参数、clamp、取整规则全部一对一，
 * `app/scripts/check_fsrs.py` + `check_fsrs.ts` 守着这条一致性（M1 判据④）。
 *
 * 三条不能动的口径（和网页版一致）：
 * - 参数用 py-fsrs 的默认 21 个权重（FSRS-6），不训练；
 * - 关掉学习步（`learning_steps = []`），但**保留** 10 分钟的重学步；
 * - 关掉抖动（fuzzing）—— 流水每次重放必须算出同一个到期日。
 */
import type { Result } from "./types";

/** py-fsrs 默认权重（FSRS-6），一个数字都不要手改。 */
export const PARAMS_W = [
  0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722,
  0.1666, 0.796, 1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425,
  0.0912, 0.0658, 0.1542,
] as const;

const W = PARAMS_W;

const DECAY = -W[20];
const FACTOR = Math.pow(0.9, 1 / DECAY) - 1;
const DESIRED_RETENTION = 0.9;
const MAXIMUM_INTERVAL = 36500;
const STABILITY_MIN = 0.001;
const MIN_DIFFICULTY = 1;
const MAX_DIFFICULTY = 10;

const DAY_MS = 86400000;
/** 重学步：py-fsrs 的 `relearning_steps=(10 分钟,)`。答「忘了」后 10 分钟再见。 */
const RELEARNING_STEP_MS = 10 * 60 * 1000;

/** 卡片状态，取值与 py-fsrs 的 `State` 一致（它没有 New，新卡直接是 Learning）。 */
export const State = { Learning: 1, Review: 2, Relearning: 3 } as const;
export type StateValue = (typeof State)[keyof typeof State];

/** 评分，取值与 py-fsrs 的 `Rating` 一致。 */
type Rating = 1 | 2 | 3 | 4;

/** 四个记忆档位 → 评分。与 `schedule.py` 的 `RATING_OF` 一一对应。 */
export const RATING_OF: Record<Result, Rating> = {
  unknown: 1, // Again
  hard: 2, // Hard
  known: 3, // Good
  easy: 4, // Easy
};

export type Card = {
  state: StateValue;
  step: number | null;
  stability: number | null;
  difficulty: number | null;
  /** 下次到期时刻（epoch ms）。 */
  due: number | null;
  /** 上次复习时刻（epoch ms）。 */
  lastReview: number | null;
};

function clampStability(s: number): number {
  return Math.max(s, STABILITY_MIN);
}

function clampDifficulty(d: number): number {
  return Math.min(Math.max(d, MIN_DIFFICULTY), MAX_DIFFICULTY);
}

/**
 * Python 的 `round()` 是「四舍六入五成双」，JS 的 `Math.round` 是「五入」。
 * 间隔恰好落在 .5 的时候会差一整天，所以照 Python 的来。
 */
function pyRound(x: number): number {
  const floor = Math.floor(x);
  const diff = x - floor;
  if (diff > 0.5) return floor + 1;
  if (diff < 0.5) return floor;
  return floor % 2 === 0 ? floor : floor + 1;
}

/** py-fsrs 的 `(a - b).days`：整数天，向下取整。 */
function daysBetween(from: number, to: number): number {
  return Math.floor((to - from) / DAY_MS);
}

function retrievability(stability: number | null, lastReview: number | null, at: number): number {
  if (lastReview === null || stability === null) return 0;
  const elapsed = Math.max(0, daysBetween(lastReview, at));
  return Math.pow(1 + (FACTOR * elapsed) / stability, DECAY);
}

function initialStability(rating: Rating): number {
  return clampStability(W[rating - 1]);
}

function initialDifficultyRaw(rating: Rating): number {
  return W[4] - Math.exp(W[5] * (rating - 1)) + 1;
}

function initialDifficulty(rating: Rating): number {
  return clampDifficulty(initialDifficultyRaw(rating));
}

function nextDifficulty(difficulty: number, rating: Rating): number {
  const arg1 = initialDifficultyRaw(4); // Easy，注意这里**不** clamp
  const delta = -(W[6] * (rating - 3));
  const arg2 = difficulty + ((10 - difficulty) * delta) / 9;
  const merged = W[7] * arg1 + (1 - W[7]) * arg2;
  return clampDifficulty(merged);
}

function nextForgetStability(difficulty: number, stability: number, r: number): number {
  const longTerm =
    W[11] *
    Math.pow(difficulty, -W[12]) *
    (Math.pow(stability + 1, W[13]) - 1) *
    Math.exp((1 - r) * W[14]);
  const shortTerm = stability / Math.exp(W[17] * W[18]);
  return Math.min(longTerm, shortTerm);
}

function nextRecallStability(
  difficulty: number,
  stability: number,
  r: number,
  rating: Rating
): number {
  const hardPenalty = rating === 2 ? W[15] : 1;
  const easyBonus = rating === 4 ? W[16] : 1;
  return (
    stability *
    (1 +
      Math.exp(W[8]) *
        (11 - difficulty) *
        Math.pow(stability, -W[9]) *
        (Math.exp((1 - r) * W[10]) - 1) *
        hardPenalty *
        easyBonus)
  );
}

function nextStability(difficulty: number, stability: number, r: number, rating: Rating): number {
  const value =
    rating === 1
      ? nextForgetStability(difficulty, stability, r)
      : nextRecallStability(difficulty, stability, r, rating);
  return clampStability(value);
}

/** 同一天（间隔 < 1 天）再评时用的短期稳定度。 */
function shortTermStability(stability: number, rating: Rating): number {
  let increase = Math.exp(W[17] * (rating - 3 + W[18])) * Math.pow(stability, -W[19]);
  if (rating >= 2) {
    increase = Math.max(increase, 1);
  }
  return clampStability(stability * increase);
}

function nextIntervalDays(stability: number): number {
  const raw = (stability / FACTOR) * (Math.pow(DESIRED_RETENTION, 1 / DECAY) - 1);
  const days = Math.min(Math.max(pyRound(raw), 1), MAXIMUM_INTERVAL);
  return days;
}

/** 新建一张卡：py-fsrs 的 `Card()` 默认是 Learning 状态、没有 S/D/due。 */
export function newCard(): Card {
  return { state: State.Learning, step: null, stability: null, difficulty: null, due: null, lastReview: null };
}

/**
 * 评一次分，返回新的卡片状态（不改入参）。
 *
 * 分支顺序照抄 `Scheduler.review_card`，包括「Learning 状态下 learning_steps 为空就直接进 Review」
 * 和「Review 状态下答 Again 进 Relearning」这两条容易漏的。
 */
export function review(card: Card, rating: Rating, at: number): Card {
  const next: Card = { ...card };
  const days = next.lastReview === null ? null : daysBetween(next.lastReview, at);

  if (next.state === State.Learning) {
    if (next.stability === null || next.difficulty === null) {
      next.stability = initialStability(rating);
      next.difficulty = initialDifficulty(rating);
    } else if (days !== null && days < 1) {
      next.stability = shortTermStability(next.stability, rating);
      next.difficulty = nextDifficulty(next.difficulty, rating);
    } else {
      next.stability = nextStability(
        next.difficulty,
        next.stability,
        retrievability(next.stability, next.lastReview, at),
        rating
      );
      next.difficulty = nextDifficulty(next.difficulty, rating);
    }
    // learning_steps 为空：直接进 Review，按天排。
    next.state = State.Review;
    next.step = null;
    next.due = at + nextIntervalDays(next.stability) * DAY_MS;
  } else if (next.state === State.Review) {
    if (days !== null && days < 1) {
      next.stability = shortTermStability(next.stability as number, rating);
    } else {
      next.stability = nextStability(
        next.difficulty as number,
        next.stability as number,
        retrievability(next.stability, next.lastReview, at),
        rating
      );
    }
    next.difficulty = nextDifficulty(next.difficulty as number, rating);

    if (rating === 1) {
      // 答「忘了」：进重学，10 分钟后再见（与网页版一致）。
      next.state = State.Relearning;
      next.step = 0;
      next.due = at + RELEARNING_STEP_MS;
    } else {
      next.due = at + nextIntervalDays(next.stability as number) * DAY_MS;
    }
  } else {
    // Relearning
    if (days !== null && days < 1) {
      next.stability = shortTermStability(next.stability as number, rating);
      next.difficulty = nextDifficulty(next.difficulty as number, rating);
    } else {
      next.stability = nextStability(
        next.difficulty as number,
        next.stability as number,
        retrievability(next.stability, next.lastReview, at),
        rating
      );
      next.difficulty = nextDifficulty(next.difficulty as number, rating);
    }

    const step = next.step ?? 0;
    if (step >= 1 && rating >= 2) {
      next.state = State.Review;
      next.step = null;
      next.due = at + nextIntervalDays(next.stability as number) * DAY_MS;
    } else if (rating === 1) {
      next.step = 0;
      next.due = at + RELEARNING_STEP_MS;
    } else if (rating === 2) {
      // Hard：只有一个重学步时是 1.5 倍
      next.due = at + RELEARNING_STEP_MS * 1.5;
    } else {
      // Good / Easy：重学结束，回到正常间隔
      next.state = State.Review;
      next.step = null;
      next.due = at + nextIntervalDays(next.stability as number) * DAY_MS;
    }
  }

  next.lastReview = at;
  return next;
}

/** 一条作答流水。字段名沿用网页版 `events.jsonl` 的口径。 */
export type ReviewEvent = {
  word: string;
  result: Result;
  /** 带时区的 ISO 时间戳，例如 `2026-12-01T09:00:00+08:00`。 */
  at: string;
};

export type CardView = {
  word: string;
  /** 下次该复习的时刻（本地时区）。 */
  due: Date;
  stability: number;
  difficulty: number;
  state: StateValue;
};

function isResult(v: unknown): v is Result {
  return v === "unknown" || v === "hard" || v === "known" || v === "easy";
}

/**
 * 把流水重放成每张卡的当前状态。
 *
 * 排序按「时间 + 原始顺序」：同一秒内的多次点击保持写入顺序，和 Python 版一致。
 * 时间倒退的事件压到上一次之后 1 秒（手工补录、双开页面都会造成倒退）。
 */
export function replay(events: ReviewEvent[]): Map<string, CardView> {
  const rows = events
    .map((e, order) => ({ e, order, when: new Date(e.at).getTime() }))
    .filter((r) => !Number.isNaN(r.when) && r.e.word)
    .sort((a, b) => a.when - b.when || a.order - b.order);

  const cards = new Map<string, Card>();

  for (const { e, when } of rows) {
    const rating = RATING_OF[isResult(e.result) ? e.result : "known"];
    const card = cards.get(e.word) ?? newCard();
    const last = card.lastReview;
    const at = last !== null && when <= last ? last + 1000 : when;
    cards.set(e.word, review(card, rating, at));
  }

  const out = new Map<string, CardView>();
  for (const [word, card] of cards) {
    if (card.due === null) continue;
    out.set(word, {
      word,
      due: new Date(card.due),
      stability: card.stability as number,
      difficulty: card.difficulty as number,
      state: card.state,
    });
  }
  return out;
}

/** 本地日历日 → `YYYY-MM-DD`。 */
export function dayKey(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/**
 * 今天（含之前欠下的）该复习的词，欠得最久的排前面。
 *
 * 按**日期**比而不是按秒比：按天背的产品里，今天 23:00 到期和 09:00 到期都是「今天的活」。
 */
export function dueWords(
  events: ReviewEvent[],
  today: Date = new Date()
): { word: string; due: Date }[] {
  const limit = dayKey(today);
  const out: { word: string; due: Date }[] = [];
  for (const card of replay(events).values()) {
    if (dayKey(card.due) <= limit) {
      out.push({ word: card.word, due: card.due });
    }
  }
  out.sort((a, b) => a.due.getTime() - b.due.getTime());
  return out;
}
