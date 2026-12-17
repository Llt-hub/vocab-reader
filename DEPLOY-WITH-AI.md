# 不想自己敲命令？让你的 AI 助手帮你装

这个项目现在最小只需要三件事：**一台电脑、一个 Python、一个模型 key**。
剩下的（建环境、装依赖、填配置、起界面）都可以交给 AI 助手做——你不用懂它们是什么。

下面分成两种人，各看自己的那一段。

---

## 一、你打算让 AI 助手代劳

### 你要做的（只有两件）

1. 打开你平时用的 AI 助手（豆包都行），把下面代码块里**整段**复制给它，一起发过去；
2. 它装到一半会停下来问你要 **API key**。去 DeepSeek 控制台复制一个（`sk-` 开头），
   自己粘进 `.streamlit/secrets.toml` 里 `api_key = ""` 的引号中间——**不要粘给 AI**。
   不想现在办 key 也行，先让它跑离线示例，看到界面再用。

```text
请帮我在本地把 GitHub 上的开源项目 vocab-reader 跑起来，我是非程序员，请一步步做，
每一步用一句中文告诉我你在干什么。

项目：https://github.com/Llt-hub/vocab-reader
目标：最后我能双击一个文件，在浏览器里看到它的界面。

请严格按下面的顺序做：

1. 确认这台电脑有 Python 3.10 或更新的版本（Windows 试 `py -3 --version`，mac/Linux 试
   `python3 --version`）。没有的话：Windows 用 `winget install Python.Python.3.13`，
   mac 用 `brew install python@3.13`，都没有就用官网 https://www.python.org/downloads/ 下载。
   注意 Ubuntu 22.04 自带的就是 3.10，够用，不用另外装。
2. 把项目取到本地，放在桌面或文档目录下，不要放在需要管理员权限的位置：
   有 git 就 `git clone https://github.com/Llt-hub/vocab-reader.git`，
   没有 git 就下载 https://github.com/Llt-hub/vocab-reader/archive/refs/heads/main.zip 并解压。
3. 进入项目目录，运行 `python tools/bootstrap.py check`，把它打印的四行原样给我看。
   这个命令只体检、不改东西。
4. 运行 `python tools/bootstrap.py`。它会自己建虚拟环境、装依赖、起界面。
   第一次会下载几十 MB，需要几分钟，不要中途打断。
5. 界面起来后，浏览器访问 http://localhost:8501 。如果页面能打开、左边能贴词，
   就算装好了。把这一步的结果告诉我。
6. 然后告诉我两件事：(a) 怎么填 API key，(b) 这个窗口关了以后，下次怎么再打开。

请注意：
- 不要执行 `pip install -r requirements.txt`，直接用第 4 步的脚本；
- 不要把你的 key 打印到聊天里，也不要把 key 写进任何会提交到 git 的文件；
- `.streamlit/secrets.toml` 是本地私密文件，已列在 .gitignore 里，不要提交它；
- 装依赖如果卡住：脚本已经会自动换国内镜像（清华 → 阿里云 → 腾讯云 → 中科大 → 官方）。
  四个镜像都失败，说明这台机器的网络拦了这些域名；把报错原文贴给我，或让我用
  `$env:VR_PIP_INDEX = "https://你能连上的镜像/simple"` 换一个源再试，不要自己改项目代码；
- 任何一步报错，先把报错原文贴给我，不要自己猜着改项目代码。
```

### 它跑完之后，你自己核对三行就够

在项目目录里打开终端，运行：

```bash
python tools/bootstrap.py check
```

看到类似下面这样、并且四个 ✗ 都变成 ✓，就真装好了：

```
[1/4] Python        3.13.14  ✓
[2/4] 虚拟环境      .venv 已就绪  ✓
[3/4] 依赖          都装好了  ✓
[4/4] API key       已填，会调用真实模型  ✓
```

---

## 二、你打算自己动手

在项目目录里：

| 系统 | 双击 / 运行 | 说明 |
|---|---|---|
| Windows | 双击 `启动.bat` | 缺 Python 时会告诉你装哪个，并自动打开下载页 |
| macOS | 双击 `start.command` | 第一次可能要在「系统设置 → 隐私与安全性」里放行 |
| 任意系统终端 | `bash start.sh` | 等同于上面两个 |

这个脚本会依次做四件事，全自动：找 Python → 建 `.venv` → 装 `streamlit`（界面才需要；命令行模式不装任何第三方包）→ 起界面。
你也可以只跑其中一段：

```bash
# 只体检，不改任何东西（退出码 0 = 能跑）
python tools/bootstrap.py check

# 起界面（默认）
python tools/bootstrap.py

# 只用命令行：不装 streamlit，也不装任何第三方包
python tools/bootstrap.py cli --words "ambiguous, coherent, empirical"
```

---

## 三、卡住了看这里

| 你看到的 | 原因 | 怎么办 |
|---|---|---|
| `Python not found` / `不是内部或外部命令` | 没装 Python，或装的时候没勾 `Add python.exe to PATH` | 重装 Python，装的时候勾上那个复选框；或直接用 `winget install Python.Python.3.13` |
| `需要 3.10 或更新` | 装的是 3.9 或更老 | 新版和旧版可以共存，装 3.12/3.13 后再启动一次；Ubuntu 22.04 自带 3.10，本来就够 |
| `ModuleNotFoundError` / `No module named ...` | 多半是绕过了启动脚本，或者自己在系统 Python 里跑却缺了某个包 | 命令行模式不需要任何第三方包，用 `python tools/bootstrap.py cli --words "..."`；界面缺 streamlit 就让 `python tools/bootstrap.py` 装 |
| 装依赖一直卡住 / 超时 | 网络到不了那几个镜像 | 脚本会自动依次试清华、阿里云、腾讯云、中科大，最后才是官方 PyPI，屏幕上会写「第几个源」。全部失败时它会提示怎么换源：设 `VR_PIP_INDEX` 指向你能连上的镜像再启动；也可以把那一屏报错发给 AI 助手，让它接着装 |
| `ensurepip is not available`（Linux） | Ubuntu/Debian 默认不带 `python3-venv` | 正常不用管，启动脚本会自己补 pip；万一失败：`sudo apt install python3-venv python3-pip` 后再启动一次 |
| `python3: command not found`（Linux） | 这台系统没装 python3 | `sudo apt install python3`（Ubuntu 22.04 装出来是 3.10，够用） |
| 页面能开，但生成的文章跟词表无关 | 没填 key，走的是内置离线示例 | 填 `.streamlit/secrets.toml` 里任一家的 `api_key`；页面会明确提示「覆盖率不作数」 |
| 生成报「密钥无效（HTTP 401）」 | key 抄错，或与 `base_url` 不是同一家 | 去控制台重抄一次；确认 `[llm] provider` 和填了 key 的那一段是同一家 |
| 文章写一半断了 | `max_tokens` 给小了（思考链吃了额度） | 模板默认 8192，别改小 |
| 8501 端口被占用 | 之前那个界面还开着 | 关掉旧的窗口；或直接访问提示里给出的新地址 |

---

## 四、把电脑交给 AI 之前，你需要知道的三件事

1. **它只能动你给它的那个目录。** 上面对话里限定了「桌面或文档目录」，不要授权整个 C 盘或系统目录。
2. **key 不该出现在聊天记录里。** 让 AI 把文件准备好，你自己粘 key——它对项目没有任何依赖，
   填错一次就能换，但泄露了就收不回来。
3. **它的每一步都可核对。** `python tools/bootstrap.py check` 打出来的四行就是全部状态；
   它说「装好了」，你用这一个命令就能验证真假。

---

## 五、为什么不是「下载一个 exe 就好了」

那是最省事的形式，但现在还不到时候，原因如实写在这里：

- 打包成 exe 需要把 Streamlit 一起塞进去，成品大约 100 MB 起；
- 未签名的 exe 在国内常被安全软件拦下来，反而让不懂电脑的人更慌；
- 每次改代码都要重新打包，而现在的迭代速度还很快。

真要做，前提是「功能稳定 + 想清楚签名与分发」。在那之前，启动脚本已经能把步骤收到「双击一次」。