/**
 * 生成短文：提示词与请求都照网页版 `src/prompt_builder.py` 来，一个字都不改口径。
 *
 * 为什么不能"手机上随便写个 prompt"：网页版那套是踩出来的——文体要写成什么样、
 * 句长压到 12–22 词、篇幅只给下限不给上限、末尾那句「谢谢。」的位置。
 * 两边口径一岔，同一批词在手机和网页上就会出两种文章，用户会以为是 Bug。
 * 改动这里的任何一句，都要问一句"网页版同步改了吗"。
 *
 * 与网页版的两处取舍：
 * 1. **走流式**。非流式要等服务端把整个 body 写完，手机上实测四次都在 50 多秒
 *    抛 `Fetch request has been canceled`，正文一个字没落地；而同一个 key 的
 *    ping（8 token）1 秒就通。流式下"有字节在到"就是活着，界面也能实时出字。
 * 2. **对 qwen3 系列关掉思考**。qwen3 是混合推理模型，默认先吐一大段
 *    reasoning_content 再写正文，一篇 200 词能被拖到 50 秒以上。正文用不上思考。
 *    其他厂商不认识这个字段，所以只对 `qwen3*` 发；万一被判 400 就自动去掉重发。
 *
 * 失败一律带诊断：连头等了几秒、收到几段几字节、是思考还是正文——没有这些，
 * "生成不通"就只能靠猜，一次真机实测要花掉十分钟。
 */
import { fetch as expoFetch } from "expo/fetch";

import { loadSettings } from "./keys";

export type Genre = "叙事" | "说明" | "议论" | "评论" | "对话";

/** 顺序与 `app.py` 的 `GENRE_OPTIONS` 一致：默认叙事，说明排第二。 */
export const GENRES: Genre[] = ["叙事", "说明", "议论", "评论", "对话"];

export type Level = "AUTO" | "CET4" | "CET6";

/** 与 `app.py` 的 `LEVEL_OPTIONS` 同序同义。 */
export const LEVELS: { id: Level; label: string; hint: string }[] = [
  { id: "AUTO", label: "不设水平", hint: "只看文章是否合理" },
  { id: "CET4", label: "四级", hint: "接近四级阅读" },
  { id: "CET6", label: "六级", hint: "接近六级阅读" },
];

const LEVEL_LABEL: Record<Level, string> = {
  AUTO: "",
  CET4: "四级（CET4）",
  CET6: "六级（CET6）",
};

const THANKS = "谢谢。";

const LENGTH_HINT =
  "不设字数上限，以讲清一件事为准；但篇幅太短会让目标词缺少语境，所以不少于约 200 词；" +
  "不够长时先补具体细节、例子或因果，不要靠重复观点、堆形容词凑字数，也不要写成提纲";

const SENTENCE_HINT = "句子：以 12–22 词为主，长句里最多一个从句，别把三件事塞进一句。";

const SYSTEM =
  "你是一位为中文母语学习者撰写英语阅读材料的作者。\n" +
  "第一原则：读起来必须像一篇正常人写的短文——主题明确、逻辑连贯、衔接自然。\n" +
  "宁可少用一个目标词，也不要为了塞词写出别扭的句子、生硬的段落或不合常理的场景。\n" +
  "硬约束：\n" +
  "1. 目标词要用在该词常见、自然的搭配里，不改变词性来回避它；\n" +
  "2. 若某个目标词确实无法自然融入，宁可不写它，也不要硬塞；\n" +
  "3. 只输出英文正文，不输出标题、小标题、编号、注释或任何中文解释；\n" +
  "4. 不使用 Markdown 标记，不使用列表，使用连续段落。";

/** 每个文体给一句"写成什么样"：只写一个词，模型很容易滑到别的文体去。 */
const GENRE_HINTS: Record<Genre, string> = {
  说明:
    "讲清一个概念、做法或现象：先给结论，再给依据与例子；" +
    "分成 2–4 个自然段，每段 2–5 句；不要写成个人故事，也不要堆论文式名词。",
  叙事:
    "讲一件具体的事：有明确的人物、地点和起因，经过里有一个小转折，结尾落在一个具体结果上；" +
    "用过去时叙述；分成 2–4 个自然段，每段 2–5 句；不要写成议论文。",
  议论:
    "提出一个明确观点并用理由支撑：先亮观点，再给 2–3 条理由或反例，最后回到观点；" +
    "分成 2–4 个自然段，每段 2–5 句；不要用故事代替论证。",
  评论:
    "针对一个具体的作品、产品或事件发表看法：先说对象是什么，再评价好在哪、差在哪；" +
    "语气像一篇报刊短评；分成 2–4 个自然段，每段 2–5 句。",
  对话:
    "写成两个人之间的对话，一句一行，格式为「Name: ...」；对话要真的推进" +
    "（出现分歧、追问、让步或结论），不要用旁白替他们总结。",
};

export type ChatMessage = { role: "system" | "user"; content: string };

/** 与 `prompt_builder.build()` 同构：system 一段、user 一段。 */
export function buildMessages(words: string[], genre: Genre, level: Level): ChatMessage[] {
  if (words.length === 0) throw new Error("词表为空，无法生成 prompt。");

  const lines = [
    `目标词（共 ${words.length} 个）`,
    ...words.map((w, i) => `${i + 1}. ${w}`),
    "",
    "写作要求",
    "主题：从这些词义能自然共存的方向选，不要为凑词编造场景。",
    `文体：${genre}——${GENRE_HINTS[genre]}`,
    SENTENCE_HINT,
    `篇幅：${LENGTH_HINT}。`,
    "覆盖：尽量让每个目标词至少出现一次；做不到就少用，并以句子自然为先。",
  ];

  const label = LEVEL_LABEL[level];
  if (label) {
    lines.push(
      `水平：整体词汇与句式接近中国大学英语${label}阅读，` +
        "但不得以牺牲自然度为代价——自然度与水平冲突时，选自然。"
    );
  }

  lines.push("", "请写一篇能自然容纳以上目标词的英语短文。先想清楚要讲什么，再动笔。", THANKS);

  return [
    { role: "system", content: SYSTEM },
    { role: "user", content: lines.join("\n") },
  ];
}

/** 模型偶尔会套一层 ``` 围栏、加个标题，或者把目标词加粗，切掉再当正文。 */
function cleanArticle(raw: string): string {
  let text = raw.trim();
  const fence = text.match(/^```[a-zA-Z]*\s*([\s\S]*?)\s*```$/);
  if (fence) text = fence[1].trim();

  // 真机实测里模型会自作主张加粗：`slammed on its **brake** to avoid...`。
  // 提示词已写明"不使用 Markdown"，所以这里按残留清理处理——星号留着会切碎高亮。
  text = text
    .replace(/\*\*([^*\n]+)\*\*/g, "$1")
    .replace(/__([^_\n]+)__/g, "$1")
    .replace(/(^|[\s（(])\*([^*\n]+)\*(?=[\s，。、,.!?;:）)]|$)/g, "$1$2")
    .replace(/(^|[\s（(])_([^_\n]+)_(?=[\s，。、,.!?;:）)]|$)/g, "$1$2")
    .replace(/^[ \t]{0,3}#{1,6}[ \t]+/gm, "")
    .replace(/^[ \t]{0,3}[-*+][ \t]+/gm, "");

  return text.replace(/\r\n/g, "\n").trim();
}

/**
 * 兜底解码：万一平台忽略了 `stream: true`、直接回一整段 JSON。
 * 依次试「整段 JSON」→「data: 行拼起来」→「正文里第一个 { 到最后一个 }」。
 */
function extractWhole(raw: string): string {
  const tryJson = (s: string): string => {
    try {
      const o = JSON.parse(s) as { choices?: { message?: { content?: string } }[] };
      const c = o?.choices?.[0]?.message?.content;
      return typeof c === "string" ? c : "";
    } catch {
      return "";
    }
  };

  const direct = tryJson(raw.trim());
  if (direct) return direct;

  const joined = raw
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.startsWith("data:"))
    .map((l) => l.slice(5).trim())
    .filter((l) => l && l !== "[DONE]")
    .join("");
  if (joined) {
    const piece = tryJson(joined);
    if (piece) return piece;
  }

  const a = raw.indexOf("{");
  const b = raw.lastIndexOf("}");
  if (a >= 0 && b > a) return tryJson(raw.slice(a, b + 1));
  return "";
}

export type GenOk = {
  ok: true;
  article: string;
  ms: number;
  model: string;
  /** 中途断了但已经收到一部分正文——说明白，别把半篇当整篇。 */
  partial?: boolean;
};
export type GenFail = { ok: false; text: string; retryable: boolean };
export type GenOutcome = GenOk | GenFail;

export type GenOpts = {
  signal?: AbortSignal;
  /** 每收到一段正文回调一次，界面用它实时显示。 */
  onDelta?: (piece: string) => void;
  /** 收到的是模型的思考内容（qwen3 thinking），不算正文但说明链路活着。 */
  onThinking?: () => void;
};

/**
 * 多久没有任何新内容就认为链路死了。
 *
 * 45 秒不够：实测 qwen3.8-flash 在这条链路上首字节就能拖过 45 秒。给到 75 秒，
 * 宁可多等一会儿也别把一次正常的慢请求判死。
 */
const IDLE_MS = 75_000;
/** 整体上限。200 词正文正常 10–30 秒，留足排队与长文余量。 */
const HARD_MS = 180_000;

/** 200–400 词正文约 350–600 token；给 2200 够正文档位，也防模型跑飞。 */
const MAX_TOKENS = 2200;

/**
 * 发一次生成请求（流式）。失败按原因分档给话——这几种的处理方式完全不同：
 * 改设置（401/404）、等一会儿（429）、重试（超时/断网）、没钱（402）。
 */
export async function generateArticle(
  words: string[],
  genre: Genre,
  level: Level,
  opts: GenOpts = {}
): Promise<GenOutcome> {
  const settings = await loadSettings();
  if (!settings) {
    return { ok: false, text: "还没填 key：去「我的」页填一次，再回来生成", retryable: false };
  }
  const base = settings.baseUrl.replace(/\/+$/, "");
  if (!base || !settings.model) {
    return { ok: false, text: "服务商地址或模型名是空的：去「我的」页补上", retryable: false };
  }

  const started = Date.now();
  const ctrl = new AbortController();

  let idleTimer: ReturnType<typeof setTimeout> | null = null;
  const touch = () => {
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => ctrl.abort(), IDLE_MS);
  };
  touch();
  const hardTimer = setTimeout(() => ctrl.abort(), HARD_MS);

  const onOuterAbort = () => ctrl.abort();
  opts.signal?.addEventListener("abort", onOuterAbort);

  // 诊断：这几个数决定"下次该改哪儿"，比任何日志都直接
  let headersMs = 0; // fetch 拿到响应头的时刻（0 = 根本没等到）
  let chunks = 0; // 读到多少段 body
  let bytes = 0; // 一共多少字节
  let deltas = 0; // 解析出多少段正文
  let thinks = 0; // 解析出多少段思考
  let hasReader = false;
  let raw = "";
  let article = "";

  const thinkingOff = /^qwen3/i.test(settings.model);

  const send = (extra: Record<string, unknown>) =>
    expoFetch(`${base}/chat/completions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        Authorization: `Bearer ${settings.apiKey}`,
      },
      body: JSON.stringify({
        model: settings.model,
        messages: buildMessages(words, genre, level),
        stream: true,
        max_tokens: MAX_TOKENS,
        // 不设 temperature：网页版也没设，让各家用自己的默认值
        ...extra,
      }),
      signal: ctrl.signal,
    });

  try {
    let res = await send(thinkingOff ? { enable_thinking: false } : {});
    headersMs = Date.now() - started;

    if (!res.ok) {
      let body = await res.text().catch(() => "");

      // qwen3 的关思考字段若被这家不认，去掉重发一次，别让一个可选参数把主流程卡死
      if (res.status === 400 && thinkingOff && /thinking|unknown|unrecognized|invalid/i.test(body)) {
        res = await send({});
        headersMs = Date.now() - started;
        body = res.ok ? "" : await res.text().catch(() => "");
      }

      if (!res.ok) {
        const brief = body.replace(/\s+/g, " ").slice(0, 130);
        if (res.status === 401 || res.status === 403) {
          return {
            ok: false,
            text: `key 不被接受（${res.status}）：去「我的」页重新填一次`,
            retryable: false,
          };
        }
        if (res.status === 402) {
          return { ok: false, text: "余额不足（402）：控制台充一点，或者换一把 key", retryable: false };
        }
        if (res.status === 429) {
          return { ok: false, text: "被限流了（429）：等半分钟再试", retryable: true };
        }
        if (res.status === 404) {
          return {
            ok: false,
            text: `地址或模型名不对（404）：现在填的是 ${settings.model}`,
            retryable: false,
          };
        }
        return { ok: false, text: `${res.status}：${brief || "服务商没给说明"}`, retryable: true };
      }
    }

    const reader = res.body?.getReader();
    hasReader = !!reader;

    if (!reader) {
      // 拿不到 body 流：退回整段读，再想办法解出正文
      raw = await res.text().catch(() => "");
      bytes = raw.length;
      article = extractWhole(raw);
    } else {
      const hasDecoder = typeof TextDecoder !== "undefined";
      const decoder = hasDecoder ? new TextDecoder() : null;
      /** 没有 TextDecoder 时按字节硬抻——英文正文是 ASCII，够用。 */
      const decode = (u8: Uint8Array): string => {
        if (decoder) return decoder.decode(u8, { stream: true });
        let s = "";
        for (let i = 0; i < u8.length; i += 1) s += String.fromCharCode(u8[i]);
        return s;
      };

      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (!value) continue;

        chunks += 1;
        bytes += value.length;
        touch();

        const text = decode(value);
        raw += text;
        buf += text;

        let nl = buf.indexOf("\n");
        while (nl >= 0) {
          const line = buf.slice(0, nl).trim();
          buf = buf.slice(nl + 1);
          nl = buf.indexOf("\n");
          if (!line || line.startsWith(":")) continue;
          if (!line.startsWith("data:")) continue;
          const payload = line.slice(5).trim();
          if (!payload || payload === "[DONE]") continue;
          try {
            const j = JSON.parse(payload) as {
              choices?: { delta?: { content?: string; reasoning_content?: string } }[];
            };
            const delta = j.choices?.[0]?.delta;
            const reasoning = delta?.reasoning_content ?? "";
            if (reasoning) {
              thinks += 1;
              opts.onThinking?.();
            }
            const d = delta?.content ?? "";
            if (d) {
              deltas += 1;
              article += d;
              opts.onDelta?.(d);
            }
          } catch {
            // 这一行不是完整 JSON：跳过，下一行继续
          }
        }
      }

      // 平台可能忽略 stream、直接给整段 JSON：这时候正文还没解出来
      if (!article.trim() && raw.trim()) article = extractWhole(raw);
    }

    const ms = Date.now() - started;
    const cleaned = cleanArticle(article);

    if (!cleaned) {
      // HTTP 200 但正文空：把"收到了什么"如实说出来，别只说一句"失败"
      const peek = raw.replace(/\s+/g, " ").trim().slice(0, 110);
      const got = hasReader
        ? `收到 ${chunks} 段 / ${bytes} 字节，正文 0 段、思考 ${thinks} 段`
        : `没有 body 流，整段读了 ${bytes} 字节`;
      return {
        ok: false,
        text: peek ? `${got}，没解出正文：${peek}` : `${got}：服务端一个字都没给`,
        retryable: true,
      };
    }
    if (opts.signal?.aborted) return { ok: false, text: "已取消", retryable: true };
    return { ok: true, article: cleaned, ms, model: settings.model };
  } catch (e: unknown) {
    const ms = Date.now() - started;
    const low = String(e).toLowerCase();

    // 已经收到正文就先把半篇交出去，别让它跟着异常一起丢掉
    const partial = cleanArticle(article);
    if (partial) {
      return { ok: true, article: partial, ms, model: settings.model, partial: true };
    }

    if (opts.signal?.aborted) return { ok: false, text: "已取消", retryable: true };

    if (low.includes("abort") || low.includes("cancel") || low.includes("timeout")) {
      const waited = Math.round(ms / 1000);
      // 响应头都没到 vs 头到了但 body 不动，是两种完全不同的病
      const where =
        headersMs === 0
          ? `${waited} 秒连响应头都没收到`
          : `响应头 ${(headersMs / 1000).toFixed(1)} 秒就到了，之后 ${waited - Math.round(headersMs / 1000)} 秒只收到 ${chunks} 段 / ${bytes} 字节，正文 0 段、思考 ${thinks} 段`;
      return {
        ok: false,
        text: `卡住了：${where}。这不是 key 的问题——再试一次，或换个模型试试`,
        retryable: true,
      };
    }
    return { ok: false, text: `连不上：${String(e)}`, retryable: true };
  } finally {
    if (idleTimer) clearTimeout(idleTimer);
    clearTimeout(hardTimer);
    opts.signal?.removeEventListener("abort", onOuterAbort);
  }
}
