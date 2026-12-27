/**
 * 「我的」：服务商 key 的填写、保存与当场验证（M3 的第一步）。
 *
 * 为什么先做这一页而不是直接做生成：手机上没有 `secrets.toml`，key 得有个地方落。
 * 这块做扎实了，M2 的生成才有东西可调。
 *
 * 交互上的两个取舍：
 * - **保存后立刻测一次**：只存下来不能证明它能用，401 / 402 / 404 三种错的处理
 *   方式完全不同（换 key / 充钱 / 改模型名），当场分清才不至于到生成时才撞墙。
 * - **保存成功就清空输入框**：屏幕上只留 `sk-…后四位`，减少截图带出整把 key 的机会。
 */
import { useEffect, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

import { C } from "./theme";
import {
  PROVIDERS,
  clearSettings,
  loadSettings,
  maskKey,
  pingProvider,
  saveSettings,
  type ProviderId,
  type Settings,
} from "./keys";

export default function MeScreen() {
  const [saved, setSaved] = useState<Settings | null>(null);
  const [provider, setProvider] = useState<ProviderId>("qianwen");
  const [baseUrl, setBaseUrl] = useState(PROVIDERS[0].baseUrl);
  const [model, setModel] = useState(PROVIDERS[0].model);
  const [keyInput, setKeyInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [line, setLine] = useState<{ ok: boolean; text: string } | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    void (async () => {
      const cfg = await loadSettings();
      if (cfg) {
        setSaved(cfg);
        setProvider(cfg.provider);
        setBaseUrl(cfg.baseUrl);
        setModel(cfg.model);
      }
      setReady(true);
    })();
  }, []);

  const pickProvider = (id: ProviderId) => {
    setProvider(id);
    const p = PROVIDERS.find((x) => x.id === id);
    if (p && p.id !== "custom") {
      setBaseUrl(p.baseUrl);
      setModel(p.model);
    }
    setLine(null);
  };

  const onSave = async () => {
    const key = keyInput.trim() || saved?.apiKey || "";
    if (!key) {
      setLine({ ok: false, text: "先把 key 贴进来" });
      return;
    }
    const next: Settings = { provider, baseUrl: baseUrl.trim(), model: model.trim(), apiKey: key };

    setBusy(true);
    setLine(null);
    try {
      await saveSettings(next);
      setSaved(next);
      setKeyInput("");
      const r = await pingProvider(next);
      setLine({ ok: r.ok, text: r.text });
    } catch (e: unknown) {
      setLine({ ok: false, text: `保存失败：${String(e)}` });
    } finally {
      setBusy(false);
    }
  };

  const onClear = async () => {
    await clearSettings();
    setSaved(null);
    setKeyInput("");
    setLine(null);
  };

  const note = PROVIDERS.find((p) => p.id === provider)?.note ?? "";

  return (
    <View style={s.page}>
      <StatusBar style="dark" />

      <View style={s.head}>
        <Text style={s.brand}>背词短文</Text>
        <View style={[s.tag, saved ? s.tagOn : null]}>
          <Text style={[s.tagText, saved ? s.tagTextOn : null]}>
            {saved ? "已配置" : "未配置"}
          </Text>
        </View>
      </View>

      <ScrollView
        style={s.scroll}
        contentContainerStyle={s.scrollBody}
        keyboardShouldPersistTaps="handled"
      >
        <Text style={s.title}>服务商 key</Text>
        <Text style={s.sub}>
          生成短文要调一次模型，key 只存在这台手机的系统加密存储里——不进数据库、不上传、
          界面上也只显示后四位。
        </Text>

        {!ready ? null : (
          <>
            <Text style={s.label}>选一家</Text>
            <View style={s.chips}>
              {PROVIDERS.map((p) => {
                const on = provider === p.id;
                return (
                  <Pressable
                    key={p.id}
                    onPress={() => pickProvider(p.id)}
                    style={({ pressed }) => [s.chip, on && s.chipOn, pressed && s.pressed]}
                  >
                    <Text style={[s.chipText, on && s.chipTextOn]}>{p.label}</Text>
                  </Pressable>
                );
              })}
            </View>
            {note ? <Text style={s.note}>{note}</Text> : null}

            <Text style={s.label}>key</Text>
            <TextInput
              style={s.input}
              value={keyInput}
              onChangeText={setKeyInput}
              placeholder={saved ? `已保存 ${maskKey(saved.apiKey)}，重新贴会覆盖` : "sk- 开头那一长串"}
              placeholderTextColor="#B9BCC4"
              autoCapitalize="none"
              autoCorrect={false}
              spellCheck={false}
            />
            {saved ? (
              <Text style={s.hint}>
                当前用的是 {maskKey(saved.apiKey)}（{saved.model}）
              </Text>
            ) : null}

            <Text style={s.label}>模型</Text>
            <TextInput
              style={s.input}
              value={model}
              onChangeText={setModel}
              placeholder="例如 qwen3.8-flash"
              placeholderTextColor="#B9BCC4"
              autoCapitalize="none"
              autoCorrect={false}
              spellCheck={false}
            />

            <Text style={s.label}>地址</Text>
            <TextInput
              style={s.input}
              value={baseUrl}
              onChangeText={setBaseUrl}
              placeholder="https://.../v1"
              placeholderTextColor="#B9BCC4"
              autoCapitalize="none"
              autoCorrect={false}
              spellCheck={false}
            />

            <Pressable
              onPress={onSave}
              disabled={busy}
              style={({ pressed }) => [s.primary, (pressed || busy) && s.pressed]}
            >
              {busy ? (
                <View style={s.busyRow}>
                  <ActivityIndicator color="#fff" size="small" />
                  <Text style={s.primaryText}>正在测…</Text>
                </View>
              ) : (
                <Text style={s.primaryText}>保存并测试</Text>
              )}
            </Pressable>

            {line ? (
              <Text style={[s.line, line.ok ? s.lineOk : s.lineFail]}>{line.text}</Text>
            ) : (
              <Text style={s.lineHint}>
                保存后会真发一次 8 个 token 的请求，费用约等于 0
              </Text>
            )}

            {saved ? (
              <Pressable onPress={onClear} style={s.clearBtn} hitSlop={8}>
                <Text style={s.clearText}>清除这台手机上的 key</Text>
              </Pressable>
            ) : null}

            <View style={s.divider} />

            <Text style={s.foot}>
              服务商认的是明文 key，别外传、别贴截图。一次充两三块就够写很多篇；
              想换一家随时回来改，旧的会被覆盖。
            </Text>
          </>
        )}
      </ScrollView>
    </View>
  );
}

const s = StyleSheet.create({
  page: {
    flex: 1,
    backgroundColor: C.bg,
    // 顶部安全区由 Shell 统一补，这里只留内容自己的呼吸空间
    paddingTop: 24,
    paddingHorizontal: 20,
    paddingBottom: 12,
  },
  head: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  brand: { fontSize: 15, fontWeight: "600", color: C.muted, letterSpacing: 0.4 },
  tag: {
    backgroundColor: "#F1F2F4",
    borderRadius: 6,
    paddingHorizontal: 7,
    paddingVertical: 2,
  },
  tagOn: { backgroundColor: "#EDFAF3" },
  tagText: { fontSize: 11, color: C.muted, fontWeight: "600" },
  tagTextOn: { color: "#12805A" },

  scroll: { flex: 1 },
  scrollBody: { paddingTop: 22, paddingBottom: 24 },

  title: { fontSize: 26, fontWeight: "700", color: C.ink },
  sub: { fontSize: 14, lineHeight: 22, color: C.muted, marginTop: 10 },

  label: { fontSize: 13, fontWeight: "600", color: C.ink, marginTop: 22, marginBottom: 8 },

  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: C.line,
    backgroundColor: C.card,
  },
  chipOn: { borderColor: C.primary, backgroundColor: "#FFF1F1" },
  chipText: { fontSize: 13, color: C.ink },
  chipTextOn: { color: C.primary, fontWeight: "600" },
  note: { fontSize: 12, color: "#B9BCC4", marginTop: 8 },

  input: {
    backgroundColor: C.card,
    borderWidth: 1,
    borderColor: C.line,
    borderRadius: 12,
    paddingHorizontal: 13,
    paddingVertical: 12,
    fontSize: 15,
    color: C.ink,
  },
  hint: { fontSize: 12, color: C.muted, marginTop: 8 },

  primary: {
    marginTop: 26,
    backgroundColor: C.primary,
    borderRadius: 14,
    paddingVertical: 15,
    alignItems: "center",
  },
  primaryText: { color: "#fff", fontSize: 17, fontWeight: "600" },
  busyRow: { flexDirection: "row", alignItems: "center", gap: 8 },
  pressed: { opacity: 0.8 },

  line: { fontSize: 13, lineHeight: 21, marginTop: 14 },
  lineOk: { color: "#12805A" },
  lineFail: { color: "#D93A3A" },
  lineHint: { fontSize: 12, color: "#B9BCC4", marginTop: 14 },

  clearBtn: { marginTop: 22, alignSelf: "flex-start" },
  clearText: { fontSize: 13, color: "#D93A3A" },

  divider: { height: 1, backgroundColor: C.line, marginTop: 26 },
  foot: { fontSize: 12, lineHeight: 20, color: "#B9BCC4", marginTop: 16 },
});
