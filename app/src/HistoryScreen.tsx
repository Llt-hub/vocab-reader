/**
 * 「历史」页：生成过的短文，按日期分组、可凭一个词找回、点开能读、能整篇翻成中文、能导出。
 *
 * 与「生成」页共用 `ArticleView`——正文高亮、点词浮层、逐段对照只有一份实现，
 * 否则「历史里点词不弹释义」这种 bug 只会在真机上被发现。
 *
 * 释义不随文章一起存：库里只有词名，点开某篇时用 `session.lookup()` 现查词库。
 * 这样词库换了释义，历史阅读跟着更新；article 表也不会因为存重复释义而膨胀。
 *
 * 译文则必须落库：一次翻译要真金白银调 API，不能每次打开重翻一遍。
 * 存在 `article.translation`，段数与原文字段一一对应。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import ArticleView from "./ArticleView";
import { getArticle, saveTranslation, supported, useArticles, type Article } from "./articles";
import { shareText } from "./exportFile";
import {
  articleText,
  clockLabel,
  dayLabel,
  excerpt,
  fileStamp,
  LEVEL_SHORT,
  SOURCE_SHORT,
  wordsCsv,
} from "./exportText";
import type { Session } from "./session";
import { useStudyDbOptional } from "./studyDb";
import { C } from "./theme";
import { paragraphs, translateArticle } from "./translate";
import type { Word } from "./types";

type TrState = "idle" | "running" | "fail";
type ExportKind = "txt" | "txtZh" | "csv";

export default function HistoryScreen({
  session,
  active,
  openId = 0,
  onOpened,
}: {
  session: Session;
  /** 当前是不是这个 tab（三页同时挂载，靠它触发重读）。 */
  active: boolean;
  /** 生成页刚写完那篇的 id：非 0 就自动打开它的详情（0 = 没有请求）。 */
  openId?: number;
  /** 打开完告诉 Shell 可以清掉了，否则每次切回历史都会自己弹出来。 */
  onOpened?: () => void;
}) {
  const hist = useArticles(active);
  const db = useStudyDbOptional();
  const insets = useSafeAreaInsets();
  const [detail, setDetail] = useState<Article | null>(null);
  const [words, setWords] = useState<Word[]>([]);

  const [tr, setTr] = useState<string[] | null>(null);
  const [showTr, setShowTr] = useState(false);
  const [trState, setTrState] = useState<TrState>("idle");
  const [trMsg, setTrMsg] = useState("");
  const [trWhole, setTrWhole] = useState("");
  const [secs, setSecs] = useState(0);
  const [got, setGot] = useState(0);
  const [note, setNote] = useState("");
  const [expOpen, setExpOpen] = useState(false);

  const trCtrl = useRef<AbortController | null>(null);
  const tick = useRef<ReturnType<typeof setInterval> | null>(null);

  /**
   * 顶部安全区由 Shell 统一补过一次了（见 Shell.tsx），这里只留内容留白。
   * 详情页那条 bar 之所以曾经被状态栏压住，是因为四个页面没有一个地方统一补 top；
   * 现在补在 Shell 的 body 上，固定 bar 和滚动内容一起往下让。
   */
  const padTop = 16;

  const stopTick = useCallback(() => {
    if (tick.current) {
      clearInterval(tick.current);
      tick.current = null;
    }
  }, []);

  // 换一篇（或退回列表）时把译文相关的临时状态全清掉：
  // 不清的话上一篇的中文会挂到这一篇的段落下，看起来像「翻译串位」。
  useEffect(() => {
    trCtrl.current?.abort();
    trCtrl.current = null;
    stopTick();
    setTrState("idle");
    setTrMsg("");
    setTrWhole("");
    setSecs(0);
    setGot(0);
    setNote("");
    setShowTr(false);
    setTr(detail && detail.translation.length > 0 ? detail.translation : null);
  }, [detail, stopTick]);

  useEffect(() => () => {
    trCtrl.current?.abort();
    stopTick();
  }, [stopTick]);

  // 点开某篇时把目标词的释义从词库查回来
  useEffect(() => {
    if (!detail) {
      setWords([]);
      return;
    }
    let alive = true;
    void session.lookup(detail.words).then((ws) => {
      if (alive) setWords(ws);
    });
    return () => {
      alive = false;
    };
  }, [detail, session.lookup]);

  /**
   * 生成页写完点「打开这篇」：Shell 只递一个 id 过来，这边自己去库里取。
   * 不从 `hist.items` 里找——切过来时列表可能还没重读完（`active` 刚变 true），
   * 而那篇恰恰是最新的一条，找不到会变成「点了没反应」。
   */
  useEffect(() => {
    if (!active || !openId || !db) return;
    let alive = true;
    void getArticle(db, openId).then((a) => {
      if (!alive) return;
      if (a) setDetail(a);
      onOpened?.();
    });
    return () => {
      alive = false;
    };
  }, [active, openId, db, onOpened]);

  /**
   * 整篇一次翻。成功就落库——一次翻译是花了钱的，下次打开不该再翻一遍。
   *
   * 落库失败不吞：告诉用户「这篇还能看，下次开就没了」。静默失败最糟，
   * 用户会以为是翻译功能时好时坏。
   */
  const runTranslate = useCallback(async () => {
    const cur = detail;
    if (!cur) return;

    const paras = paragraphs(cur.body);
    if (paras.length === 0) {
      setTrState("fail");
      setTrMsg("这篇没有正文，翻不了");
      return;
    }

    trCtrl.current?.abort();
    const ctrl = new AbortController();
    trCtrl.current = ctrl;

    setTrState("running");
    setTrMsg("");
    setTrWhole("");
    setSecs(0);
    setGot(0);
    setNote("");
    const t0 = Date.now();
    stopTick();
    tick.current = setInterval(() => setSecs(Math.round((Date.now() - t0) / 1000)), 500);

    const r = await translateArticle(paras, {
      signal: ctrl.signal,
      onDelta: (d) => setGot((n) => n + d.length),
    });

    stopTick();
    if (trCtrl.current === ctrl) trCtrl.current = null;

    if (r.ok) {
      setTr(r.parts);
      setShowTr(true); // 刚点完就藏着，用户会以为没生效
      setTrState("idle");
      if (db) {
        try {
          await saveTranslation(db, cur.id, r.parts);
        } catch (e) {
          setNote(`译文没存进库：${String(e)}。这篇现在能看，下次打开要重翻。`);
        }
      }
      return;
    }

    // 主动取消不算失败：按钮已经回到「译成中文」，不弹红字
    if (r.text === "已取消") {
      setTrState("idle");
      return;
    }
    setTrState("fail");
    setTrMsg(r.text);
    setTrWhole(r.whole ?? "");
  }, [detail, db, stopTick]);

  const cancelTranslate = useCallback(() => {
    trCtrl.current?.abort();
  }, []);

  const doExport = useCallback(
    async (kind: ExportKind) => {
      const cur = detail;
      if (!cur) return;
      setExpOpen(false);
      setNote("");
      try {
        if (kind === "csv") {
          // words 可能还没查回来（点开就立刻导出）：这里补一次，宁可多查一遍也别导出空释义
          const rows = words.length === cur.words.length ? words : await session.lookup(cur.words);
          if (rows.length === 0) {
            setNote("词库里一条都没查到，先别导");
            return;
          }
          await shareText(`vocab-words-${fileStamp(cur.createdAt)}.csv`, wordsCsv(rows), "text/csv");
        } else {
          const zh = kind === "txtZh" && tr ? tr.join("\n\n") : "";
          const text = articleText({
            createdAt: cur.createdAt,
            genre: cur.genre,
            level: cur.level,
            wordCount: cur.wordCount,
            used: cur.used,
            words: cur.words,
            body: cur.body,
            translation: zh,
          });
          await shareText(`vocab-${fileStamp(cur.createdAt)}.txt`, text, "text/plain");
        }
        setNote("已交给系统分享面板");
      } catch (e) {
        setNote(`导出没成功：${String(e)}`);
      }
    },
    [detail, words, tr, session.lookup]
  );

  /** 按日期切段。列表已经是新→旧，顺着扫一遍就够，不用二次排序。 */
  const groups = useMemo(() => {
    const out: { label: string; items: Article[] }[] = [];
    for (const a of hist.items) {
      const label = dayLabel(a.createdAt);
      const last = out[out.length - 1];
      if (last && last.label === label) last.items.push(a);
      else out.push({ label, items: [a] });
    }
    return out;
  }, [hist.items]);

  if (!supported) {
    return (
      <View style={s.root}>
        <ScrollView contentContainerStyle={[s.scroll, { paddingTop: padTop }]}>
          <Text style={s.title}>历史</Text>
          <Text style={s.sub}>生成过的短文都存在手机里。</Text>
          <View style={s.empty}>
            <Text style={s.emptyText}>
              浏览器预览不读手机记录。想看历史，请在手机上打开这个 App。
            </Text>
          </View>
        </ScrollView>
      </View>
    );
  }

  if (detail) {
    const hasZh = !!tr;
    return (
      <View style={s.root}>
        <View style={[s.detailBar, { paddingTop: 12 }]}>
          <Pressable
            onPress={() => setDetail(null)}
            style={s.back}
            hitSlop={12}
            accessibilityRole="button"
            accessibilityLabel="返回历史列表"
          >
            <Text style={s.backText}>‹ 历史</Text>
          </Pressable>
          <Text style={s.detailWhen}>
            {dayLabel(detail.createdAt)} {clockLabel(detail.createdAt)}
          </Text>
          <Pressable
            onPress={() => setExpOpen(true)}
            style={s.expBtn}
            hitSlop={10}
            accessibilityRole="button"
            accessibilityLabel="导出这篇"
          >
            <Text style={s.expBtnText}>导出</Text>
          </Pressable>
        </View>

        <ScrollView contentContainerStyle={[s.scroll, { paddingTop: 16 }]}>
          <ArticleView
            meta={`${detail.wordCount} 词 · 用上 ${detail.used}/${detail.words.length} 个目标词 · ${detail.genre}·${
              LEVEL_SHORT[detail.level] ?? detail.level
            } · 点带底色的词看释义`}
            body={detail.body}
            words={words}
            translation={tr ?? undefined}
            showTranslation={showTr}
            footer={[
              detail.partial ? "这篇写到一半就断了" : "",
              detail.missed.length > 0
                ? `有 ${detail.missed.length} 个词没写进去：${detail.missed.join("、")}`
                : "",
              `选词来源：${SOURCE_SHORT[detail.source] ?? detail.source}`,
            ]
              .filter(Boolean)
              .join("；")}
          />

          {/* 翻译这一块只在需要时出现：翻过的老文章默认回到「已有译文，没显示」，
              想看中文点一下——默认只看英文是 owner 定的口径。 */}
          <View style={s.trCard}>
            {trState === "running" ? (
              <View style={s.trRow}>
                <ActivityIndicator size="small" color={C.primary} />
                <Text style={s.trHint}>
                  正在翻译…{secs} 秒{got > 0 ? ` · 已收 ${got} 字` : ""}
                </Text>
                <Pressable onPress={cancelTranslate} hitSlop={10} accessibilityRole="button">
                  <Text style={s.trAction}>取消</Text>
                </Pressable>
              </View>
            ) : hasZh ? (
              <View style={s.trRow}>
                <Text style={s.trHint}>
                  {showTr ? `${tr?.length ?? 0} 段中文，逐段对照` : "已有译文，现在只看英文"}
                </Text>
                <Pressable
                  onPress={() => setShowTr((v) => !v)}
                  hitSlop={10}
                  accessibilityRole="button"
                >
                  <Text style={s.trAction}>{showTr ? "只看英文" : "中文对照"}</Text>
                </Pressable>
                <Pressable onPress={runTranslate} hitSlop={10} accessibilityRole="button">
                  <Text style={s.trAction}>重译</Text>
                </Pressable>
              </View>
            ) : (
              <View style={s.trRow}>
                <Text style={s.trFlex}>整篇一次翻，一段英文一段中文。约 10–30 秒。</Text>
                <Pressable
                  onPress={runTranslate}
                  style={s.trBtn}
                  accessibilityRole="button"
                  accessibilityLabel="译成中文"
                >
                  <Text style={s.trBtnText}>译成中文</Text>
                </Pressable>
              </View>
            )}

            {trState === "fail" ? (
              <>
                <Text style={s.trErr}>{trMsg}</Text>
                <Pressable
                  onPress={runTranslate}
                  hitSlop={8}
                  accessibilityRole="button"
                  style={s.trRetry}
                >
                  <Text style={s.trAction}>再试一次</Text>
                </Pressable>
              </>
            ) : null}
          </View>

          {/* 模型没按段返回时，整块放出来——绝不硬塞进某一段 */}
          {trWhole ? (
            <View style={s.wholeCard}>
              <Text style={s.wholeHead}>整篇译文（这次没按段返回）</Text>
              <Text style={s.zhText}>{trWhole}</Text>
            </View>
          ) : null}

          {note ? <Text style={s.note}>{note}</Text> : null}
        </ScrollView>

        <Modal
          visible={expOpen}
          transparent
          animationType="fade"
          onRequestClose={() => setExpOpen(false)}
        >
          <Pressable style={s.backdrop} onPress={() => setExpOpen(false)} accessibilityRole="button">
            <Pressable
              style={[s.sheet, { paddingBottom: 18 + insets.bottom }]}
              onPress={() => {}}
            >
              <Text style={s.sheetTitle}>导出这篇</Text>
              <Text style={s.sheetSub}>
                选好之后会弹系统分享面板，可以直接发给微信、存到网盘、或用 WPS 打开。
              </Text>

              <Pressable
                style={({ pressed }) => [s.expRow, pressed && s.expRowPressed]}
                onPress={() => void doExport("txt")}
                accessibilityRole="button"
              >
                <Text style={s.expName}>短文（纯文本 .txt）</Text>
                <Text style={s.expDesc}>正文 + 一行来源说明，手机上任何地方都能打开</Text>
              </Pressable>

              <Pressable
                style={({ pressed }) => [
                  s.expRow,
                  pressed && s.expRowPressed,
                  !hasZh && s.expRowOff,
                ]}
                onPress={() => void doExport("txtZh")}
                disabled={!hasZh}
                accessibilityRole="button"
              >
                <Text style={[s.expName, !hasZh && s.expMuted]}>短文 + 中文译文（.txt）</Text>
                <Text style={s.expDesc}>
                  {hasZh ? "正文在前，译文在后，中间空四行" : "还没翻译过——先点一次「译成中文」"}
                </Text>
              </Pressable>

              <Pressable
                style={({ pressed }) => [s.expRow, pressed && s.expRowPressed]}
                onPress={() => void doExport("csv")}
                accessibilityRole="button"
              >
                <Text style={s.expName}>目标词表（.csv）</Text>
                <Text style={s.expDesc}>单词 / 音标 / 词性 / 释义，四列，WPS、Excel 都能开</Text>
              </Pressable>

              <Pressable
                style={s.expCancel}
                onPress={() => setExpOpen(false)}
                accessibilityRole="button"
              >
                <Text style={s.expCancelText}>不导了</Text>
              </Pressable>
            </Pressable>
          </Pressable>
        </Modal>
      </View>
    );
  }

  return (
    <View style={s.root}>
      <ScrollView
        contentContainerStyle={[s.scroll, { paddingTop: padTop }]}
        keyboardShouldPersistTaps="handled"
      >
        <Text style={s.title}>历史</Text>
        <Text style={s.sub}>
          {hist.items.length > 0 ? `共 ${hist.items.length} 篇 · 新→旧` : "生成过的短文都存在手机里"}
        </Text>

        <TextInput
          style={s.input}
          value={hist.query}
          onChangeText={hist.setQuery}
          placeholder="搜一个词，找回写过它的那篇"
          placeholderTextColor={C.muted}
          autoCapitalize="none"
          autoCorrect={false}
        />

        {hist.loading ? (
          <View style={s.center}>
            <ActivityIndicator color={C.primary} />
          </View>
        ) : hist.error ? (
          <View style={s.empty}>
            <Text style={s.emptyText}>读不出来：{hist.error}</Text>
          </View>
        ) : hist.items.length === 0 ? (
          <View style={s.empty}>
            <Text style={s.emptyText}>
              {hist.query.trim()
                ? `没有写过「${hist.query.trim()}」这个词`
                : "还没有写过短文。去「生成」页点一次「写一篇」，它就会出现在这里。"}
            </Text>
          </View>
        ) : (
          groups.map((g) => (
            <View key={g.label} style={s.group}>
              <Text style={s.groupHead}>{g.label}</Text>
              {g.items.map((a) => (
                <Pressable
                  key={a.id}
                  style={({ pressed }) => [s.item, pressed && s.itemPressed]}
                  onPress={() => setDetail(a)}
                  accessibilityRole="button"
                >
                  <View style={s.itemTop}>
                    <Text style={s.itemWhen}>{clockLabel(a.createdAt)}</Text>
                    <Text style={s.itemMeta}>
                      {a.wordCount} 词 · 用上 {a.used}/{a.words.length} · {a.genre}·
                      {LEVEL_SHORT[a.level] ?? a.level}
                    </Text>
                    {a.partial ? <Text style={s.badge}>未写完</Text> : null}
                    {a.translation.length > 0 ? <Text style={s.badgeZh}>有译文</Text> : null}
                  </View>
                  <Text style={s.itemText} numberOfLines={2}>
                    {excerpt(a.body)}
                  </Text>
                </Pressable>
              ))}
            </View>
          ))
        )}
      </ScrollView>
    </View>
  );
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: C.bg },
  scroll: { padding: 16, paddingBottom: 32 },

  title: { fontSize: 22, fontWeight: "700", color: C.ink },
  sub: { fontSize: 12, color: C.muted, marginTop: 4, marginBottom: 14 },

  input: {
    marginBottom: 14,
    borderWidth: 1,
    borderColor: C.line,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
    color: C.ink,
    backgroundColor: C.card,
  },

  center: { paddingVertical: 32, alignItems: "center" },

  empty: {
    marginTop: 8,
    backgroundColor: C.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: C.line,
    padding: 16,
  },
  emptyText: { fontSize: 13, lineHeight: 20, color: C.muted },

  group: { marginTop: 6 },
  groupHead: {
    fontSize: 12,
    fontWeight: "700",
    color: C.muted,
    marginTop: 12,
    marginBottom: 8,
  },
  item: {
    backgroundColor: C.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: C.line,
    padding: 12,
    marginBottom: 8,
  },
  itemPressed: { opacity: 0.7 },
  itemTop: { flexDirection: "row", alignItems: "center", gap: 8, flexWrap: "wrap" },
  itemWhen: { fontSize: 13, fontWeight: "700", color: C.ink },
  itemMeta: { fontSize: 11, color: C.muted },
  badge: {
    fontSize: 10,
    color: "#B3261E",
    backgroundColor: "#FFF1F1",
    borderRadius: 8,
    paddingHorizontal: 6,
    paddingVertical: 2,
    overflow: "hidden",
  },
  badgeZh: {
    fontSize: 10,
    color: "#1F6FCC",
    backgroundColor: "#EDF5FF",
    borderRadius: 8,
    paddingHorizontal: 6,
    paddingVertical: 2,
    overflow: "hidden",
  },
  itemText: { marginTop: 6, fontSize: 13, lineHeight: 20, color: C.muted },

  detailBar: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: C.line,
    backgroundColor: C.card,
  },
  back: { paddingVertical: 2, paddingRight: 12 },
  backText: { fontSize: 15, color: C.primary, fontWeight: "600" },
  detailWhen: { fontSize: 12, color: C.muted, flex: 1, textAlign: "center" },
  expBtn: { paddingVertical: 2, paddingLeft: 12 },
  expBtnText: { fontSize: 15, color: C.primary, fontWeight: "600" },

  trCard: {
    marginTop: 10,
    backgroundColor: C.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: C.line,
    paddingHorizontal: 12,
    paddingVertical: 10,
  },
  trRow: { flexDirection: "row", alignItems: "center", gap: 10, flexWrap: "wrap" },
  trHint: { fontSize: 12, color: C.muted, flexShrink: 1 },
  trFlex: { fontSize: 12, color: C.muted, flex: 1, lineHeight: 18 },
  trAction: { fontSize: 13, color: C.primary, fontWeight: "600" },
  trBtn: {
    backgroundColor: C.primary,
    borderRadius: 9,
    paddingHorizontal: 14,
    paddingVertical: 8,
  },
  trBtnText: { fontSize: 13, color: "#FFFFFF", fontWeight: "700" },
  trErr: { marginTop: 8, fontSize: 12, lineHeight: 18, color: "#B3261E" },
  trRetry: { marginTop: 6, alignSelf: "flex-start" },

  wholeCard: {
    marginTop: 10,
    backgroundColor: C.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: C.line,
    padding: 14,
  },
  wholeHead: { fontSize: 12, fontWeight: "700", color: C.muted, marginBottom: 8 },
  zhText: { fontSize: 15, lineHeight: 25, color: "#4A5568" },

  note: { marginTop: 10, fontSize: 11, lineHeight: 17, color: C.muted },

  backdrop: {
    flex: 1,
    backgroundColor: "rgba(20,22,30,0.12)",
    justifyContent: "flex-end",
  },
  sheet: {
    backgroundColor: C.card,
    borderTopLeftRadius: 16,
    borderTopRightRadius: 16,
    paddingHorizontal: 18,
    paddingTop: 16,
    maxHeight: "70%",
    borderTopWidth: 1,
    borderColor: C.line,
  },
  sheetTitle: { fontSize: 17, fontWeight: "700", color: C.ink },
  sheetSub: { marginTop: 6, marginBottom: 14, fontSize: 12, lineHeight: 18, color: C.muted },
  expRow: {
    borderWidth: 1,
    borderColor: C.line,
    borderRadius: 11,
    paddingHorizontal: 12,
    paddingVertical: 12,
    marginBottom: 10,
  },
  expRowPressed: { backgroundColor: "#F2F4F7" },
  expRowOff: { backgroundColor: "#FAFAFB" },
  expName: { fontSize: 14, fontWeight: "600", color: C.ink },
  expMuted: { color: C.muted },
  expDesc: { marginTop: 4, fontSize: 11, lineHeight: 16, color: C.muted },
  expCancel: { paddingVertical: 12, alignItems: "center" },
  expCancelText: { fontSize: 14, color: C.muted },
});
