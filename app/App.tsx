/**
 * 浏览器里的入口（`npx expo start --web` 时走这里）。
 *
 * 真机入口是 `App.native.tsx` —— Metro 会按平台挑文件。两者差别只有一层：
 * 真机套了两个 `SQLiteProvider`（可写的记录库 + 只读的词库），浏览器里读的是
 * 打包好的 400 词样本、作答只留在内存（见 `src/session.web.ts`）。
 */
import StudyScreen from "./src/StudyScreen";

export default function App() {
  return <StudyScreen />;
}
