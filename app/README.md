# vocab-reader App（Android / React Native + Expo）

网页版是 `app.py` 那套 Streamlit；这里是**手机上的原生壳**——目标不是「手机能打开网页」，
而是装成一个 App：没有地址栏，断网也能背（词库在本地），杀掉进程重开还接着上一张卡。

> 现状：**App-M1 完成**（2026-12-24）。能背单词、会按 FSRS 排复习、进度存在手机本地。
> 生成短文（M2）、设置与 key（M3）还没做，底部「生成」「我的」两页是写清计划的占位页。
> 只做 Android，iOS 与 EAS 云构建都没开始。

---

## 三条入口

### 1. 浏览器里看布局（最快，30 秒）

```bash
cd app
npm install          # 第一次要装 expo 那一套，见下面「装不上怎么办」
npx expo start --web
```

浏览器打开的是同一套界面组件，但**没有 SQLite**：词来自 `assets/lexicon-preview.json`
（400 词样本），作答只留在内存，刷新就从头开始。它的用途只有一个——在电脑上改样式，
不用每次掏手机。逻辑分支在 `src/session.web.ts`，接口与 `src/session.native.ts` 完全一致。

### 2. Expo Go（真机，M1 验收走的就是这条）

手机上装 **Expo Go**（应用商店搜，版本必须与项目的 SDK 匹配——当前 SDK **59**），
然后：

```bash
cd app
npx expo start --port 8081
```

在 Expo Go 里选 **Enter URL**，输入 `exp://<你电脑的局域网 IP>:8081`。

⚠️ **不要用 Expo Go 的 Scan QR**：安卓冷启动时它内嵌的 Barcode 模块常没加载完，
会报 `QR code scan failed: Waiting for the Barcode UI module to be d…`，和相机权限无关。

⚠️ **手机与电脑必须互相看得见**：校园网 / 公司网 / 部分路由器开了「设备隔离」时，
手机能上网但 ping 不到电脑，表现是 `Failed to download remote update`。最省事的绕过是
**手机开热点、电脑连热点**，然后把手机上看不到的 IP 换成电脑连热点后拿到的那个。

### 3. EAS / 装成独立 APK（还没做）

M3 之后的事。要脱离 Expo Go 得走 EAS Build（云）或本地 `gradlew`（要 JDK + Android SDK），
两条都还没试过，别按老教程操作。

---

## 装不上怎么办（npm 镜像）

`npm install` 在这台机器上踩过三种不同的失败，症状都像「网络抖动」，原因完全不同：

| 症状 | 真原因 | 处理 |
|---|---|---|
| `ETARGET: No matching version found for expo-modules-macros@0.50.0` | 淘宝镜像（npmmirror）没同步这个包 | 换镜像 |
| `ECONNRESET`，装到一半断 | 官方 registry 在国内不稳 | 换镜像 |
| 报 JSON 解析错、`Unexpected end of JSON` | 腾讯云镜像返回被截断的 metadata | 换镜像 |

能装完的那一个是**华为云**：

```bash
npm install --registry=https://mirrors.huaweicloud.com/repository/npm/
```

expo 本体约 9 分钟，装完再 `npx expo install --fix` 对齐其余包（约 3 分钟）。
**别在同一个源上反复重试**——三种失败都不是重试能解决的。

---

## 结构

```
App.tsx              浏览器入口：直接渲染 Shell
App.native.tsx       真机入口：两个 SQLiteProvider（记录库在外、词库在内）
index.ts             Metro 入口
src/Shell.tsx        底部三个 tab；不引导航库，一个 useState
src/StudyScreen.tsx  背单词屏：卡片、四个档位、进度、结束页
src/GenerateScreen.tsx  M2 占位
src/MeScreen.tsx        M3 占位
src/Placeholder.tsx     上面两页共用的占位版式
src/session.native.ts   真机：到期优先取词、批次续传、落 study.db
src/session.web.ts      浏览器：内存版，接口一致
src/fsrs.ts             FSRS（照 py-fsrs 逐行移植，见下）
src/studyDb.ts          study.db 建表与 context
src/types.ts            Word / RESULTS / RESULT_LABELS
src/theme.ts            颜色（主色与网页版 #FF4B4B 一致）
assets/lexicon.db       词库（gitignored，由脚本生成）
assets/lexicon-preview.json  400 词样本（进版本库，给 web 用）
scripts/                对账工具与 fixture
```

### 两个数据库，一读一写

- `lexicon.db`：**只读**，随包发布，58,185 词。换词库 / 重新生成时整份替换，
  所以它绝不能放用户记录。生成方式（在仓库根）：

  ```bash
  .venv\Scripts\python.exe tools\build_lexicon_sqlite.py
  ```

- `study.db`：**可写**，只在这台手机上。三张表：`batch`（`done = 0` 表示没背完）、
  `batch_word`（每词 + 抽词时的释义快照 + 作答）、`event`（每次作答一条，**唯一真相**）。
  FSRS 的卡片状态不存，每次启动从 `event` 重放——和网页版 `schedule.py` 的存储边界一致。

---

## FSRS：为什么不用现成的 `ts-fsrs`

试过 `ts-fsrs 6.0.1`，4 词 fixture 对账**只对上 1 个**，两个根因：

1. `enable_short_term: false` 会连**重学步**一起关掉，而 py-fsrs 只关 `learning_steps`，
   `relearning_steps` 仍是 10 分钟——这直接决定「答了忘了的词，是 10 分钟后再见还是几天后再见」。
2. 算「经过几天」的取整不同：py 用整数天，ts-fsrs 按毫秒折算，跨天边界会差一天。

所以 `src/fsrs.ts` 是 py-fsrs 的**逐行移植**（FSRS-6、21 个默认权重、不训练），
`ts-fsrs` 已从依赖里移除。还有一个容易漏的点：Python 的 `round()` 是四舍六入五成双，
JS 里自己实现了 `pyRound`。

**对账（改了 `fsrs.ts` 就必须重跑）**：

```bash
# 1) Python 侧导出到期日
.venv\Scripts\python.exe app\scripts\check_fsrs.py events_big.json

# 2) TS 侧比对（必须在 app 目录下跑，脚本用相对 cwd 的 scripts/fixtures）
cd app
npx --yes esbuild scripts/check_fsrs.ts --bundle --platform=node --format=cjs --outfile=D:\Temp\check_fsrs.cjs
node D:\Temp\check_fsrs.cjs events_big.json
```

判据：到期时刻差 `Δms = 0`，稳定性与难度差 `0.00000`。当前两份 fixture
（4 词 11 事件 / 12 词 87 事件）都是全绿。

---

## 现在能做什么、还不能做什么

**能**：断网背四级词、四个档位自评、杀掉进程重开接着背、先背今天到期的词（欠得最久的在前）、
在三个 tab 之间切换而不丢当前进度。

**还不能**：生成短文（M2）、填服务商 key / 看历史 / 翻译（M3）、iOS、装成独立 APK。

---

## 已知坑（都在 `docs/06` §2.79–§2.81 里有完整记录）

- Expo Go 的 **Scan QR 有 bug** → 用 Enter URL。
- **校园网设备隔离** → 手机开热点、电脑连热点。
- **Expo Go 版本必须等于项目 SDK**（当前 59）；不匹配时升级项目，不要降级手机 App。
- **底部固定栏不要写死内边距**：安卓三键导航 ≈ 48dp、手势导航 ≈ 24dp、隐藏 = 0，
  一律读 `useSafeAreaInsets().bottom`。
- `tsc` 只检查 App 代码，`scripts/` 已从 `tsconfig` 排除（那边的 node 类型靠 esbuild，不进类型检查）。
