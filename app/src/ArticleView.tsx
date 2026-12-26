/**
 * 一篇短文的正文本体：元信息行 + 目标词高亮 + 点词底部浮层。
 *
 * 生成页和历史详情页共用这一个组件。之所以要抽出来：同一个效果写两遍必然分叉，
 * 分叉之后就是「历史里点词不弹释义」这类只在某一页出现的 bug，而它只会在真机上被发现。
 *
 * 浮层用 `Modal` 而不是在组件内写 absolute：
 * 这个组件会被塞进 ScrollView 里，absolute 的定位基准会变成滚动内容，
 * 浮层既盖不满屏、还会跟着列表滚走。`Modal` 独立成一层，天然全屏，也顺手接管了安卓返回键。
 */
import { useMemo, useState } from "react";
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { segment, type Piece } from "./highlight";
import { C } from "./theme";
import type { Word } from "./types";

export default function ArticleView({
  body,
  pieces,
  words,
  meta,
  footer,
}: {
  /** 正文纯文本。没传 `pieces` 时按它现算（历史页从库里读出来只有文本）。 */
  body: string;
  /** 已经算好的分段。生成页手里有，传进来省一次重算。 */
  pieces?: Piece[];
  /** 目标词（带释义），用来把高亮词映射回释义。 */
  words: Word[];
  /** 顶部一行小字：词数、用上几个、文体水平。 */
  meta?: string;
  /** 底部一行小字：缺失词、半截提示。 */
  footer?: string;
}) {
  const insets = useSafeAreaInsets();
  const [sel, setSel] = useState<Word | null>(null);

  const parts = useMemo(
    () => pieces ?? segment(body, words.map((w) => w.word)),
    [pieces, body, words]
  );

  /** 释义按原词索引：正文里命中的是目标词本身，不是那个变形。 */
  const defs = useMemo(() => {
    const m = new Map<string, Word>();
    for (const w of words) m.set(w.word, w);
    return m;
  }, [words]);

  return (
    <>
      <View style={s.card}>
        {meta ? <Text style={s.meta}>{meta}</Text> : null}
        <Text style={s.article}>
          {parts.map((p, i) =>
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
  article: { fontSize: 16, lineHeight: 27, color: C.ink },
  hit: { color: "#1F6FCC", backgroundColor: "#EDF5FF", fontWeight: "600" },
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
