/** M3 的地盘：设置、key、历史。现在只是占位，先把入口和位置定下来。 */
import Placeholder from "./Placeholder";

export default function MeScreen() {
  return (
    <Placeholder
      title="我的"
      sub="这台手机上的记录都在这儿：背了多少、攒了多少词、一共有几条流水。"
      items={[
        "M3 计划：服务商 key（用 expo-secure-store 加密存本机，界面只露后四位）",
        "背词统计与连续天数",
        "导出记录、清空数据（清之前会二次确认）",
      ]}
    />
  );
}
