/**
 * 把 prebuild 之后必须做的三处手改重新打上去。
 *
 * 为什么需要它：`app/android/` 是 `npx expo prebuild` 的生成物，整个目录 gitignore，
 * 里面有几处改动一 prebuild 就没了——
 *   1. `android/build.gradle` 的两个 repositories 块最前面插阿里云三镜像。
 *      不插的话，CMake 配置阶段解析 prefab 依赖会「TCP 连上但几乎不传数据」，
 *      表现为卡十几分钟不动（不是报错，就是不动）。
 *   2. `android/app/build.gradle` 加 `signingConfigs.release`（从 VR_STORE_* 四项读），
 *      并把 `buildTypes.release` 的签名改成「有 VR_STORE_FILE 就用正式 key，没有退回 debug」。
 *      不设的话 release 会用 debug key 签，以后换正式 key 无法覆盖安装，只能卸载重装。
 *   3. `gradle/wrapper/gradle-wrapper.properties` 的 distributionUrl 换腾讯镜像。
 *      走官方 services.gradle.org 在国内会卡住，或报
 *      `PKIX path building failed: unable to find valid certification path`。
 *      注意 wrapper 的缓存目录名是按 URL 算的，换 URL 就得重下一次——
 *      本地明明已有同版本也照样会去下。
 *
 * 幂等：已经改过就跳过，重复跑不会重复插入。
 *
 * 用法（在 app 目录下，紧跟 prebuild 之后）：
 *   node scripts/patch-android.mjs
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const androidDir = resolve(here, '..', 'android')

function fail(msg) {
  console.error(`✗ ${msg}`)
  process.exit(1)
}

if (!existsSync(androidDir)) {
  fail('找不到 app/android —— 先在 app 目录跑 npx expo prebuild -p android')
}

// ── 1. 阿里云镜像 ───────────────────────────────────────────────────
const rootGradlePath = resolve(androidDir, 'build.gradle')
let rootGradle = readFileSync(rootGradlePath, 'utf8').replace(/\r\n/g, '\n')

const MIRRORS = [
  "    maven { url 'https://maven.aliyun.com/repository/google' }",
  "    maven { url 'https://maven.aliyun.com/repository/public' }",
  "    maven { url 'https://maven.aliyun.com/repository/gradle-plugin' }",
].join('\n')

if (rootGradle.includes('maven.aliyun.com/repository/google')) {
  console.log('· build.gradle：阿里云镜像已在，跳过')
} else {
  const before = rootGradle
  rootGradle = rootGradle.replace(
    /(repositories \{\n)(\s+google\(\))/g,
    (_, head, google) => `${head}${MIRRORS}\n${google}`,
  )
  if (rootGradle === before) {
    fail('build.gradle 里没找到 `repositories {` 紧跟 `google()` 的形状，prebuild 模板可能变了，得手改')
  }
  writeFileSync(rootGradlePath, rootGradle, 'utf8')
  console.log('✓ build.gradle：两个 repositories 块插了阿里云三镜像')
}

// ── 2. release 签名 ────────────────────────────────────────────────
const appGradlePath = resolve(androidDir, 'app', 'build.gradle')
const appGradleText = readFileSync(appGradlePath, 'utf8').replace(/\r\n/g, '\n')

if (appGradleText.includes("findProperty('VR_STORE_FILE')")) {
  console.log('· app/build.gradle：release 签名配置已在，跳过')
} else {
  const lines = appGradleText.split('\n')

  const RELEASE_BLOCK = [
    '        release {',
    '            // 四项从 Gradle 用户目录的 gradle.properties 读（VR_STORE_*），不进仓库。',
    '            // 没设就不填，交给下面 buildTypes.release 退回 debug key。',
    "            if (findProperty('VR_STORE_FILE')) {",
    "                storeFile file(findProperty('VR_STORE_FILE'))",
    "                storePassword findProperty('VR_STORE_PASSWORD')",
    "                keyAlias findProperty('VR_KEY_ALIAS')",
    "                keyPassword findProperty('VR_KEY_PASSWORD')",
    '            }',
    '        }',
  ]

  const scIdx = lines.findIndex((l) => /^\s*signingConfigs \{\s*$/.test(l))
  if (scIdx === -1) fail('app/build.gradle 里没找到 `signingConfigs {`')
  lines.splice(scIdx + 1, 0, ...RELEASE_BLOCK)

  const btIdx = lines.findIndex((l) => /^\s*buildTypes \{\s*$/.test(l))
  if (btIdx === -1) fail('app/build.gradle 里没找到 `buildTypes {`')

  const relIdx = lines.findIndex((l, i) => i > btIdx && /^\s*release \{\s*$/.test(l))
  if (relIdx === -1) fail('buildTypes 里没找到 `release {`')

  const sigIdx = lines.findIndex(
    (l, i) => i > relIdx && l.trim() === 'signingConfig signingConfigs.debug',
  )
  if (sigIdx === -1) {
    fail('buildTypes.release 里没找到 `signingConfig signingConfigs.debug`，prebuild 模板可能变了，得手改')
  }
  lines[sigIdx] =
    "            signingConfig findProperty('VR_STORE_FILE') ? signingConfigs.release : signingConfigs.debug"

  writeFileSync(appGradlePath, lines.join('\n'), 'utf8')
  console.log('✓ app/build.gradle：加 signingConfigs.release，release 改条件签名')
}

// ── 3. gradle wrapper 走腾讯镜像 ────────────────────────────────────
const wrapperPath = resolve(androidDir, 'gradle', 'wrapper', 'gradle-wrapper.properties')
if (!existsSync(wrapperPath)) fail('找不到 gradle-wrapper.properties')

let wrapper = readFileSync(wrapperPath, 'utf8').replace(/\r\n/g, '\n')
const OFFICIAL = 'https\\://services.gradle.org/distributions/'
const TENCENT = 'https\\://mirrors.cloud.tencent.com/gradle/'

if (wrapper.includes('mirrors.cloud.tencent.com')) {
  console.log('· gradle-wrapper.properties：已是腾讯镜像，跳过')
} else if (!wrapper.includes(OFFICIAL)) {
  console.log('! gradle-wrapper.properties：distributionUrl 不是官方地址，没动它（自己看一眼）')
} else {
  wrapper = wrapper.replace(OFFICIAL, TENCENT)
  writeFileSync(wrapperPath, wrapper, 'utf8')
  console.log('✓ gradle-wrapper.properties：distributionUrl 换腾讯镜像')
}
