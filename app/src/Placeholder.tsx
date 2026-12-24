/**
 * 「还没做」的页面长什么样。
 *
 * 占位的分寸：写清楚这一页将来干什么、下一步怎么做，但**不摆假按钮**——
 * 摆一个点了没反应的「生成」会让人以为功能坏了。所以只有标题、一句解释、
 * 三条计划，右上角挂个「未开始」。
 */
import { StyleSheet, Text, View } from "react-native";
import { StatusBar } from "expo-status-bar";

import { C } from "./theme";

type Props = {
  title: string;
  sub: string;
  items: string[];
};

export default function Placeholder({ title, sub, items }: Props) {
  return (
    <View style={s.page}>
      <StatusBar style="dark" />

      <View style={s.head}>
        <Text style={s.brand}>vocab-reader</Text>
        <View style={s.tag}>
          <Text style={s.tagText}>未开始</Text>
        </View>
      </View>

      <View style={s.center}>
        <Text style={s.title}>{title}</Text>
        <Text style={s.sub}>{sub}</Text>

        <View style={s.list}>
          {items.map((line) => (
            <Text key={line} style={s.item}>
              · {line}
            </Text>
          ))}
        </View>
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  page: {
    flex: 1,
    backgroundColor: C.bg,
    paddingTop: 64,
    paddingHorizontal: 24,
    paddingBottom: 28,
  },
  head: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  brand: { fontSize: 15, fontWeight: "600", color: C.muted, letterSpacing: 0.4 },
  tag: {
    backgroundColor: "#F1F2F4",
    borderRadius: 6,
    paddingHorizontal: 7,
    paddingVertical: 2,
  },
  tagText: { fontSize: 11, color: C.muted, fontWeight: "600" },

  center: { flex: 1, justifyContent: "center" },
  title: { fontSize: 26, fontWeight: "700", color: C.ink },
  sub: { fontSize: 15, lineHeight: 24, color: C.ink, marginTop: 12, maxWidth: 320 },
  list: { marginTop: 26, gap: 10 },
  item: { fontSize: 13, lineHeight: 21, color: C.muted, maxWidth: 320 },
});
