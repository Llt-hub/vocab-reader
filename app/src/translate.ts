/**
 * 整篇翻成中文：一次请求、按段返回。口径照网页版 `src/translate.py`，一个字都不改。
 *
 * 为什么整篇一次翻、而不是逐段翻：段与段之间的代词、承接词、术语只有看到全文才定得下来；
 * 逐段请求虽然便宜，但「她」「它们」会悬空。手机上还多一条——逐段要在长文里滚动
 * 找那一根细线、点 n 次就是 n 次请求，交互成本远高于网页。
 *
 * 三条硬约束（写在这里是因为它们最容易被"顺手优化"掉）：
 * 1. **绝不抛异常**。翻译是锦上添花，失败只让那一块显示原因，不能阻断读正文。
 * 2. **绝不进生成链路**。不碰 `used` / `missed` 覆盖率——中文里保留英文词是模型的常态，
 *    一旦掺进覆盖率统计，缺失词就再也发现不了。
 * 3. **失败不写库**。一次 429 若被存进 `article.translation`，这篇就永久钉成「翻不出来」。
 *
 * 与网页版的一处差异：网页版非流式（千问 200 词约 22 秒），这里走流式——同一套
 * `streamChat()`，边收边显示，界面能看出"在动"而不是干等。
 */
import { streamChat, IDLE_MS, type ChatMessage } from "./chat";

/**
 * 整篇翻的提示词，逐字照 `translate.py` 的 `SYSTEM_ARTICLE`。
 *
 * 「段数必须与原文一致」「同一人物同一说法」这两句不能省：整篇翻的全部价值就在这两条，
 * 少了它们模型会把三段并成一段，或者前文叫「她」后文叫「那个女人」。
 */
export const SYSTEM_ARTICLE =
  "你是英译中译者。用户会给一篇英文短文，段落之间用空行分开。" +
  "请**逐段**译成简体中文，一段对应一段，不许合并、不许拆分。" +
  "输出格式：每段译文前加方括号段号，例如「[1] 第一段译文」换行「[2] 第二段译文」。" +
  "要求：忠实原意、不增删内容、不解释、不加注；段数必须与原文一致；" +
  "术语与代词按全文语境统一（同一人物、同一概念前后用同一个说法）。" +
  "只输出带段号的译文，不要任何开场白或结尾说明。";

/** 只要出现一个汉字就认为"确实译成中文了"；不要求整段全中文——专名、缩写允许保留原样。 */
const CJK = /[\u4e00-\u9fff]/;

/** 整篇模式要求模型用 `[1] [2] …` 标段号；这里只认这个格式，认不出就降级，绝不猜。 */
const NUMBERED = /\[\s*(\d{1,3})\s*\]/g;

/** 千问这类模型会自作主张给关键词加粗，星号会露在界面上，译文只要纯文字。 */
const MD_BOLD = /\*{2,}|_{2,}/g;

function cleanText(s: string): string {
  return (s || "").replace(MD_BOLD, "").trim();
}

/**
 * 段落切分：与 `app.py` 的 `_paragraphs()` 同一条正则。
 *
 * 必须和渲染那边用同一条规则——译文是按下标挂到段落上的，切法一变，
 * 中文就会挂到隔壁段落下面，看起来像「翻译串位」。
 */
export function paragraphs(text: string): string[] {
  return (text || "")
    .split(/\n[ \t]*\n/)
    .map((p) => p.trim())
    .filter(Boolean);
}

/**
 * 把「[1] … [2] …」拆回按段的列表。
 *
 * 段号不全、有重复、有空段，一律返回 `null`——宁可整块展示并说明，也不猜哪一段对哪一段。
 */
export function splitNumbered(text: string, expected: number): string[] | null {
  const marks = [...text.matchAll(NUMBERED)];
  if (marks.length === 0) return null;

  const parts = new Map<number, string>();
  for (let i = 0; i < marks.length; i += 1) {
    const m = marks[i];
    const number = Number(m[1]);
    if (!Number.isFinite(number)) return null;
    const start = (m.index ?? 0) + m[0].length;
    const end = i + 1 < marks.length ? (marks[i + 1].index ?? text.length) : text.length;
    const body = text.slice(start, end).trim();
    if (!body || parts.has(number)) return null;
    parts.set(number, body);
  }

  for (let n = 1; n <= expected; n += 1) if (!parts.has(n)) return null;
  if (parts.size !== expected) return null;

  return Array.from({ length: expected }, (_, i) => parts.get(i + 1) as string);
}

/** 拼提示词。每段前面加段号，模型照着回就能对得上。 */
export function buildTranslateMessages(paras: string[]): ChatMessage[] {
  const body = paras.map((p, i) => `[${i + 1}] ${p}`).join("\n\n");
  return [
    { role: "system", content: SYSTEM_ARTICLE },
    { role: "user", content: body },
  ];
}

export type TranslateOk = { ok: true; parts: string[]; ms: number };

export type TranslateFail = {
  ok: false;
  text: string;
  retryable: boolean;
  /**
   * 失败但模型给了整段文本（没按段返回、或有几段不是中文）。
   * 只能整块展示，**绝不硬塞进某一段**。
   */
  whole?: string;
};

export type TranslateOutcome = TranslateOk | TranslateFail;

export type TranslateOpts = {
  signal?: AbortSignal;
  /** 每收到一段内容回调一次，界面用它显示"正在翻"。 */
  onDelta?: (piece: string) => void;
  onThinking?: () => void;
};

/**
 * 整篇一次翻。永不抛异常。
 *
 * 译文按篇幅给 token：中文约是英文词数的 1.5–2 倍字数，一段 300 词的短文
 * 译文约 700–900 token，给 3000 留足余量（带段号还会多一点）。
 */
export async function translateArticle(
  paras: string[],
  opts: TranslateOpts = {}
): Promise<TranslateOutcome> {
  const texts = paras.map((p) => p.trim()).filter(Boolean);
  if (texts.length === 0) {
    return { ok: false, text: "这篇是空的，没有可翻的内容", retryable: false };
  }

  const r = await streamChat(buildTranslateMessages(texts), {
    signal: opts.signal,
    onDelta: opts.onDelta,
    onThinking: opts.onThinking,
    action: "翻译",
    what: "译文",
    clean: cleanText,
    maxTokens: 3000,
    // 翻译比生成更啰嗦（中文更占 token），但链路是同一条，判死阈值沿用默认
    idleMs: IDLE_MS,
  });

  if (!r.ok) return r;

  const out = cleanText(r.text);

  // 只要有一个汉字没有，就认为没真正译成中文
  if (!CJK.test(out)) {
    return { ok: false, text: "模型返回的不是中文，再试一次", retryable: true, whole: out };
  }

  let parts = splitNumbered(out, texts.length);
  // 只有一段时不必强求段号：模型常常直接给一段译文，硬要 [1] 反而容易判失败
  if (!parts && texts.length === 1) parts = [out];

  if (!parts) {
    const got = new Set([...out.matchAll(NUMBERED)].map((m) => m[1])).size;
    return {
      ok: false,
      text: `这次没按段返回（应有 ${texts.length} 段，带段号的只有 ${got} 段）——整篇译文放在下面，没有硬塞进某一段`,
      retryable: true,
      whole: out,
    };
  }

  if (!parts.every((p) => CJK.test(p))) {
    return { ok: false, text: "有几段不是中文，再试一次", retryable: true, whole: out };
  }

  return { ok: true, parts: parts.map(cleanText), ms: r.ms };
}
