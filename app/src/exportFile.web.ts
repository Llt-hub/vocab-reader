/**
 * 网页端：没有系统分享面板，直接触发一次下载。
 *
 * 只在 `npm run web` 里跑到，真机走 `exportFile.native.ts`。
 */
export async function shareText(name: string, text: string, mimeType: string): Promise<void> {
  const blob = new Blob([text], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.rel = "noopener";
  a.click();
  // 立刻 revoke 在部分浏览器里会把正在进行的下载掐掉，留一秒。
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
