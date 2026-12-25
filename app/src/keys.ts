/**
 * 服务商 key 的存取与「能不能用」的试探。
 *
 * 三条原则：
 * 1. **key 只进系统加密存储**（`expo-secure-store`，安卓侧是 Keystore 保护的密文），
 *    不进 SQLite、不进 AsyncStorage、不 console.log。浏览器里没有这套东西，
 *    就只放内存——刷新即失，界面上会如实说明。
 * 2. 界面**永远只显示后四位**。完整 key 没有任何理由出现在屏幕上，也就没有理由
 *    出现在截图里。
 * 3. 「保存」和「能用」是两件事。存下来只能说明字存进去了，所以保存后立刻发一次
 *    最小的真实请求——8 个 token 的 `hi`，成本约等于零，但能当场分出
 *    key 错 / 地址错 / 余额不足 / 网络不通。
 */
import { Platform } from "react-native";
import * as SecureStore from "expo-secure-store";

const K_PROVIDER = "vr.provider";
const K_BASE = "vr.baseUrl";
const K_MODEL = "vr.model";
const K_APIKEY = "vr.apiKey";

/** 预设里的 `base_url` 与网页版 `.streamlit/secrets.example.toml` 是同一批，别各写一套。 */
export type ProviderId =
  | "qianwen"
  | "qianwen-token"
  | "bailian"
  | "deepseek"
  | "moonshot"
  | "zhipu"
  | "siliconflow"
  | "custom";

export type Provider = {
  id: ProviderId;
  label: string;
  baseUrl: string;
  model: string;
  /** 一句话说明，选的时候看得见 */
  note: string;
};

/**
 * 千问AI平台（qianwenai.com）和百炼（Model Studio）是**两个前端入口、一套底层模型服务**。
 * 千问平台只有两种取法，官方文档写死的组合：
 *
 * | 取法 | key 前缀 | Base URL |
 * | 按量付费 | `sk-` 或 `sk-ws-` | `https://maas.qianwenaiapi.com/compatible-mode/v1` |
 * | Token Plan | `sk-sp-` | `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1` |
 *
 * 千问平台**不提供** Coding Plan——那是百炼侧的产品，别把两边的 key 配串。
 * 控制台「API Keys → 按量付费」上方会直接印出本条账号的地域地址，以那行为准。
 */
export const PROVIDERS: Provider[] = [
  {
    id: "qianwen",
    label: "千问AI平台 · 按量付费",
    baseUrl: "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1",
    model: "qwen3.8-flash",
    note: "sk- 或 sk-ws- 开头都算这档；有学生免费额度 + 300 元券",
  },
  {
    id: "qianwen-token",
    label: "千问AI平台 · Token Plan",
    baseUrl: "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1",
    model: "qwen3.8-flash",
    note: "只能是 sk-sp- 开头；订阅制，走专属地址",
  },
  {
    id: "bailian",
    label: "百炼（旧地址）",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    model: "qwen3.8-flash",
    note: "sk- 开头；在千问平台建的 key 别配这里，会 401",
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    baseUrl: "https://api.deepseek.com/v1",
    model: "deepseek-flash",
    note: "默认那家，便宜、快",
  },
  {
    id: "moonshot",
    label: "月之暗面",
    baseUrl: "https://api.moonshot.cn/v1",
    model: "kimi-k3",
    note: "只接受 temperature=1",
  },
  {
    id: "zhipu",
    label: "智谱",
    baseUrl: "https://open.bigmodel.cn/api/paas/v4",
    model: "glm-5.3-flash",
    note: "小模型便宜，但偏慢",
  },
  {
    id: "siliconflow",
    label: "硅基流动",
    baseUrl: "https://api.siliconflow.cn/v1",
    model: "deepseek-ai/DeepSeek-V4-Flash",
    note: "中转，价格更低",
  },
  {
    id: "custom",
    label: "自定义",
    baseUrl: "",
    model: "",
    note: "自己填地址和模型名",
  },
];

export type Settings = {
  provider: ProviderId;
  baseUrl: string;
  model: string;
  apiKey: string;
};

/** 浏览器里没有 SecureStore，用一个模块级变量顶着（刷新就没了，界面上会说）。 */
let webStore: Settings | null = null;
const isWeb = Platform.OS === "web";

/** 只露后四位。短于 8 位的一律不露，免得把整把 key 露出去。 */
export function maskKey(key: string): string {
  if (!key) return "";
  if (key.length <= 8) return "已保存";
  return `sk-…${key.slice(-4)}`;
}

export async function loadSettings(): Promise<Settings | null> {
  try {
    if (isWeb) return webStore;
    const [provider, baseUrl, model, apiKey] = await Promise.all([
      SecureStore.getItemAsync(K_PROVIDER),
      SecureStore.getItemAsync(K_BASE),
      SecureStore.getItemAsync(K_MODEL),
      SecureStore.getItemAsync(K_APIKEY),
    ]);
    if (!apiKey) return null;
    return {
      provider: (provider as ProviderId) ?? "qianwen",
      baseUrl: baseUrl ?? "",
      model: model ?? "",
      apiKey,
    };
  } catch {
    // 加密存储读不出来（换机、系统清过数据）就当没配，别让「我的」页整页崩掉
    return null;
  }
}

export async function saveSettings(s: Settings): Promise<void> {
  if (isWeb) {
    webStore = s;
    return;
  }
  await SecureStore.setItemAsync(K_PROVIDER, s.provider);
  await SecureStore.setItemAsync(K_BASE, s.baseUrl);
  await SecureStore.setItemAsync(K_MODEL, s.model);
  await SecureStore.setItemAsync(K_APIKEY, s.apiKey);
}

export async function clearSettings(): Promise<void> {
  if (isWeb) {
    webStore = null;
    return;
  }
  await Promise.all([
    SecureStore.deleteItemAsync(K_PROVIDER),
    SecureStore.deleteItemAsync(K_BASE),
    SecureStore.deleteItemAsync(K_MODEL),
    SecureStore.deleteItemAsync(K_APIKEY),
  ]);
}

export type PingResult = {
  ok: boolean;
  ms: number;
  /** 成功时说「通了」，失败时说人话的原因 */
  text: string;
};

/**
 * 发一次最小的真实请求。`max_tokens: 8` —— 费用约等于 0，但能区分四类错误。
 * 超时 15 秒：手机网络差的时候慢，也不能让它一直转。
 */
export async function pingProvider(s: Settings): Promise<PingResult> {
  const base = s.baseUrl.replace(/\/+$/, "");
  if (!base || !s.model || !s.apiKey) {
    return { ok: false, ms: 0, text: "地址、模型名、key 三样都要填" };
  }

  const started = Date.now();
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 15000);

  try {
    const res = await fetch(`${base}/chat/completions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${s.apiKey}`,
      },
      body: JSON.stringify({
        model: s.model,
        messages: [{ role: "user", content: "hi" }],
        max_tokens: 8,
        stream: false,
      }),
      signal: ctrl.signal,
    });
    const ms = Date.now() - started;

    if (res.ok) {
      const data = (await res.json().catch(() => null)) as
        | { choices?: { message?: { content?: string } }[] }
        | null;
      const reply = data?.choices?.[0]?.message?.content?.trim();
      return {
        ok: true,
        ms,
        text: reply ? `通了 · ${(ms / 1000).toFixed(1)} 秒 · 回了一句「${reply.slice(0, 12)}」` : `通了 · ${(ms / 1000).toFixed(1)} 秒`,
      };
    }

    // 失败要分档：这几种错的处理方式完全不同（改 key / 充钱 / 改模型名 / 换网络）
    const body = await res.text().catch(() => "");
    const brief = body.replace(/\s+/g, " ").slice(0, 120);
    if (res.status === 401 || res.status === 403) {
      return { ok: false, ms, text: `key 不被接受（${res.status}）：检查是不是复制少了字符、或者这个 key 属于另一家` };
    }
    if (res.status === 402 || res.status === 429) {
      return { ok: false, ms, text: `${res.status}：像是余额不足或被限流，先去控制台看一眼` };
    }
    if (res.status === 404) {
      return { ok: false, ms, text: `404：地址或模型名不对（${s.model}）。地址通常要以 /v1 结尾` };
    }
    return { ok: false, ms, text: `${res.status}：${brief || "服务商没给说明"}` };
  } catch (e: unknown) {
    const ms = Date.now() - started;
    const msg = String(e);
    if (msg.includes("abort") || msg.includes("Abort")) {
      return { ok: false, ms, text: "15 秒没回应：网络不通，或者地址错了" };
    }
    return { ok: false, ms, text: `连不上：${msg}` };
  } finally {
    clearTimeout(timer);
  }
}
