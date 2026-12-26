/**
 * 「历史」页：生成过的短文，按日期分组、可凭一个词找回、点开能读。
 *
 * 与「生成」页共用 `ArticleView`——正文高亮和点词浮层只有一份实现，
 * 否则「历史里点词不弹释义」这种 bug 只会在真机上被发现。
 *
 * 释义不随文章一起存：库里只有词名，点开某篇时用 `session.lookup()` 现查词库。
 * 这样词库换了释义，历史阅读跟着更新；article 表也不会因为存重复释义而膨胀。
 */
import { useEffect, useMemo, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import ArticleView from "./ArticleView";
import { supported, useArticles, type Article } from "./articles";
import type { Session } from "./session";
import { C } from "./theme";
import type { Word } from "./types";

const SOURCE_LABEL: Record<string, string> = {
  batch: "这一批",
  due: "今天到期",
  wrong: "背错的",
  pick: "自己挑",
};

const LEVEL_LABEL: Record<string, string> = {
  AUTO: "不设水平",
  CET4: "四级",
  CET6: "六级",
};

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function dayKey(d: Date): string {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

/** 今天 / 昨天 / 2026-12-24 —— 只有最近两天用相对说法，再早就写日期。 */
function dayLabel(d: Date): string {
  const now = new Date();
  if (dayKey(d) === dayKey(now)) return "今天";
  const y = new Date(now);
  y.setDate(now.getDate() - 1);
  if (dayKey(d) === dayKey(y)) return "昨天";
  return dayKey(d);
}

function clock(d: Date): string {
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function excerpt(body: string, max = 80): string {
  const one = body.replace(/\s+/g, " ").trim();
  return one.length > max ? `${one.slice(0, max)}…` : one;
}

export default function HistoryScreen({
  session,
  active,
}: {
  session: Session;
  /** 当前是不是这个 tab（三页同时挂载，靠它触发重读）。 */
  active: boolean;
}) {
  const hist = useArticles(active);
  const insets = useSafeAreaInsets();
  const [detail, setDetail] = useState<Article | null>(null);
  const [words, setWords] = useState<Word[]>([]);

  /**
   * 顶部要避开状态栏。安卓 15 起强制 edge-to-edge，内容会画到状态栏下面；
   * 其它页面顶上是滚动内容、压住一点还能滚出来，而详情页这条 bar 是固定在最上面的，
   * 一旦被压住「‹ 历史」就点不到了（真机上就是这个问题）。
   */
  const padTop = 16 + insets.top;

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
    return (
      <View style={s.root}>
        <View style={[s.detailBar, { paddingTop: 12 + insets.top }]}>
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
            {dayLabel(detail.createdAt)} {clock(detail.createdAt)}
          </Text>
        </View>
        <ScrollView contentContainerStyle={[s.scroll, { paddingTop: 16 }]}>
          <ArticleView
            meta={`${detail.wordCount} 词 · 用上 ${detail.used}/${detail.words.length} 个目标词 · ${detail.genre}·${
              LEVEL_LABEL[detail.level] ?? detail.level
            } · 点带底色的词看释义`}
            body={detail.body}
            words={words}
            footer={[
              detail.partial ? "这篇写到一半就断了" : "",
              detail.missed.length > 0
                ? `有 ${detail.missed.length} 个词没写进去：${detail.missed.join("、")}`
                : "",
              `选词来源：${SOURCE_LABEL[detail.source] ?? detail.source}`,
            ]
              .filter(Boolean)
              .join("；")}
          />
        </ScrollView>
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
                    <Text style={s.itemWhen}>{clock(a.createdAt)}</Text>
                    <Text style={s.itemMeta}>
                      {a.wordCount} 词 · 用上 {a.used}/{a.words.length} · {a.genre}·
                      {LEVEL_LABEL[a.level] ?? a.level}
                    </Text>
                    {a.partial ? <Text style={s.badge}>未写完</Text> : null}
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
  detailWhen: { fontSize: 12, color: C.muted },
});
