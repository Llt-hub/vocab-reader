/**
 * 「生成」页：用这一批词在手机上直接写一篇英语短文。
 *
 * 三件事：
 * 1. **选词有四个入口**——这一批背的 / 今天到期的 / 这一批里背错的 / 自己挑几个。
 *    前三个直接来自 `session`（和背单词页同一批词，不是另建一批），第四个走 `session.lookup`。
 * 2. **点词看释义**：正文里的目标词是嵌套 `Text`，点一下从底部升一块浮层。
 *    浮层**不自动消失**（释义通常两行以上，2 秒读不完），点别处或再点同一个词才收。
 * 3. **失败分档**：401/402/404 各说各的，429 和超时给「再试一次」。
 *
 * 为什么浮层只占下半屏、不做全屏弹窗：读第三段时查个词，关掉浮层还得在第三段——
 * 全屏弹窗会把阅读位置弄丢。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import { coverage, segment, type Piece } from "./highlight";
import { GENRES, LEVELS, generateArticle, type Genre, type Level } from "./generate";
import type { Session } from "./session";
import { C } from "./theme";
import type { Word } from "./types";

type SourceId = "batch" | "due" | "wrong" | "pick";

const SOURCES: { id: SourceId; label: string }[] = [
  { id: "batch", label: "这一批" },
  { id: "due", label: "今天到期" },
  { id: "wrong", label: "背错的" },
  { id: "pick", label: "自己挑" },
];

const SOURCE_HINT: Record<SourceId, string> = {
  batch: "正在背的这一批，最常用",
  due: "到期该复习的词，欠得最久的在前",
  wrong: "这一批里点了「忘了」或「吃力」的",
  pick: "输入几个词，逗号和空格都行，最多 12 个",
};

type Status = "idle" | "running" | "done" | "fail";

export default function GenerateScreen({ session }: { session: Session }) {
  const [source, setSource] = useState<SourceId>("batch");
  const [genre, setGenre] = useState<Genre>("叙事");
  const [level, setLevel] = useState<Level>("AUTO");
  const [manual, setManual] = useState("");
  const [status, setStatus] = useState<Status>("idle");
  const [article, setArticle] = useState("");
  const [pieces, setPieces] = useState<Piece[]>([]);
  const [usedWords, setUsedWords] = useState<Word[]>([]);
  const [total, setTotal] = useState(0);
  const [missedLine, setMissedLine] = useState("");
  const [failText, setFailText] = useState("");
  const [canRetry, setCanRetry] = useState(false);
  const [sel, setSel] = useState<Word | null>(null);
  const [elapsed, setElapsed] = useState(0);
  /** 流式收到的正文。每 500ms 刷一次界面，不是每个 token 都 setState。 */
  const [live, setLive] = useState("");
  const liveRef = useRef("");
  /** 模型在吐思考内容（qwen3 thinking）：说明链路活着，只是还没到正文。 */
  const [thinking, setThinking] = useState(false);
  const thinkRef = useRef(false);

  const abortRef = useRef<AbortController | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopTimer = useCallback(() => {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  useEffect(() => stopTimer, [stopTimer]);

  /** 释义按原词索引：正文里命中的是目标词本身，不是那个变形。 */
  const defs = useMemo(() => {
    const m = new Map<string, Word>();
    for (const w of usedWords) m.set(w.word, w);
    return m;
  }, [usedWords]);

  const collect = useCallback(async (): Promise<Word[]> => {
    if (source === "batch") return session.words;
    if (source === "due") return session.dueWords;
    if (source === "wrong") {
      return session.words.filter((_, i) => {
        const m = session.marks[i];
        return m === "unknown" || m === "hard";
      });
    }
    const names = manual
      .split(/[,，、\s]+/)
      .map((x) => x.trim().toLowerCase())
      .filter((x) => /^[a-z][a-z'-]*$/.test(x));
    return session.lookup([...new Set(names)].slice(0, 12));
  }, [source, session, manual]);

  const run = useCallback(async () => {
    if (status === "running") return;

    setSel(null);
    setMissedLine("");
    const picked = await collect();
    if (picked.length === 0) {
      const why =
        source === "pick"
          ? "没认出这几个词：检查拼写，或者先去背单词页把它们背过"
          : source === "wrong"
            ? "这一批里还没有点「忘了」或「吃力」的词"
            : source === "due"
              ? "今天没有到期的词"
              : "还没拿到这一批词，等一下再点";
      setStatus("fail");
      setFailText(why);
      setCanRetry(false);
      return;
    }

    const names = picked.map((w) => w.word);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setStatus("running");
    setElapsed(0);
    setFailText("");

    const t0 = Date.now();
    liveRef.current = "";
    thinkRef.current = false;
    setLive("");
    setThinking(false);
    stopTimer();
    // 计时和流式正文走同一个节拍：500ms 一次，避免每个 token 都重渲染
    timerRef.current = setInterval(() => {
      setElapsed(Math.floor((Date.now() - t0) / 500) / 2);
      setLive(liveRef.current);
      setThinking(thinkRef.current);
    }, 500);

    const res = await generateArticle(names, genre, level, {
      signal: ctrl.signal,
      onDelta: (d) => {
        liveRef.current += d;
        thinkRef.current = false;
      },
      onThinking: () => {
        thinkRef.current = true;
      },
    });
    stopTimer();
    setLive("");

    if (res.ok) {
      const parts = segment(res.article, names);
      // 「用上了几个」纯本地判定，与网页版覆盖率同一套规则——不额外请求、不多花 token
      const cov = coverage(parts, names);
      setArticle(res.article);
      setPieces(parts);
      setUsedWords(picked);
      setTotal(names.length);
      setStatus("done");
      const missed =
        cov.missed.length > 0 ? `有 ${cov.missed.length} 个词没写进去：${cov.missed.join("、")}` : "";
      setMissedLine(
        res.partial
          ? ["只写到一半就断了，下面是已经收到的部分", missed].filter(Boolean).join("；")
          : missed
      );
    } else {
      setStatus("fail");
      setFailText(res.text);
      setCanRetry(res.retryable);
    }
  }, [status, collect, source, genre, level, stopTimer]);

  const cancel = () => {
    abortRef.current?.abort();
    stopTimer();
    setStatus("idle");
  };

  const busy = status === "running";
  const wordCount = article.split(/\s+/).filter(Boolean).length;
  const usedCount = total - coverage(pieces, usedWords.map((w) => w.word)).missed.length;

  return (
    <View style={s.root}>
      <ScrollView contentContainerStyle={s.scroll} keyboardShouldPersistTaps="handled">
        <Text style={s.title}>用这批词写一篇</Text>
        <Text style={s.sub}>
          {session.words.length > 0
            ? `当前这一批 ${session.words.length} 个词 · 今天到期 ${session.dueCount} 个`
            : "还没拿到词"}
        </Text>

        <Text style={s.label}>从哪取词</Text>
        <View style={s.chips}>
          {SOURCES.map((o) => {
            const on = source === o.id;
            return (
              <Pressable
                key={o.id}
                style={[s.chip, on && s.chipOn]}
                onPress={() => setSource(o.id)}
                accessibilityRole="button"
                accessibilityState={{ selected: on }}
              >
                <Text style={[s.chipText, on && s.chipTextOn]}>{o.label}</Text>
              </Pressable>
            );
          })}
        </View>
        <Text style={s.hint}>{SOURCE_HINT[source]}</Text>

        {source === "pick" ? (
          <TextInput
            style={s.input}
            value={manual}
            onChangeText={setManual}
            placeholder="例如 isolate, coherent, empirical"
            placeholderTextColor={C.muted}
            autoCapitalize="none"
            autoCorrect={false}
          />
        ) : null}

        <Text style={s.label}>文体</Text>
        <View style={s.chips}>
          {GENRES.map((g) => {
            const on = genre === g;
            return (
              <Pressable
                key={g}
                style={[s.chip, on && s.chipOn]}
                onPress={() => setGenre(g)}
                accessibilityRole="button"
                accessibilityState={{ selected: on }}
              >
                <Text style={[s.chipText, on && s.chipTextOn]}>{g}</Text>
              </Pressable>
            );
          })}
        </View>

        <Text style={s.label}>水平</Text>
        <View style={s.chips}>
          {LEVELS.map((l) => {
            const on = level === l.id;
            return (
              <Pressable
                key={l.id}
                style={[s.chip, on && s.chipOn]}
                onPress={() => setLevel(l.id)}
                accessibilityRole="button"
                accessibilityState={{ selected: on }}
              >
                <Text style={[s.chipText, on && s.chipTextOn]}>{l.label}</Text>
              </Pressable>
            );
          })}
        </View>

        <Pressable
          style={({ pressed }) => [s.go, busy && s.goBusy, pressed && s.goPressed]}
          onPress={busy ? cancel : run}
          accessibilityRole="button"
        >
          {busy ? (
            <>
              <ActivityIndicator color="#fff" />
              <Text style={s.goText}>
                {thinking
                  ? `模型在思考…${elapsed.toFixed(1)} 秒（点一下取消）`
                  : live
                    ? `正在写…${elapsed.toFixed(1)} 秒（点一下取消）`
                    : `等待中…${elapsed.toFixed(1)} 秒（点一下取消）`}
              </Text>
            </>
          ) : (
            <Text style={s.goText}>写一篇</Text>
          )}
        </Pressable>

        {busy && live ? (
          <View style={s.liveBox}>
            <Text style={s.liveText}>
              {live.length > 900 ? "…" + live.slice(-900) : live}
            </Text>
          </View>
        ) : null}

        {status === "fail" ? (
          <View style={s.fail}>
            <Text style={s.failText}>{failText}</Text>
            {canRetry ? (
              <Pressable onPress={run} style={s.retry} accessibilityRole="button">
                <Text style={s.retryText}>再试一次</Text>
              </Pressable>
            ) : null}
          </View>
        ) : null}

        {status === "done" ? (
          <View style={s.card}>
            <Text style={s.meta}>
              {wordCount} 词 · 用上 {usedCount}/{total} 个目标词 · 点带底色的词看释义
            </Text>
            <Text style={s.article}>
              {pieces.map((p, i) =>
                p.word ? (
                  <Text
                    key={i}
                    style={s.hit}
                    onPress={() => setSel(defs.get(p.word as string) ?? null)}
                    suppressHighlighting
                  >
                    {p.text}
                  </Text>
                ) : (
                  <Text key={i}>{p.text}</Text>
                )
              )}
            </Text>
            {missedLine ? <Text style={s.missed}>{missedLine}</Text> : null}
          </View>
        ) : null}
      </ScrollView>

      {/* 浮层：点别处收起，自己不消失 */}
      {sel ? (
        <Pressable style={s.backdrop} onPress={() => setSel(null)} accessibilityRole="button">
          <Pressable style={s.sheet} onPress={() => {}}>
            <View style={s.sheetHead}>
              <Text style={s.sheetWord}>{sel.word}</Text>
              {sel.pos ? <Text style={s.sheetPos}>{sel.pos}</Text> : null}
            </View>
            {sel.phonetic ? <Text style={s.sheetPhon}>{sel.phonetic}</Text> : null}
            <ScrollView style={s.sheetBody}>
              <Text style={s.sheetDef}>{sel.definition || "词库里没有这条释义"}</Text>
            </ScrollView>
            <Text style={s.sheetFoot}>点空白处收起</Text>
          </Pressable>
        </Pressable>
      ) : null}
    </View>
  );
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: C.bg },
  scroll: { padding: 16, paddingBottom: 32 },

  title: { fontSize: 22, fontWeight: "700", color: C.ink },
  sub: { fontSize: 12, color: C.muted, marginTop: 4, marginBottom: 14 },

  label: { fontSize: 12, fontWeight: "600", color: C.muted, marginTop: 12, marginBottom: 6 },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: {
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: C.line,
    backgroundColor: C.card,
  },
  chipOn: { borderColor: C.primary, backgroundColor: "#FFF1F1" },
  chipText: { fontSize: 13, color: C.ink },
  chipTextOn: { color: C.primary, fontWeight: "600" },
  hint: { fontSize: 11, color: C.muted, marginTop: 6 },

  input: {
    marginTop: 10,
    borderWidth: 1,
    borderColor: C.line,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
    color: C.ink,
    backgroundColor: C.card,
  },

  go: {
    marginTop: 20,
    backgroundColor: C.primary,
    borderRadius: 12,
    paddingVertical: 14,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
  goBusy: { backgroundColor: "#C93A3A" },
  goPressed: { opacity: 0.86 },
  goText: { color: "#fff", fontSize: 16, fontWeight: "700" },

  fail: {
    marginTop: 14,
    backgroundColor: "#FFF1F1",
    borderRadius: 10,
    padding: 12,
    borderWidth: 1,
    borderColor: "#FFD6D6",
  },
  failText: { color: "#B3261E", fontSize: 13, lineHeight: 19 },
  retry: { marginTop: 8, alignSelf: "flex-start" },
  retryText: { color: "#B3261E", fontWeight: "700", fontSize: 13, textDecorationLine: "underline" },

  liveBox: {
    marginTop: 14,
    backgroundColor: C.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: C.line,
    padding: 14,
    maxHeight: 260,
    overflow: "hidden",
  },
  liveText: { color: C.ink, fontSize: 15, lineHeight: 23 },

  card: {
    marginTop: 16,
    backgroundColor: C.card,
    borderRadius: 14,
    padding: 16,
    borderWidth: 1,
    borderColor: C.line,
  },
  meta: { fontSize: 11, color: C.muted, marginBottom: 10 },
  article: { fontSize: 16, lineHeight: 27, color: C.ink },
  hit: { color: "#1F6FCC", backgroundColor: "#EDF5FF", fontWeight: "600" },
  missed: { marginTop: 10, fontSize: 11, color: C.muted },

  backdrop: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: "rgba(20,22,30,0.12)",
    justifyContent: "flex-end",
  },
  sheet: {
    backgroundColor: C.card,
    borderTopLeftRadius: 16,
    borderTopRightRadius: 16,
    paddingHorizontal: 18,
    paddingTop: 14,
    paddingBottom: 18,
    maxHeight: "40%",
    borderTopWidth: 1,
    borderColor: C.line,
  },
  sheetHead: { flexDirection: "row", alignItems: "baseline", gap: 8 },
  sheetWord: { fontSize: 20, fontWeight: "700", color: C.ink },
  sheetPos: { fontSize: 12, color: C.muted },
  sheetPhon: { fontSize: 13, color: C.muted, marginTop: 2 },
  sheetBody: { marginTop: 10 },
  sheetDef: { fontSize: 15, lineHeight: 23, color: C.ink },
  sheetFoot: { marginTop: 10, fontSize: 11, color: C.muted },
});
