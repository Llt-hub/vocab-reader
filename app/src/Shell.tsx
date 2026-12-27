/**
 * App 的壳：底部四个 tab（背单词 / 生成 / 历史 / 我的）。
 *
 * 为什么不用 expo-router 或 react-navigation：
 * - 只有三页、没有页面栈、没有返回手势，导航能力全用不上；
 * - 这两个库都要求把路由目录结构摆成它们的样子（本项目根目录已经叫 `app/`，
 *   再套一层 `app/app/` 很别扭），换来的是 6 MB 左右的依赖和一次升级风险；
 * - 一个 `useState` 就够，0 新依赖。
 *
 * 三个页面**同时挂载**，只切 `display`：切回「背单词」时 `useSession` 不会重新读库，
 * 卡片和进度原样还在。等以后某一页真需要"每次进来都刷新"，再单独加。
 * （「历史」页靠 `active` 这个 prop 在切进来时重读——它必须刷新，否则刚写完的那篇看不见。）
 *
 * 上下两条边都不写死：Android 上有三键导航、手势导航、刘海/挖孔/灵动岛，
 * 被遮住多少只有系统知道。所以顶部取 `insets.top`、底部取 `insets.bottom`，
 * 都在这一层补——各页只管自己的内容留白，不再各自猜一个 64。
 *
 * 为什么顶部补在 body 而不是各页：Android 15 起强制 edge-to-edge，内容默认画到
 * 状态栏底下。补一次比让四页各补一次更不容易漏（此前「生成」页标题就被状态栏切了）。
 */
import { useCallback, useState } from "react";
import type { ReactNode } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { SafeAreaProvider, useSafeAreaInsets } from "react-native-safe-area-context";

import { C } from "./theme";
import GenerateScreen from "./GenerateScreen";
import HistoryScreen from "./HistoryScreen";
import MeScreen from "./MeScreen";
import StudyScreen from "./StudyScreen";
import { useSession } from "./session";

/** 一批多少词。会话提到这一层，因为「生成」页也要用同一批词。 */
const BATCH = 12;

const TABS = [
  { key: "study", label: "背单词", icon: "📖" },
  { key: "generate", label: "生成", icon: "✍️" },
  { key: "history", label: "历史", icon: "🗂️" },
  { key: "me", label: "我的", icon: "👤" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

/** tab 条本身的高度，不含系统安全区。 */
const BAR_H = 56;

export default function Shell() {
  return (
    <SafeAreaProvider>
      <ShellBody />
    </SafeAreaProvider>
  );
}

function ShellBody() {
  const [tab, setTab] = useState<TabKey>("study");
  /**
   * 生成页写完一篇后，「打开这篇」要跳到历史详情。
   * 这里只放一个 id：传 0 表示没有待打开的篇目，历史页打开后回调清掉，
   * 免得下次切到历史又自己弹出来。
   */
  const [openId, setOpenId] = useState(0);
  // 传成内联箭头函数会让历史页那个 effect 每渲染一次都重跑，这里钉死一个
  const closeOpened = useCallback(() => setOpenId(0), []);
  const insets = useSafeAreaInsets();
  // 浏览器里 insets 全是 0，兜一个 8 免得贴边
  const padBottom = Math.max(insets.bottom, 8);
  // 会话提到这里：背单词页和生成页必须看同一批词，否则「用这批词写」是假的。
  // 四页同时挂载、只切 display，所以提到这一层不会导致重复建批。
  const session = useSession(BATCH);

  return (
    <View style={s.root}>
      <View style={[s.body, { paddingTop: insets.top }]}>
        <Page on={tab === "study"}>
          <StudyScreen session={session} />
        </Page>
        <Page on={tab === "generate"}>
          <GenerateScreen
            session={session}
            onOpenSaved={(id) => {
              setOpenId(id);
              setTab("history");
            }}
          />
        </Page>
        <Page on={tab === "history"}>
          <HistoryScreen
            session={session}
            active={tab === "history"}
            openId={openId}
            onOpened={closeOpened}
          />
        </Page>
        <Page on={tab === "me"}>
          <MeScreen />
        </Page>
      </View>

      <View style={[s.bar, { height: BAR_H + padBottom, paddingBottom: padBottom }]}>
        {TABS.map((t) => {
          const on = tab === t.key;
          return (
            <Pressable
              key={t.key}
              style={({ pressed }) => [s.item, pressed && s.itemPressed]}
              onPress={() => setTab(t.key)}
              accessibilityRole="tab"
              accessibilityState={{ selected: on }}
              accessibilityLabel={t.label}
            >
              <Text style={[s.icon, !on && s.iconOff]}>{t.icon}</Text>
              <Text style={[s.label, on && s.labelOn]}>{t.label}</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

function Page({ on, children }: { on: boolean; children: ReactNode }) {
  return <View style={[s.page, !on && s.hidden]}>{children}</View>;
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: C.bg },
  body: { flex: 1 },
  page: { flex: 1 },
  hidden: { display: "none" },

  bar: {
    flexDirection: "row",
    backgroundColor: C.card,
    borderTopWidth: 1,
    borderTopColor: C.line,
  },
  item: { flex: 1, alignItems: "center", justifyContent: "center", paddingTop: 8 },
  itemPressed: { opacity: 0.65 },
  icon: { fontSize: 19, lineHeight: 24 },
  iconOff: { opacity: 0.4 },
  // 字重常驻 600，选中只换颜色：不然加粗会让文字宽度变一下，点起来看着抖
  label: { fontSize: 11, fontWeight: "600", marginTop: 2, color: C.muted },
  labelOn: { color: C.primary },
});
