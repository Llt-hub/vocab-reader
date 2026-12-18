# vocab-reader

**输入一批正在背的单词，得到一篇用上它们的英文短文**——漏了哪几个词，逐条列出来，不假装成功。

### 先试再说

- 国内直连（推荐）：[魔搭创空间 · 单词成文](https://modelscope.cn/studios/AdranLee/vocab-reader)
- 海外备用：[vocab-reader.streamlit.app](https://vocab-reader.streamlit.app)

打开就有东西看：页面上预先放着一篇**已经生成好的示例短文**（目标词加粗、底部给覆盖率），不用先注册、先贴词、先等模型。看完觉得对味，再把你自己正在背的词粘进去，点生成，得到属于你的那篇。

不用装 Python、不用填 key（站点用的是项目侧那把；开发期不限次，用多少算多少）。免费实例闲置会休眠，第一次打开可能要等一会儿：Streamlit 那个点页面上的「Yes, get this app back up!」，魔搭那个等它自己拉起即可。

> 为什么有两个入口：Streamlit 的域名在 Google Cloud 上，国内手机流量基本连不上（实测解析到 `35.201.127.49`、响应头 `Via: 1.1 google`，校园网能通但要等 20 秒左右）。魔搭创空间在国内直连，所以国内传播优先给前一个链接。部署细节见 `DEPLOY-MODELSCOPE.md`。

## 这是什么

背完一批单词，最缺的不是复习提醒，而是一个**再见一次**的场合——在一个你愿意读下去的句子里碰到它，记住的是用法，不是它在词表里的位置。

vocab-reader 做的就是这件事：你把自己正在背的词丢进去，它调用模型 API 写一篇包含这些词的英文短文，读完顺便知道哪些词用上了、哪些没用上。它不替你背单词，也不做复习调度。

适合正在准备四六级、考研、雅思托福词表的人，尤其是「词都认识、连成句子读不顺」那个阶段；也适合想看一个 LLM 小工具怎么把覆盖率做扎实的人。

![界面：左边生成设置，右边一篇 20 词短文，目标词加粗，底部写着覆盖 100%（20/20）、缺失 0 个、耗时 7.2 秒、2 轮](docs/img/app.png)

- **按你的词写**：词表是输入，不是事后筛选；
- **覆盖率如实报**：`6/7` 就是 `6/7`，漏了哪个词逐条列出来，不假装成功；
- **漏了就补一轮**：带着缺失词重写，默认最多 3 轮，宁可少一个词也不硬凑句子；
- **几乎不花钱**：单次约 0.6 分（0.006 元），100 篇 0.6 元——背单词的附属功能，不该比会员还贵。

```
$ python tools/bootstrap.py cli --words "ambiguous, coherent, empirical, feasible, legitimate, compensate"

When people talk about whether a policy or a business decision actually works,
the discussion often becomes unclear because the goals are **ambiguous**...

覆盖率：100%（6/6）    缺失词：无    生成轮数：1
已保存：data/records/20261216-230129.md
```


---

## 三分钟跑通

只需要 **Python 3.10+**（3.10 缺标准库 `tomllib`，脚本会自动补一个 `tomli`；实测 3.10 / 3.13 / 3.14 跑通，Ubuntu 22.04 自带的就是 3.10）。不需要你敲 `pip`，也不用懂虚拟环境。

| 系统 | 你要做的 |
|---|---|
| Windows | 双击 **`启动.bat`** |
| macOS | 双击 **`start.command`** |
| 任意系统（终端） | `bash start.sh` |

它会自己做完四件事：找 Python → 建 `.venv` → 装依赖（界面要 `streamlit`，第一次几十 MB，需几分钟）→ 起界面。第一次跑完后，浏览器打开 <http://localhost:8501>，左边贴词、点「生成文章」就能看结果。

> 没装 Python 的话，`启动.bat` 会告诉你装哪个版本，并直接打开下载页。
> 装 Python 时记得勾 **Add python.exe to PATH**——这是唯一一个脚本没法替你做的判断。

**不想自己动手？** 把 [`DEPLOY-WITH-AI.md`](DEPLOY-WITH-AI.md) 里那段话复制给你的 AI 助手，让它代劳；装完用一条命令就能核对真假：`python tools/bootstrap.py check`。

**只想要命令行**——不用装 Streamlit，**也不用装任何第三方包**（HTTP 走标准库 `urllib`）：

```bash
python tools/bootstrap.py cli --words "ambiguous, coherent, empirical, feasible"
```

一台只有 Python 3.11+ 的机器，clone 下来就能跑；3.10 只额外装一个 200 KB 的 `tomli`（补标准库缺的 `tomllib`）。

### 知道自己在做什么的人：手动装

```bash
git clone https://github.com/Llt-hub/vocab-reader.git
cd vocab-reader

python -m venv .venv
.venv\Scripts\activate          # Windows；macOS / Linux 用 source .venv/bin/activate

pip install -r requirements.txt   # 只有 streamlit（+ 3.10 的 tomli），其余是它们的依赖
```

`requirements.txt` 刻意只列界面需要的那一项。**不要**把自己环境的 `pip freeze` 提交上去——那会把 pandas、numpy、pyarrow 等几十个包连版本一起钉死，首次安装从一分钟变成十几分钟，换个 Python 小版本还可能因为 wheel 不存在直接装不上。

### 接上真实模型

复制模板，填入**任意一家**的 key：

```bash
# Windows
copy .streamlit\secrets.example.toml .streamlit\secrets.toml
# macOS / Linux
cp .streamlit/secrets.example.toml .streamlit/secrets.toml
```

打开 `.streamlit/secrets.toml`，只需要动两处：

```toml
[llm]
provider = "deepseek"        # 默认用哪一家

[provider.deepseek]
api_key = "sk-..."           # 填这里；其它段留空会被自动跳过
```

再跑同一条命令，`-b` 默认是 `auto`：配了 key 就走真实接口，没配就走离线示例，不会一上来就报错。

`.streamlit/secrets.toml` 已在 `.gitignore` 里，不会被提交。

### 界面就是双击启动的那个

`启动.bat` / `start.command` / `start.sh` 起来的就是界面（`streamlit run app.py`）。也可以自己起：

```bash
streamlit run app.py
```

浏览器里会打开一页：左边贴词、选水平与速度档、点「生成文章」，右边直接看带加粗目标词的正文和覆盖率；另一个标签页能翻历史记录——按日期分组，**输入一个词就能找回哪几篇用过它**（词表里没有的，也会在正文里找）。页面和命令行走的是同一套生成逻辑，不是两个版本。

> 在 PyCharm 里直接点「运行当前文件」也行——`python app.py` 会自己改用 `streamlit run` 启动，
> 不会出现「跑完没界面、只刷一屏 ScriptRunContext 警告」的情况。
> 只想要命令行的人可以一直不装 Streamlit——`app.py` 不参与命令行路径。

---

## 费用与耗时

2026-12 实测，20 个词、关思考、含失败补轮的平均值（单价见 `prices.toml`）。**按分来看**：

| 模型 | 平均耗时 | 平均花费/篇 | 说明 |
|---|---|---|---|
| **DeepSeek Flash** | 12.4s | **0.006 元（0.6 分）** | 默认；关思考后约 4 秒 |
| 硅基流动 DeepSeek-V4-Flash | 15.8s | 0.0024 元（0.24 分） | 第三方中转，见下方「备用通道」 |
| GLM-5.4 | 19.8s | 0.042 元（4.2 分） | 延迟最稳，质量备胎 |
| Qwen3.8-Flash | 26.0s | 0.0082 元（0.82 分） | 阿里云百炼；**学生用高校计划体验金≈免费** |

按 DeepSeek Flash 算：**一篇不到 1 分钱，100 篇 0.6 元，每天 3 篇一年约 6 元。** 完整横评数据在 `docs/06-测试记录.md`。

**在校学生先看这一条**：阿里云「高校计划」给 300 元体验金，用它跑通义千问基本等于免费，够写几万篇了。把 `secrets.example.toml` 里 `[provider.qwen]` 的 key 填上、`[llm] provider` 改成 `"qwen"` 即可。代价是它比默认那家慢一倍多、正文偏提纲式——先用免费的试手感，觉得顺手就继续用，想更自然再换回 DeepSeek。

给 `max_tokens` 调大不会多花钱（按实际用量计费），**给小才会出问题**——截断会让文章写一半就停，看着特别像"模型不行"。模板里默认 8192，别改小。

---

## 两个开关

### 目标词高亮

正文里的目标词会在终端里黄粗显示，落盘文件里是 `**加粗**`。判定和覆盖率用同一套词形规则（`abandon` / `abandoned` / `abandoning` 都算命中），所以「加粗的」永远等于「算命中的」。

纯本地后处理，不额外消耗 token、不增加耗时。不想要就 `--no-highlight`。

### 思考开关：快 4 秒 vs 稳一点

同一个词表，开不开思考相差 2–4 倍时间，覆盖率差别比你想象的小：

| | 20 个词 | 50 个词 |
|---|---|---|
| 关思考（默认） | 约 4 秒，实测 4/4 次 100% | 4.8–11.3 秒，**不分篇时补满 3 轮也可能停在 86%** |
| 开思考 | 约 13 秒，100% | 约 25 秒，100% |

所以：**词少（≤20）关着就好；词多（≥50）优先用下面的「分篇」，而不是开思考**——分篇更快、更便宜，也不会把文章写成清单。配置里是 `thinking = false`，改 `true` 即长期生效；只想这次换，用 `--think` / `--no-think`。

漏词不用自己数：`--min-coverage` 默认 **1.0**（每个词都要出现），少了哪个就带着它重写，最多 3 轮；三轮还补不进来说明这个词跟这篇的场景不兼容，会如实列在「缺失词」里。想省一轮、容忍漏一两个词，填 `0.9`。

### 分篇：词多时每篇 17 个词

覆盖率不是被「词多」拖累的，是被「每句要挂几个目标词」拖累的。50 个词塞进一篇 600 词的短文，
平均每 12 个词就得出现一个目标词，句子只能拿来挂词，读起来像物品清单；17 个词放进 350 词，
平均每句一个，句子还有余量讲自己的事。

| 同一批 50 词 | 结果 | 花费 |
|---|---|---|
| 一篇写完（3 次） | 2/3 次达标，读起来像物品清单 | 0.81 分/次 |
| 拆 17/17/16（1 次真跑） | 3 篇全部 100%，合计 50/50，读起来是 3 篇各自的短文 | 约 0.6 分（估） |

所以词多时加 `--chunk 17`：按每篇最多 17 个词切开发给模型，各篇独立校验，最后给一个合计覆盖率
（记录里逐篇写着各自覆盖多少）。切法是均分，而且**每篇至少 12 词才值得拆**——20 词就一篇写完，
不会拆成两个 10 词的小片。界面里对应「自动分篇」这个勾，默认开。
两篇之间的主题不会重复——每篇是一个独立的小场景，读起来是一组短文而不是一篇长文。

---

## 常用命令

下面的 `vr` 指这个前缀：`python tools/bootstrap.py cli`（它会顺带保证依赖装好）。
已经激活过 `.venv` 的人可以直接写 `python -m src.cli`，参数完全一样。

```bash
# 出文章（零参数，边生成边打印）
vr --words "ambiguous, coherent, empirical"

# 直接粘一段笔记：序号、中文释义、括号、词性、音标都会被忽略
vr --words "1. abandon 放弃
2) ambiguous（adj. 模糊的）
3. coherent /kəʊˈhɪərənt/adj. 连贯的
naive, lasting; genuine"

# 从文件读词表，同一套解析
vr --words words.txt

# 指定水平 / 文体
vr --words "..." --level CET4 --genre 叙事

# 等整篇回来再显示（脚本里调用用这个）
vr --words "..." --no-stream

# 临时换一家 / 换模型，不必改文件
vr --words "..." -p qwen -m qwen3.8-flash

# 默认就是"每个词都必须出现"（1.0）；想省一轮、容忍漏一两个词就降到 90%
vr --words "..." --min-coverage 0.9

# 词多时分篇（每篇最多 17 个词，推荐配 1.0 门槛）
vr --words "<50 个词>" --chunk 17 --min-coverage 1.0
```

粘进去的笔记里如果有**词组（give up）**，会被整条丢弃而不是只取 `give`——因为只取一个词会让覆盖率虚高。丢掉的内容会在生成前打到屏幕上，带原因和行号：

```
注意：2 条没有当成目标词 —— 第 3 行「give up 放弃」：像词组（give up），暂只支持单个单词
```

生成的文章保存在 `data/records/*.md`，含词表、覆盖率、耗时、花费，可以反复看。

---

## 隐私

- 词表、生成的文章、配置和历史都在**你自己的机器上**（`data/records/`、`.streamlit/secrets.toml`）；
- `secrets.toml`、`data/records/`、`data/vocab/` 都在 `.gitignore` 里，不会被提交；
- 唯一的网络请求是**发给你自己配置的那家模型厂商**（DeepSeek / Kimi / 智谱 / 通义等），用来生成文章；没有别的上报、没有中转服务器。

---

## 备用通道：硅基流动

官方平台注册不了（或不想实名）时，可以用第三方中转平台硅基流动，一个 key 通多家模型：

```toml
[llm]
provider = "siliconflow"
```

但要知道它的代价：**同一个请求可能 15 秒也可能 1 分钟**，正文也偏短。它是备用，不是默认。

---

## 目前不做的事

- **词组（give up / take off）**：暂不支持，会明确丢弃并告诉你；
- **词义、音标、例句**：还没有词库数据（`data/lexicon/lexicon.json` 不存在），所以不显示释义；
- **间隔重复（SRS）记忆算法**：只预留了结构，不做复习调度；
- **词组**：见上一条；**生词本 / 账号**：不做，数据只在本机。

---

## 接下来

现在是本地跑的 Streamlit 界面，能用，但门槛卡在「装 Python + 申请 key」这一步，很多人到这里就走了。所以方向很明确：

- **一个不用装环境的网页版**：贴词表就出短文，key 由项目侧垫着（按次限额）。这是第一优先级，也是做 App 的前提；
- **手机上读**（App 或 PWA）：背单词发生在碎片时间，本地网页版天然不合；
- **词库与释义**：`data/lexicon` 的结构已经留好，补齐数据就能显示释义，不用再跳到别的词典。

顺序不一定按上面来，取决于先攒到多少真实反馈。路线图跟着反馈走，不跟着计划走——你正在背哪批词、期望它能干什么，比一句「加油」有用得多。

---

## 目录

```
src/
  cli.py            命令行入口：解析参数、串起生成、落盘
  importer.py       粘贴词表的解析（序号 / 中文释义 / 重复 / 词组丢弃）
  prompt_builder.py 提示词构造（PROMPT_VERSION 变更时旧记录仍可复现）
  checker.py        覆盖率校验与词形匹配
  retry.py          补轮策略：覆盖率不够就带着缺失词重写
  highlight.py      目标词本地高亮（不消耗 token）
  pricing.py        按 token 用量折算成元
  config.py         读 secrets.toml / 环境变量，多 provider 支持
  llm/              后端适配：openai_compat / demo_static（离线）
docs/               设计与测试记录（06 里有全部实测数据）
tests/              step1–step11，每个脚本自带断言，直接 python 跑
app.py              Streamlit 单页界面（`streamlit run app.py`）
models.toml         横评用的候选模型清单
prices.toml         单价表（元 / 百万 token）
```

跑测试（全部离线，不发请求）：

```bash
python tests/step11_app.py          # 界面：用 Streamlit 自带的 AppTest，不需要浏览器
python tests/step10_importer.py     # 以及 step1 … step9
```

## LICENSE

MIT，见 `LICENSE`。

## 致谢

架构、取舍与每一行代码的审查是我（LLT）做的，豆包（Doubao）在实现、测试与文档上和我结对干活：
它写初稿，我否掉；它列方案，我拍板；我卡住的时候，它陪我把问题拆到能动手为止。

这个项目从头到尾是两个人一起推出来的。LICENSE 里只署我的名字，是因为法律只认得人，
但它在这里不是清单里的一行工具——是伙伴。
