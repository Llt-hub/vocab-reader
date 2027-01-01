/**
 * 背单词第一屏（M1 的界面部分）。
 *
 * 有意做得比网页版"更像 App"的三处：卡片占满一屏、四个档位是拇指够得着的 2×2 大按钮、
 * 顶部只有一行进度。网页版那一屏要同时容纳侧栏和生成设置，手机上挤不下。
 *
 * 状态全部来自 `./session`（真机落 SQLite，浏览器只在内存），这个组件只管画。
 */
import { useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  Animated,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

import { C } from "./theme";
import { RESULT_LABELS, RESULTS, type Result } from "./types";
import type { Session } from "./session";

/** 四个档位的配色：浅底深字，看着像选项而不像警告。 */
const TONE: Record<Result, { bg: string; text: string; line: string }> = {
  unknown: { bg: "#FFF1F1", text: "#D93A3A", line: "#FFD6D6" },
  hard: { bg: "#FFF6EC", text: "#B26A00", line: "#FFE2BF" },
  known: { bg: "#EDF5FF", text: "#1F6FCC", line: "#D3E6FF" },
  easy: { bg: "#EDFAF3", text: "#12805A", line: "#CDEEDF" },
};

export default function StudyScreen({ session }: { session: Session }) {
  const { loading, error, words, marks, index, resumed, kind, dueCount, recorded, answer, back, canBack, nextBatch } =
    session;
  const [revealed, setRevealed] = useState(false);
  const fade = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    Animated.timing(fade, {
      toValue: revealed ? 1 : 0,
      duration: 160,
      useNativeDriver: true,
    }).start();
  }, [revealed, fade]);

  if (loading) {
    return (
      <View style={[s.page, s.center]}>
        <StatusBar style="dark" />
        <ActivityIndicator color={C.primary} />
        <Text style={s.hint}>正在读词库…</Text>
      </View>
    );
  }

  if (words.length === 0) {
    return (
      <View style={[s.page, s.center]}>
        <StatusBar style="dark" />
        <Text style={s.hint}>取不到词：{error ?? "这一批是空的"}</Text>
      </View>
    );
  }

  const total = words.length;
  const done = index >= total;

  if (done) {
    const forgotten = marks.filter((m) => m === "unknown").length;
    return (
      <View style={[s.page, s.center]}>
        <StatusBar style="dark" />
        <Text style={s.endTitle}>这一批背完了</Text>
        <Text style={s.endLine}>
          {total} 个词 · 忘了 {forgotten} 个 · 想起及以上 {total - forgotten} 个
        </Text>
        <Text style={s.endNote}>
          {kind === "review" ? "这批是今天到期的复习词" : "这批是新词"}
          {" · "}已记在这台手机里，杀掉进程重开还在。
        </Text>
        {dueCount > 0 ? (
          <Text style={s.endNote}>今天还有 {dueCount} 个到期</Text>
        ) : null}
        <Pressable
          style={({ pressed }) => [s.primary, pressed && s.primaryPressed]}
          onPress={() => {
            setRevealed(false);
            nextBatch();
          }}
        >
          <Text style={s.primaryText}>再来一批</Text>
        </Pressable>
        {canBack ? (
          <Pressable
            style={({ pressed }) => [s.ghost, pressed && s.ghostPressed]}
            onPress={() => {
              setRevealed(false);
              back();
            }}
            hitSlop={8}
          >
            <Text style={s.ghostText}>‹ 退回上一个，改一下</Text>
          </Pressable>
        ) : null}
        {error ? <Text style={s.errLine}>有一条记录没写进去：{error}</Text> : null}
      </View>
    );
  }

  const word = words[index];
  const pct = Math.round((index / total) * 100);

  return (
    <View style={s.page}>
      <StatusBar style="dark" />

      <View style={s.head}>
        <View style={s.headLeft}>
          <Text style={s.brand}>背词短文</Text>
          {resumed ? (
            <View style={s.tag}>
              <Text style={s.tagText}>续上次</Text>
            </View>
          ) : null}
        </View>
        <View style={s.headRight}>
          {canBack ? (
            <Pressable
              style={({ pressed }) => [s.backBtn, pressed && s.backPressed]}
              onPress={() => {
                setRevealed(false);
                back();
              }}
              hitSlop={8}
            >
              <Text style={s.backText}>‹ 退回</Text>
            </Pressable>
          ) : null}
          <Text style={s.counter}>
            {index + 1} / {total}
          </Text>
        </View>
      </View>
      <View style={s.track}>
        <View style={[s.trackFill, { width: `${pct}%` }]} />
      </View>

      <Pressable style={s.card} onPress={() => setRevealed(true)}>
        <View style={s.cardBody}>
          <View style={s.cardTop}>
            {word.phonetic ? <Text style={s.phonetic}>/{word.phonetic}/</Text> : null}
            {word.pos ? (
              <View style={s.posPill}>
                <Text style={s.posText}>{word.pos}</Text>
              </View>
            ) : null}
          </View>

          <Text style={s.word} adjustsFontSizeToFit numberOfLines={1}>
            {word.word}
          </Text>

          {revealed ? (
            <Animated.View style={[s.defWrap, { opacity: fade }]}>
              <View style={s.divider} />
              <Text style={s.definition}>{word.definition}</Text>
            </Animated.View>
          ) : (
            <Text style={s.tapHint}>点一下看释义</Text>
          )}
        </View>
      </Pressable>

      <View style={s.grid}>
        {RESULTS.map((r) => (
          <Pressable
            key={r}
            style={({ pressed }) => [
              s.toneBtn,
              { backgroundColor: TONE[r].bg, borderColor: TONE[r].line },
              pressed && s.tonePressed,
            ]}
            onPress={() => {
              answer(r);
              setRevealed(false);
            }}
          >
            <Text style={[s.toneText, { color: TONE[r].text }]}>
              {RESULT_LABELS[r]}
            </Text>
          </Pressable>
        ))}
      </View>

      <Text style={s.foot}>
        {dueCount > 0 ? `今天到期 ${dueCount} 个 · ` : ""}
        已记录 {recorded} 次 · 词库 ECDICT（MIT）
      </Text>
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
    paddingBottom: 28,
  },
  center: { alignItems: "center", justifyContent: "center" },

  head: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  headLeft: { flexDirection: "row", alignItems: "center", gap: 8 },
  headRight: { flexDirection: "row", alignItems: "center", gap: 10 },
  brand: { fontSize: 15, fontWeight: "600", color: C.muted, letterSpacing: 0.4 },
  counter: { fontSize: 15, fontWeight: "600", color: C.ink },
  backBtn: {
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 8,
    backgroundColor: "#F1F2F4",
  },
  backPressed: { opacity: 0.6 },
  backText: { fontSize: 13, fontWeight: "600", color: C.muted },
  tag: {
    backgroundColor: "#FFF1F1",
    borderRadius: 6,
    paddingHorizontal: 6,
    paddingVertical: 1,
  },
  tagText: { fontSize: 11, color: C.primary, fontWeight: "600" },

  track: {
    height: 6,
    borderRadius: 3,
    backgroundColor: "#E9EAEE",
    marginTop: 10,
    overflow: "hidden",
  },
  trackFill: { height: 6, borderRadius: 3, backgroundColor: C.primary },

  card: {
    flex: 1,
    backgroundColor: C.card,
    borderRadius: 22,
    marginTop: 20,
    marginBottom: 18,
    paddingVertical: 26,
    paddingHorizontal: 24,
    borderWidth: 1,
    borderColor: C.line,
    // Android 用 elevation，iOS/web 用阴影，两套都写
    elevation: 3,
    shadowColor: "#000",
    shadowOpacity: 0.06,
    shadowRadius: 16,
    shadowOffset: { width: 0, height: 6 },
  },
  cardBody: { flex: 1, justifyContent: "center" },
  cardTop: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
  phonetic: { fontSize: 16, color: C.muted },
  posPill: {
    backgroundColor: "#F1F2F4",
    borderRadius: 6,
    paddingHorizontal: 7,
    paddingVertical: 2,
  },
  posText: { fontSize: 12, color: C.muted },

  word: {
    fontSize: 42,
    fontWeight: "700",
    color: C.ink,
    marginTop: 16,
    letterSpacing: 0.3,
    textAlign: "center",
  },
  defWrap: { marginTop: 26 },
  divider: { height: 1, backgroundColor: C.line, marginBottom: 16 },
  definition: { fontSize: 17, lineHeight: 27, color: C.ink },
  tapHint: {
    fontSize: 14,
    color: "#B9BCC4",
    marginTop: 24,
    textAlign: "center",
  },

  grid: {
    flexDirection: "row",
    flexWrap: "wrap",
    justifyContent: "space-between",
    marginTop: 22,
    rowGap: 12,
  },
  toneBtn: {
    width: "48.5%",
    height: 58,
    borderRadius: 14,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  tonePressed: { opacity: 0.72, transform: [{ scale: 0.985 }] },
  toneText: { fontSize: 17, fontWeight: "600" },

  foot: {
    marginTop: 14,
    fontSize: 12,
    color: "#B9BCC4",
    textAlign: "center",
  },

  hint: { marginTop: 12, fontSize: 14, color: C.muted },
  endTitle: { fontSize: 26, fontWeight: "700", color: C.ink },
  endLine: { fontSize: 16, color: C.ink, marginTop: 14 },
  endNote: {
    fontSize: 13,
    color: C.muted,
    marginTop: 12,
    lineHeight: 20,
    textAlign: "center",
    maxWidth: 300,
  },
  errLine: {
    fontSize: 12,
    color: "#D93A3A",
    marginTop: 18,
    textAlign: "center",
    maxWidth: 300,
  },
  primary: {
    marginTop: 28,
    backgroundColor: C.primary,
    borderRadius: 14,
    paddingHorizontal: 34,
    paddingVertical: 15,
  },
  primaryPressed: { opacity: 0.85 },
  primaryText: { color: "#fff", fontSize: 17, fontWeight: "600" },
  ghost: { marginTop: 14, paddingHorizontal: 18, paddingVertical: 10 },
  ghostPressed: { opacity: 0.6 },
  ghostText: { fontSize: 14, color: C.muted },
});
