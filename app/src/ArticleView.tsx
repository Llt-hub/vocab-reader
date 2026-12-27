/**
 * 一篇短文的正文本体：元信息行 + 逐段渲染（目标词高亮）+ 点词底部浮层。
 * 可选地逐段挂中文译文（英文一段、中文一段），生成页和历史详情页共用。
 *
 * 为什么要抽出来：同一个效果写两遍必然分叉，分叉之后就是「历史里点词不弹释义」
 * 或「历史里的中文和正文段落对不上」这类只在真机上才被发现的 bug。
 *
 * 为什么按段渲染而不是整篇一个 `Text`：译文要挂在段上（逐段对照），
 * 整篇一个 Text 就没法在段与段之间插中文。段落切分用 `translate.paragraphs()`，
 * 与译文那边同一条正则——切法一变，中文就会挂到隔壁段落下面。
 *
 * 浮层用 `Modal` 而不是组件内 absolute：这个组件会被塞进 `ScrollView`，
 * absolute 的定位基准会变成滚动内容，浮层既盖不满屏、还会跟着列表滚走。
 */
import { useMemo, useState } from "react";
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { segment } from "./highlight";
import { C } from "./theme";
import { paragraphs } from "./translate";
import type { Word } from "./types";

export default function ArticleView({
  body,
  words,
  meta,
  footer,
  translation,
  showTranslation = false,
  live,
}: {
  /** 正文纯文本。 */
  body: string;
  /** 目标词（带释义），用来高亮并把命中的词映射回释义。 */
  words: Word[];
  /** 顶部一行小字：词数、用上几个、文体水平。 */
  meta?: string;
  /** 底部一行小字：缺失词、半截提示。 */
  footer?: string;
  /** 中文译文，与正文段落按下标一一对应。段数对不上就整块不显示，绝不猜。 */
  translation?: string[];
  /** 是不是切成「英文一段 + 中文一段」。 */
  showTranslation?: boolean;
  /** 翻译进行中已经收到的原文（未成段），显示在正文下面。 */
  live?: string;
}) {
  const insets = useSafeAreaInsets();
  const [sel, setSel] = useState<Word | null>(null);

  const names = useMemo(() => words.map((w) => w.word), [words]);

  const blocks = useMemo(
    () =>
      paragraphs(body).map((text) => ({
        text,
        pieces: segment(text, names),
      })),
    [body, names]
  );

  /**
   * 段数必须与正文一致才挂译文。
   * 不一致说明模型漏译/并段了，那时候按下标强挂会出现「第三段的中文跑到第二段下面」，
   * 比不显示更糟。
   */
  const zh = useMemo(
    () => (translation && translation.length === blocks.length ? translation : null),
    [translation, blocks.length]
  );

  /** 释义按原词索引：正文里命中的是目标词本身（segment 已映射回原词），不是那个变形。 */
  const defs = useMemo(() => {
    const m = new Map<string, Word>();
    for (const w of words) m.set(w.word, w);
    return m;
  }, [words]);

  return (
    <>
      <View style={s.card}>
        {meta ? <Text style={s.meta}>{meta}</Text> : null}

        {blocks.map((b, i) => (
          <View key={i} style={i > 0 ? s.gap : undefined}>
            <Text style={s.article}>
              {b.pieces.map((p, j) =>
                p.word ? (
                  <Text
                    key={j}
                    style={s.hit}
                    onPress={() => setSel(defs.get(p.word as string) ?? null)}
                    suppressHighlighting
                  >
                    {p.text}
                  </Text>
                ) : (
                  <Text key={j}>{p.text}</Text>
                )
              )}
            </Text>
            {showTranslation && zh ? <Text style={s.zh}>{zh[i]}</Text> : null}
          </View>
        ))}

        {live ? <Text style={s.live}>{live}</Text> : null}
        {footer ? <Text style={s.footer}>{footer}</Text> : null}
      </View>

      {/* 浮层：点别处收起，自己不消失（释义通常两行以上，2 秒读不完） */}
      <Modal
        visible={sel !== null}
        transparent
        animationType="fade"
        onRequestClose={() => setSel(null)}
      >
        <Pressable style={s.backdrop} onPress={() => setSel(null)} accessibilityRole="button">
          <Pressable
            style={[s.sheet, { paddingBottom: 18 + insets.bottom }]}
            onPress={() => {}}
          >
            {sel ? (
              <>
                <View style={s.sheetHead}>
                  <Text style={s.sheetWord}>{sel.word}</Text>
                  {sel.pos ? <Text style={s.sheetPos}>{sel.pos}</Text> : null}
                </View>
                {sel.phonetic ? <Text style={s.sheetPhon}>{sel.phonetic}</Text> : null}
                <ScrollView style={s.sheetBody}>
                  <Text style={s.sheetDef}>{sel.definition || "词库里没有这条释义"}</Text>
                </ScrollView>
                <Text style={s.sheetFoot}>点空白处收起</Text>
              </>
            ) : null}
          </Pressable>
        </Pressable>
      </Modal>
    </>
  );
}

const s = StyleSheet.create({
  card: {
    backgroundColor: C.card,
    borderRadius: 14,
    padding: 16,
    borderWidth: 1,
    borderColor: C.line,
  },
  meta: { fontSize: 11, color: C.muted, marginBottom: 10 },
  gap: { marginTop: 14 },
  article: { fontSize: 16, lineHeight: 27, color: C.ink },
  hit: { color: "#1F6FCC", backgroundColor: "#EDF5FF", fontWeight: "600" },
  /** 译文用稍小一号、浅一档的颜色：让眼睛能一眼分清哪是原文哪是中文。 */
  zh: {
    marginTop: 6,
    fontSize: 15,
    lineHeight: 25,
    color: "#4A5568",
    paddingLeft: 10,
    borderLeftWidth: 2,
    borderLeftColor: "#E6E8EC",
  },
  live: { marginTop: 12, fontSize: 14, lineHeight: 22, color: C.muted },
  footer: { marginTop: 10, fontSize: 11, color: C.muted },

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
    paddingTop: 14,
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
