# vocab-reader App（Android / React Native + Expo）

网页版是 `app.py` 那套 Streamlit；这里是**手机上的原生壳**——目标不是「手机能打开网页」，
而是装成一个 App：没有地址栏，断网也能背（词库在本地），杀掉进程重开还接着上一张卡。

> 现状：**App-M1 / M2 / M3 全部完成**（M1 2026-12-24、M2 2026-12-25、M3 2026-12-26，V0.8.9）；
> **App-M4 也完成了**（2026-12-27，V0.9.0）：已经能打成一个 24.58 MB 的 APK 装进手机，
> 不装 Expo Go、不连电脑、断网就能跑。
> 能背单词、按 FSRS 排复习、进度存在手机本地；「我的」页能填服务商 key、加密存本机、当场验通；
> 能选词生成英语短文；写过的东西进「历史」能翻回去读，能整篇翻成中文逐段对照，能导出 `.txt` / `.csv`。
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

### 3. 本地 gradle 打成 APK（V0.9.0 起，能给别人的那条路）

这条是**交付**用的，前两条是**开发**用的。区别一句话：Expo Go 每次启动要从电脑现拉 JS，
必须和电脑同 WiFi；APK 把原生运行时 + JS bundle + 词库焊成一个文件，**断网、不连电脑都能跑**。

> 不想自己编就直接下现成的：[Releases](https://github.com/Llt-hub/vocab-reader/releases/latest)。
> 下面这套环境是「自己出包」或「改完要发新版本」时才需要。

前置（一次性，全部装 D 盘；细节与踩坑见 `docs/06` §2.87）：

| 项 | 版本 / 位置 |
|---|---|
| JDK | 17（`D:\Dev\jdk17`），`JAVA_HOME` 指过去 |
| Android SDK | platform 36 + build-tools 36.0.0 + NDK 28.2 + **CMake 3.31.6**（`D:\Android\Sdk`） |
| Gradle 用户目录 | `D:\Android\gradle-home`，`GRADLE_USER_HOME` 指过去 |

**第一次打包前**先确认 `app/assets/lexicon.db` 在。它被 gitignore 了，clone 下来没有，
要从仓库里的 `data/lexicon/*.json` 生成一次（5.1 MB、58,185 词）：

```powershell
python tools\build_lexicon_sqlite.py      # 0.8 秒。只用标准库，有 Python 3.8+ 就能跑，不用建 venv
```

然后四条命令：

```powershell
cd app
npx expo prebuild -p android --no-install      # 生成 app/android（6.7 秒）
node scripts/patch-android.mjs                 # 补上两处手改（幂等）
cd android
gradlew.bat assembleRelease -PreactNativeArchitectures=arm64-v8a
```

产物 `android/app/build/outputs/apk/release/app-release.apk`，24.58 MB，装到手机即可。

**为什么要有那个 patch 脚本**：`android/` 整个目录 gitignore（是生成物），
`prebuild` 一跑就是全新的，两处必要改动会跟着没：

1. 顶层 `build.gradle` 的两个 `repositories` 块，把阿里云三镜像
   （`repository/google`、`repository/public`、`repository/gradle-plugin`）插到
   `google()` / `mavenCentral()` **之前**——不加会在 prefab 依赖下载上挂死十几分钟，
   表现是「TCP 连上但几乎不传数据」，不是报错，就是不动；
2. `app/build.gradle` 加 `signingConfigs.release`（从 `findProperty('VR_STORE_*')` 读四项），
   并把 `buildTypes.release` 改成「有 `VR_STORE_FILE` 就用正式 key，没有才退回 debug key」
   —— 用 debug key 签出来的包，以后换正式 key 无法覆盖安装。
3. `gradle/wrapper/gradle-wrapper.properties` 的 `distributionUrl` 换腾讯镜像。
   走官方 `services.gradle.org` 会卡住，或直接报
   `PKIX path building failed: unable to find valid certification path`。
   **这条特别坑**：wrapper 的缓存目录名是按 URL 算的，换了 URL 就得重下一次，
   所以本地明明已经有同版本 gradle 也照样会去下、照样失败。

跑完想确认一眼：

```powershell
Select-String android\build.gradle -Pattern 'maven.aliyun'                    # 应 6 行（两个块各 3 条）
Select-String android\app\build.gradle -Pattern 'VR_STORE_FILE'               # 应 2 处
Select-String android\gradle\wrapper\gradle-wrapper.properties -Pattern 'tencent'  # 应 1 行
```

**keystore 要自己生成一个**（`.jks` 在 `.gitignore` 里，仓库不会给你）：

```powershell
& 'D:\Dev\jdk17\bin\keytool.exe' -genkeypair -v `
  -keystore 'D:\Android\keys\vocab-reader.jks' -storetype PKCS12 `
  -alias vocab-reader -keyalg RSA -keysize 2048 -validity 10950 `
  -dname "CN=VocabReader, OU=Personal, O=LLT, L=Qingdao, ST=Shandong, C=CN" `
  -storepass 换成你的库口令 -keypass 换成你的key口令
```

签名四项写在**全局** `D:\Android\gradle-home\gradle.properties`（不是项目里的那份，
项目里的会被 prebuild 覆盖），长这样：

```properties
VR_STORE_FILE=D:/Android/keys/vocab-reader.jks
VR_STORE_PASSWORD=你的库口令
VR_KEY_ALIAS=vocab-reader
VR_KEY_PASSWORD=你的key口令
```

> 🔑 **这个 `.jks` 丢了，以后所有版本都装不上去**。安卓认「包名 + 签名」是不是同一个 App，
> 换签名只能先卸载再装，手机里的背词记录和文章一起没。备份到别处，别只留一台机器。
> 改成相对路径也能跑，但换台电脑就找不到——建议写绝对路径 + 单独备份 keystore。

> **两个必踩的硬坑**（缺一不可，单开都实测无效）：
> ① 注册表 `HKLM\SYSTEM\CurrentControlSet\Control\FileSystem\LongPathsEnabled = 1`；
> ② 用 CMake 3.31.6（它的 Ninja 是 1.12.1；SDK 自带 3.22.1 的 Ninja 1.10.2 **不认长路径**），
> 并在**全局** `D:\Android\gradle-home\gradle.properties` 写一行 `android.cmakeVersion=3.31.6`
> （写项目里那份没用，prebuild 会覆盖）。
> 不做的报错是 `Filename longer than 260 characters`——RN 新架构的 codegen JNI 路径有 378 字符，
> 把项目挪到 `D:\vr` 都还差 44 字符。

**装到手机**：数据线要**能传数据**（判据：下拉通知栏点「正在通过 USB 充电」能弹出
「传输文件」选项），手机上开 USB 调试。然后：

```powershell
& 'D:\Android\Sdk\platform-tools\adb.exe' install -r 'D:\Android\builds\vocab-reader-0.9.0-arm64.apk'
```

`adb devices` 显示 `unauthorized` 但手机没弹窗时，`adb kill-server` + `start-server` 重启一次
就会弹出来。开发者选项里那个「**等待调试程序**」别开，开了 App 一启动就卡住等调试器。

⚠️ 装了 APK 之后，**它跟 Expo Go 是两个沙盒**：`study.db` 是空的、key 要重填，
Expo Go 里的记录和文章过不来。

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
src/Shell.tsx        底部三个 tab + 全局顶部安全区；不引导航库，一个 useState
src/StudyScreen.tsx    背单词：卡片、四档自评、进度、结束页、退回上一题
src/GenerateScreen.tsx 生成短文：选来源 → 预览剔词 → 流式正文 → 写完给「打开这篇」
src/HistoryScreen.tsx  历史：按日期分组、详情页、翻译、导出三种
src/MeScreen.tsx       填服务商 key、保存并测试、清除
src/ArticleView.tsx    正文渲染（生成页和历史详情共用）：高亮、点词浮层、逐段译文
src/session.native.ts  真机：到期优先取词、批次续传、落 study.db
src/session.web.ts     浏览器：内存版，接口一致
src/articles.native.ts / .web.ts   文章表读写（web 侧是内存实现）
src/generate.ts        短文生成：拼 prompt + 解析流式响应 + 覆盖统计
src/translate.ts       整篇翻译：按段号流式返回、逐段对齐
src/chat.ts            streamChat 的 fetch/超时/取消，两个功能共用
src/highlight.ts       正文里把目标词标出来（含词形变化匹配）
src/fsrs.ts            FSRS（照 py-fsrs 逐行移植，见下）
src/studyDb.ts         study.db 建表与 context
src/keys.ts            服务商预设、SecureStore 存取、掩码、pingProvider
src/exportText.ts      拼三种导出内容；exportFile.native/.web 负责写文件与分享
src/types.ts           Word / RESULTS / RESULT_LABELS
src/theme.ts           颜色（主色与网页版 #FF4B4B 一致）
assets/lexicon.db       词库（gitignored，由脚本生成）
assets/lexicon-preview.json  400 词样本（进版本库，给 web 用）
scripts/                对账工具与 fixture
```

### 两个数据库，一读一写

- `lexicon.db`：**只读**，随包发布，58,185 词。换词库 / 重新生成时整份替换，
  所以它绝不能放用户记录。生成方式（在仓库根，只用标准库）：

  ```powershell
  python tools\build_lexicon_sqlite.py
  ```

- `study.db`：**可写**，只在这台手机上。三张表：`batch`（`done = 0` 表示没背完）、
  `batch_word`（每词 + 抽词时的释义快照 + 作答）、`event`（每次作答一条，**唯一真相**）。
  FSRS 的卡片状态不存，每次启动从 `event` 重放——和网页版 `schedule.py` 的存储边界一致。
- **退回上一题 = 从 `event` 里删掉那一条**，不是只翻页。状态既然全靠重放，删一条就等于
  这个词没答过，改判才改得动下次复习的日子。写答案时也是先删同批同词的旧条目再插新的
  （一个事务），所以一个词在一批里永远只留最后一次判断。在结束屏退回还要把 `batch.done`
  改回 0，否则重开会当成这批已完结、直接开新批次。

---

## 填服务商 key（「我的」页）

key 存在 `expo-secure-store`（安卓侧是 Keystore 保护的密文），**不进 SQLite、不打日志**；
界面永远只显示后四位。浏览器里没有这套 API，降级为内存变量，刷新即失。
「保存并测试」会当场发一次 `max_tokens: 8` 的请求，成本约等于零，但能当场分出
key 错 / 地址错 / 余额不足 / 网络不通。

### 三个阿里云档位，别配串

阿里云现在有两个前端入口、一套底层模型服务，**key 前缀与 Base URL 必须成对**，混用必 401：

| 你在哪建的 key | 前缀 | Base URL |
|---|---|---|
| 千问AI平台（qianwenai.com）→ API Keys → 按量付费 | `sk-` **或 `sk-ws-`** | `https://maas.qianwenaiapi.com/compatible-mode/v1` |
| 千问AI平台 → Token Plan | `sk-sp-` | `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1` |
| 百炼 Model Studio（bailian.console.aliyun.com） | `sk-` | `https://dashscope.aliyuncs.com/compatible-mode/v1` |

千问AI平台**不提供** Coding Plan——那是百炼侧的产品，别照网上的对照表硬套。
另外控制台的「按量付费」区块上方会直接印出你这台账号的地域地址（带 `cn-beijing` 前缀），
**以那行为准**，比任何文档都可靠。

### 钱的事

学生有两条权益，都在同一个阿里云账号下：新人免费额度（每个模型 100 万 token / 90 天 /
仅华北2北京）和「云工开物」300 元券（1 年）。计费顺序是**免费额度 → 资源包 → 代金券 → 自付**，
所以前 90 天账单基本是 ¥0.00，看账单页看不到钱不等于 key 没生效。

⚠️ 反过来，**领了券就别开「免费额度用完即停」**：那开关一旦打开，额度耗尽时服务直接
返回 403，券根本没机会接手。这个 App 用的 token 极少（一篇短文几千），不用为额度操心。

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
在四个 tab 之间切换而不丢当前进度、填服务商 key 并当场验证能不能调通、
用选中的词生成英语短文（四种来源 × 5 种文体 × 3 档水平，正文生词高亮，点词看释义）、
生成过的短文自动存进手机并按日期翻回去读（可凭一个词找回，半截断流的也留着并标「未写完」）、
把读的那篇整篇翻成中文并逐段对照着读、把短文和词表导出去（`.txt` / `.csv`，走系统分享面板）。

**还不能**：iOS。安卓壳已经有了（下面的 §3），走的是本地 gradle，不用 EAS。

### 取词这一块的两个关键选择

**「背错的」查流水，不查当前批次的 `marks`**。`marks` 只对应当前这一批 12 个词，
批次一换就整组重置，跨批次、隔天的错词永远取不到（第一版就是这么错的，真机上 owner
连标两轮都是空的）。现在查 `event` 表：`result IN ('unknown','hard')` 按词分组、
取最近标的那次排序、上限 12。同一个词标过多次只出现一次。

**来源选中后要把候选词摊开**。三个自动来源（这一批 / 今天到期 / 背错的）都是点一下就定，
用户对「要拿哪 12 个词去写」没有感知。所以中间加了一层可剔除的预览：每个词点一下划掉（变灰 + 删除线）、
计数实时变、全点掉会拦住不发请求；换来源清空勾选，但答完一个词不清空。
「自己挑」是边打字边查库，450ms 防抖。

**一个定下来的语义**：错过后又背熟的词，仍然留在「背错的」里，不排除。专门拿薄弱词造句更有用，
答对一次不等于掌握；老错词会被新错词按「最近标的在前」自然挤出 12 个上限。别当 bug 修掉。

### 历史落盘这一块的三个关键选择

**`article` 表不存释义**。目标词只存词名（JSON 数组），点开详情时用 `session.lookup()` 现查
`lexicon.db`。这样表不会因为每篇重复十几个词的释义而膨胀；代价是词库换了释义、老文章看到的释义
会变——这和 `batch_word` 存释义快照的口径**故意不一致**：背词要看「当时看到的是哪句」，
读文章看「现在这个词什么意思」。别把这两处统一。

**词表用 JSON + `LIKE '%"sow"%'`，不另建关联表**。目标词是这篇的一部分，没有跨篇共享的实体意义，
引号天然就是词边界。代价是 LIKE 用不上索引，但每篇约 1.5 KB，几百篇全表扫仍是毫秒级；
真到几千篇再上 FTS。

**正文渲染抽成 `ArticleView`，生成页和历史详情共用**。否则「历史里点词不弹释义」这种分叉 bug
只会在真机上被发现。里面浮层必须用 `Modal` 而不是组件内 absolute——组件会被塞进 `ScrollView`，
absolute 的定位基准变成滚动内容，浮层盖不满屏还会跟着列表滚走。

### 翻译与导出这一块的四个关键选择

**整篇一次翻，不逐段点翻**。段与段之间的代词、承接词、术语只有看到全文才定得下来；逐段请求便宜，
但「她」「它们」会悬空。手机上还多一条——逐段要在长文里滚动找那一根细线、点 n 次就是 n 次请求。
代价是一次请求要等 10–30 秒，所以给了进度（秒数 + 已收字数）和一个取消。
**没有做「逐 token 把中文塞到段落下面」**：模型回的段号可能乱序或重发，边翻边上屏会跳段，
比等几秒更难读，翻完一次性上屏反而干净。

**默认只看英文，刚翻完那一篇才自动切到对照**。老文章再打开时回到「已有译文，现在只看英文」，
点一下「中文对照」才显示——这是 owner 定的口径。刚翻完必须自动展示，否则用户点完翻译看不出变化，
会以为没生效。

**只有整篇成功才落库**。一次 429 若被写进 `article.translation`，这篇就被永久钉成「翻不出来」，
用户下次打开看到的是半截中文而不是重试机会。失败时译文块显示原因 + 「再试一次」，正文照常可读；
模型没按段号返回时把整篇译文**整块**放出来，绝不硬塞进某一段。

**导出拆成三层**：`exportText.ts`（拼文件内容，纯函数，不 import 任何 Expo 模块，能脱机跑用例）→
`exportFile.native.ts` / `.web.ts`（落盘 + 系统分享面板 / 浏览器下载）→ 详情页的弹层。
这样「文件内容对不对」能靠 node 验，不用每次都上手机点。三种内容：短文 `.txt`、
短文 + 译文 `.txt`（译文隔 **4 个空行**，网页版是 6，手机上 6 行要滑两屏）、
目标词表 `.csv`（四列中文表头 + **UTF-8 BOM**，否则安卓的 WPS / Excel 打开中文乱码）。
**不做 `.md`**——手机上点开是一屏 `#` 和 `**`，用户会以为文件坏了。

### 生成短文这一块的两个关键选择

**走流式，不走非流式**。非流式下客户端要等服务端把整个 body 写完才算完成，
一篇 200 多词正文的静默期就有 50 多秒，中间任何一层网关空闲超时都可能先掐断连接
（真机实测连试四次，全是 `Fetch request has been canceled`，正文一个字没拿到）。
现在用 `expo/fetch` 的 `ReadableStream` 逐段解析 SSE，边收边显示；超时判定用**空闲 75 秒**
而不是总时长——「有字节在到」就是活着。

**对 `qwen3*` 关思考**。qwen3 是混合推理模型，默认先吐一大段 `reasoning_content` 再写正文，
一篇 200 词能被拖到 50 秒开外。请求里因此带 `enable_thinking: false`（只对 `qwen3*` 发，
其他厂商不认识这个字段；万一被判 400 会自动去掉重发一次）。关掉之后**同一把 key、同一个模型，
从 50 多秒不出结果变成约 5 秒出文**。

顺带一说：`cleanArticle()` 会剥掉模型自作主张加的 `**`、行首 `#` 和列表符——提示词里明明写了
「不使用 Markdown」，实测它还是会加，所以代码必须兜底。

**请求那一层已经抽到 `chat.ts` 的 `streamChat()`**（V0.8.9）。上面这些流式 / 空闲判死 / 关思考 /
状态码分档 / 半篇兜出去逻辑只有一份，生成和整篇翻译共用；`generate.ts` 只剩「拼提示词 → 调它 → 换字段名」。
加翻译时没能复制第二份——两份一分开，以后改超时策略必然只改一处。

---

## 已知坑（`docs/06` §2.79–§2.87 有完整记录）

- **`useStudyDb()` 会抛错，web 入口没挂 Provider**：任何要同跑浏览器预览的页面必须用
  `useStudyDbOptional()` 并判空。这条 `tsc` 和两端 bundle 全绿都发现不了——bundle 200 只证明
  打得出来、不证明跑得起来（`06` §2.85）。
- Expo Go 的 **Scan QR 有 bug** → 用 Enter URL。
- **校园网设备隔离** → 手机开热点、电脑连热点。
- **Expo Go 版本必须等于项目 SDK**（当前 59）；不匹配时升级项目，不要降级手机 App。
- **底部固定栏不要写死内边距**：安卓三键导航 ≈ 48dp、手势导航 ≈ 24dp、隐藏 = 0，
  一律读 `useSafeAreaInsets().bottom`。
- **顶部固定栏同样不能写死**：安卓 15 起强制 edge-to-edge，内容画到状态栏下面。滚动内容压住了
  还能滚出来，**固定在顶部的 bar 被压住就直接点不到**（历史详情页的 `‹ 历史` 就是这么挂的），
  必须 `paddingTop: N + insets.top`。
- **新增原生模块后 Metro 必须 `--clear` 重启**，真机还要摇一摇 Reload，否则跑的还是旧 bundle。
- **判断 key 属于哪个套餐**要看它在哪个控制台、哪个区块建的，别看前缀猜，也别信二手对照表。
- **「ping 通」不等于「生成通」**：ping 只有 8 token，秒回；生成是几百 token 的长响应。
  两者表现不一致时，先看请求方式（流式/非流式）和输出量，别先怀疑 key。
- **`StyleSheet.absoluteFillObject` 在 RN 0.89 的类型里已经没有了**，遮罩要手写四边定位。
- **`useSession()` 每次渲染都返回新对象**：把 effect 的依赖写成 `[session]` 会让
  `setState → 重渲染 → 新 session → effect 再跑` 打成无限循环。依赖必须落到具体字段
  （`batchWords` / `dueWords` / `wrongWords` / `lookup`）。这是 React 通用坑，不是 RN 独有。
- **`expo-file-system` 的旧 API 在 SDK 59 运行时会直接抛**：`writeAsStringAsync` / `cacheDirectory`
  标了 deprecated，注释原话 `This method will throw in runtime`。必须用 `new File(Paths.cache, name)` +
  `create({ overwrite: true })` + `await write(text)`。注意 `exists` 是**属性**不是方法
  （写成 `file.exists()` 会静默拿到一个函数对象，条件永远为真）。
- **SQLite 没有 `ADD COLUMN IF NOT EXISTS`**：给已有表加列只能 `PRAGMA table_info` 查一遍再
  `ALTER TABLE ADD COLUMN`。`CREATE TABLE IF NOT EXISTS` 对已存在的表一句话都不执行——
  光改 `SCHEMA`，老库永远拿不到新列。
- `tsc` 只检查 App 代码，`scripts/` 已从 `tsconfig` 排除（那边的 node 类型靠 esbuild，不进类型检查）。
