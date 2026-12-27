/**
 * 安卓/iOS 上把字符串变成"可以分享出去的文件"。
 *
 * 用 SDK 59 的新 API（`File` + `Paths`）：旧的 `writeAsStringAsync` / `cacheDirectory`
 * 在 59 里已经标了 deprecated 并注明 *will throw in runtime*，调用会直接崩。
 *
 * 写进 `Paths.cache` 而不是 `Paths.document`：导出的文件是一次性的，
 * 给系统分享面板用完后由系统清缓存即可，不必自己管回收。
 */
import * as Sharing from "expo-sharing";
import { File, Paths } from "expo-file-system";

export async function shareText(name: string, text: string, mimeType: string): Promise<void> {
  const file = new File(Paths.cache, name);
  // create 在"已存在同路径文件"时会抛错，除非显式 overwrite；同名导出第二次就靠这个。
  file.create({ overwrite: true });
  await file.write(text);

  if (!(await Sharing.isAvailableAsync())) {
    throw new Error("这台设备没有可用的分享面板");
  }
  await Sharing.shareAsync(file.uri, { mimeType, dialogTitle: name });
}
