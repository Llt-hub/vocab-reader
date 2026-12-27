/**
 * 把正文里出现的目标词标出来——`src/highlight.py` + `src/lexicon.py` 的规则法移植。
 *
 * 为什么要移植而不是"正文里子串查找"：网页版判定的是**等价形式集合**
 * （`calculated` 算 `calculate`、`went` 算 `go`），标出来的词与"覆盖率命中的词"
 * 必须是同一批，否则界面说"12 个词全用上了"、可正文里你只看到 9 个高亮。
 * 那套规则在 Python 侧是纯字符串处理、不依赖词库和 nltk，所以能 1:1 搬过来。
 *
 * 只做一件事：`segment(text, words)` 把正文切成
 * `[{ text: "普通文字" }, { text: "isolated", word: "isolate" }]`，
 * 界面把带 `word` 的那段包一层 `onPress` 就成。
 */

/** 字母、撇号、连字符算"词内字符"；匹配口径与 `checker._TOKEN` 一致。 */
const TOKEN = /[A-Za-z]+(?:['\u2019-][A-Za-z]+)*/g;

/** 不规则变化：只收高频那批，与 `lexicon.IRREGULAR` 同一份表。 */
const IRREGULAR: Record<string, string> = {
  am: "be", is: "be", are: "be", was: "be", were: "be", been: "be", being: "be",
  has: "have", had: "have", having: "have",
  does: "do", did: "do", done: "do", doing: "do",
  went: "go", gone: "go", goes: "go",
  said: "say", made: "make", took: "take", taken: "take",
  came: "come", saw: "see", seen: "see", knew: "know", known: "know",
  got: "get", gotten: "get", gave: "give", given: "give",
  found: "find", thought: "think", told: "tell", became: "become",
  left: "leave", felt: "feel", brought: "bring", began: "begin", begun: "begin",
  kept: "keep", held: "hold", wrote: "write", written: "write",
  stood: "stand", heard: "hear", let: "let", meant: "mean",
  set: "set", met: "meet", ran: "run", paid: "pay", sat: "sit",
  spoke: "speak", spoken: "speak", lay: "lie", led: "lead",
  grew: "grow", grown: "grow", lost: "lose", fell: "fall", fallen: "fall",
  sent: "send", built: "build", understood: "understand", drew: "draw",
  drawn: "draw", broke: "break", broken: "break", spent: "spend",
  cut: "cut", rose: "rise", risen: "rise", drove: "drive", driven: "drive",
  bought: "buy", wore: "wear", worn: "wear", chose: "choose", chosen: "choose",
  children: "child", men: "man", women: "woman", people: "person",
  feet: "foot", teeth: "tooth", mice: "mouse", data: "datum", media: "medium",
};

/** 只做小写与去首尾非字母字符，不做词形还原（和 `normalize_token` 一致）。 */
function normalizeToken(text: string): string {
  return text.trim().toLowerCase().replace(/^[^A-Za-z]+|[^A-Za-z]+$/g, "");
}

/** 规则法候选形式。宁可多给（召回放宽），也不要少给（会凭空造出"漏词"）。 */
function ruleCandidates(word: string): string[] {
  const out: string[] = [];
  if (IRREGULAR[word]) out.push(IRREGULAR[word]);
  if (word.endsWith("ies") && word.length > 4) out.push(`${word.slice(0, -3)}y`, word.slice(0, -1));
  if (word.endsWith("ves") && word.length > 4) out.push(`${word.slice(0, -3)}f`, `${word.slice(0, -3)}fe`);
  if (word.endsWith("es") && word.length > 3) out.push(word.slice(0, -2), word.slice(0, -1));
  if (word.endsWith("s") && !word.endsWith("ss") && word.length > 2) out.push(word.slice(0, -1));
  if (word.endsWith("ied") && word.length > 4) out.push(`${word.slice(0, -3)}y`);
  if (word.endsWith("ed") && word.length > 3) {
    out.push(word.slice(0, -2), word.slice(0, -1));
    if (word.length > 4 && word[word.length - 3] === word[word.length - 4]) {
      out.push(word.slice(0, -3));
    }
  }
  if (word.endsWith("ing") && word.length > 4) {
    const base = word.slice(0, -3);
    out.push(base, `${base}e`);
    if (base.length > 2 && base[base.length - 1] === base[base.length - 2]) {
      out.push(base.slice(0, -1));
    }
  }
  if (word.endsWith("ly") && word.length > 4) out.push(word.slice(0, -2));
  out.push(word);

  const seen = new Set<string>();
  return out.filter((w) => w && !seen.has(w) && (seen.add(w), true));
}

/** 一个词可能的等价形式（含原形）。与 `lexicon.candidate_forms` 一致。 */
export function candidateForms(word: string): string[] {
  const key = normalizeToken(word);
  if (!key) return [];
  const forms = new Set<string>([key]);
  // 连字符词拆开各自再取候选（well-known → well / known）
  for (const part of key.split(/[-\u2010-\u2015]/)) {
    const p = normalizeToken(part);
    if (!p) continue;
    forms.add(p);
    for (const f of ruleCandidates(p)) if (f.length >= 3) forms.add(f);
  }
  return [...forms];
}

export type Piece = {
  text: string;
  /** 命中时是这个目标词的原词（用于查释义）；普通文字没有这个字段。 */
  word?: string;
};

/**
 * 把正文切成片段，命中的片段带 `word`。
 *
 * `extraForms` 用来补词库里的 lemma（`lexicon.db` 有这一列）：规则法漏掉的
 * 远距离变形靠它捞回来，不传也能跑。
 */
export function segment(
  text: string,
  words: string[],
  extraForms?: (candidate: string) => string[]
): Piece[] {
  if (!text) return [];

  const owner = new Map<string, string>();
  for (const w of words) {
    // 排序后 set 进 map：一个 token 可能同时命中多个目标词，不定序的话
    // 同一段正文在 JS 与 Python 两边会归到不同的词上。
    for (const f of [...candidateForms(w)].sort()) if (!owner.has(f)) owner.set(f, w);
  }

  const out: Piece[] = [];
  let pos = 0;

  for (const m of text.matchAll(TOKEN)) {
    const token = m[0];
    const at = m.index ?? 0;

    let hit: string | undefined;
    const forms = new Set(candidateForms(token));
    if (extraForms) for (const f of extraForms(token)) forms.add(f);
    for (const f of [...forms].sort()) {
      const o = owner.get(f);
      if (o) {
        hit = o;
        break;
      }
    }
    if (!hit) continue;

    if (at > pos) out.push({ text: text.slice(pos, at) });
    out.push({ text: token, word: hit });
    pos = at + token.length;
  }

  if (pos < text.length) out.push({ text: text.slice(pos) });
  return out.length > 0 ? out : [{ text }];
}

/** 统计哪些目标词在正文里出现过（用来在生成后报一句"用上了 10/12 个"）。 */
export function coverage(pieces: Piece[], words: string[]): { used: string[]; missed: string[] } {
  const seen = new Set(pieces.map((p) => p.word).filter((w): w is string => Boolean(w)));
  return { used: words.filter((w) => seen.has(w)), missed: words.filter((w) => !seen.has(w)) };
}
