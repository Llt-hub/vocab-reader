/**
 * 真机入口（Android / iOS）：两个库，一读一写。
 *
 * - 外层 `study.db`：用户自己的背词记录，可写，由 `src/studyDb.ts` 建表。
 * - 内层 `lexicon.db`：随包发布的只读词库（5.3 MB、58,185 词），首次启动由
 *   `assetSource` 复制到 App 私有目录。
 *
 * 之所以分两层而不是塞进一个库：换词书、重新生成词库时整个 `lexicon.db` 会被
 * 替换掉，用户记录不能跟着一起没。
 *
 * 内外顺序也有讲究：`useSQLiteContext()` 只会拿到最靠近的那个（词库），所以
 * 外层 study.db 用 `StudyDbContext` 单独递给界面。
 */
import { SQLiteProvider, useSQLiteContext } from "expo-sqlite";

import StudyScreen from "./src/StudyScreen";
import { migrate, StudyDbContext } from "./src/studyDb";

function WithLexicon() {
  const studyDb = useSQLiteContext();

  return (
    <StudyDbContext.Provider value={studyDb}>
      <SQLiteProvider
        databaseName="lexicon.db"
        assetSource={{ assetId: require("./assets/lexicon.db") }}
      >
        <StudyScreen />
      </SQLiteProvider>
    </StudyDbContext.Provider>
  );
}

export default function App() {
  return (
    <SQLiteProvider databaseName="study.db" onInit={migrate}>
      <WithLexicon />
    </SQLiteProvider>
  );
}
