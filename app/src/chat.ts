/**
 * 一次流式 chat 请求。「发请求 / 读 SSE / 超时判死 / 错误分档」只在这里写一遍。
 *
 * 为什么抽出来：生成短文和整篇翻译走的是同一条链路——同一把 key、同一个地址、
 * 同样会遇到「首字节来得太晚」「平台忽略 stream 直接回整段 JSON」「qwen3 默认开思考」
 * 这些坑。原先这 200 行和 `buildMessages(words, genre, level)` 焊在一个函数里，
 * 加翻译就得复制一份；两份一分开，以后改超时策略必然只改一处。
 *
 * 只负责「把 messages 发出去、把正文收回来」，不认识短文也不认识译文：
 * - 提示词由调用方拼好传 `messages`；
 * - 收到的东西怎么清洗由 `clean` 决定（生成要剥 Markdown，翻译要剥 `**`）；
 * - 「没解出内容」的报错里管它叫正文还是译文，由 `what` 决定。
 *
 * 诊断信息一律保留：连头等了几秒、收到几段几字节、是思考还是正文。
 * 没有这些，"为什么不通"就只剩猜，一次真机实测要花掉十分钟。
 */
import { fetch as expoFetch } from "expo/fetch";

import { loadSettings } from "./keys";

export type ChatMessage = { role: "system" | "user"; content: string };

export type ChatOk = {
  ok: true;
  text: string;
  ms: number;
  model: string;
  /** 链路中途断了，但已经收到一部分——交出去比整篇丢掉有用。 */
  partial?: boolean;
};

export type ChatFail = { ok: false; text: string; retryable: boolean };

export type ChatOutcome = ChatOk | ChatFail;

export type ChatOpts = {
  signal?: AbortSignal;
  /** 每收到一段正文回调一次，界面用它实时显示。 */
  onDelta?: (piece: string) => void;
  /** 收到的是模型的思考内容（qwen3 thinking），不算正文但说明链路活着。 */
  onThinking?: () => void;
  /** 本次任务的名字，只用在报错里：「再回来生成」/「再回来翻译」。 */
  action?: string;
  /** 报错里管收到的东西叫什么，默认「正文」。 */
  what?: string;
  /** 收到之后的清洗。必须在「判定为空」之前跑：模型可能只回了围栏或 Markdown 标记。 */
  clean?: (raw: string) => string;
  maxTokens?: number;
  idleMs?: number;
  hardMs?: number;
};

/**
 * 多久没有任何新内容就认为链路死了。
 *
 * 45 秒不够：实测 qwen3.8-flash 在这条链路上首字节就能拖过 45 秒。给到 75 秒，
 * 宁可多等一会儿也别把一次正常的慢请求判死。
 */
export const IDLE_MS = 75_000;
/** 整体上限。200 词正文正常 10–30 秒，留足排队与长文余量。 */
export const HARD_MS = 180_000;

/** 200–400 词正文约 350–600 token；给 2200 够正文档位，也防模型跑飞。 */
export const DEFAULT_MAX_TOKENS = 2200;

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

/**
 * 发一次请求。失败按原因分档给话——这几种的处理方式完全不同：
 * 改设置（401/404）、等一会儿（429）、重试（超时/断网）、没钱（402）。
 */
export async function streamChat(
  messages: ChatMessage[],
  opts: ChatOpts = {}
): Promise<ChatOutcome> {
  const action = opts.action ?? "试";
  const what = opts.what ?? "正文";
  const clean = opts.clean ?? ((s: string) => s.trim());
  const maxTokens = opts.maxTokens ?? DEFAULT_MAX_TOKENS;
  const idleMs = opts.idleMs ?? IDLE_MS;
  const hardMs = opts.hardMs ?? HARD_MS;

  const settings = await loadSettings();
  if (!settings) {
    return { ok: false, text: `还没填 key：去「我的」页填一次，再回来${action}`, retryable: false };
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
    idleTimer = setTimeout(() => ctrl.abort(), idleMs);
  };
  touch();
  const hardTimer = setTimeout(() => ctrl.abort(), hardMs);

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
        messages,
        stream: true,
        max_tokens: maxTokens,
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
      // 拿不到 body 流：退回整段读，再想办法解出内容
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

      // 平台可能忽略 stream、直接给整段 JSON：这时候内容还没解出来
      if (!article.trim() && raw.trim()) article = extractWhole(raw);
    }

    const ms = Date.now() - started;
    const cleaned = clean(article);

    if (!cleaned) {
      // HTTP 200 但内容为空：把"收到了什么"如实说出来，别只说一句"失败"
      const peek = raw.replace(/\s+/g, " ").trim().slice(0, 110);
      const got = hasReader
        ? `收到 ${chunks} 段 / ${bytes} 字节，${what} 0 段、思考 ${thinks} 段`
        : `没有 body 流，整段读了 ${bytes} 字节`;
      return {
        ok: false,
        text: peek ? `${got}，没解出${what}：${peek}` : `${got}：服务端一个字都没给`,
        retryable: true,
      };
    }
    if (opts.signal?.aborted) return { ok: false, text: "已取消", retryable: true };
    return { ok: true, text: cleaned, ms, model: settings.model };
  } catch (e: unknown) {
    const ms = Date.now() - started;
    const low = String(e).toLowerCase();

    // 已经收到内容就先把半篇交出去，别让它跟着异常一起丢掉
    const partial = clean(article);
    if (partial) {
      return { ok: true, text: partial, ms, model: settings.model, partial: true };
    }

    if (opts.signal?.aborted) return { ok: false, text: "已取消", retryable: true };

    if (low.includes("abort") || low.includes("cancel") || low.includes("timeout")) {
      const waited = Math.round(ms / 1000);
      // 响应头都没到 vs 头到了但 body 不动，是两种完全不同的病
      const where =
        headersMs === 0
          ? `${waited} 秒连响应头都没收到`
          : `响应头 ${(headersMs / 1000).toFixed(1)} 秒就到了，之后 ${waited - Math.round(headersMs / 1000)} 秒只收到 ${chunks} 段 / ${bytes} 字节，${what} 0 段、思考 ${thinks} 段`;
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
