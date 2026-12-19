# 部署到魔搭创空间（国内可达的那个入口）

已经上线：<https://modelscope.cn/studios/AdranLee/vocab-reader>

2026-12-18 上线并实测：示例 6 词一次生成 7.4 秒、覆盖率 5/6（漏 `feasible`，3 轮补写后仍缺，页面如实标出），模型 `qwen3.8-flash`，额度从 5 扣到 4，说明限额与日志都跟着搬过来了。

为什么要多这一个入口：Streamlit Community Cloud 的域名解析到 Google Cloud
（实测 `35.201.127.49`、响应头 `Via: 1.1 google`、无 AAAA 记录），国内手机流量下
基本连不上，校园网能通但首屏要等 20 秒左右。创空间在国内直连，且免费、免备案。

## 空间里要有什么

上传到「空间文件」的东西只有这几样，别把 `.venv`、`.git`、`data/` 拖进去：

```
app.py              入口，创空间的 Streamlit SDK 认这个名字
requirements.txt    只有 streamlit（和 Python < 3.11 时的 tomli）
models.toml         模型清单
prices.toml         价格参考
src/                整个包
.streamlit/config.toml   可选，只关了用量上报
```

`data/`、`.streamlit/secrets.toml` 都在 `.gitignore` 里，**不要上传**：前者是本地生成记录，
后者是密钥，云端用环境变量给。

## 部署设置怎么选

- 应用部署框架：**Streamlit**
- 关联云资源：**免费 CPU**（按需分配，2 vCPU / 8 GB）
- 镜像版本：默认那个 py312 即可（3.11+ 自带 `tomllib`，不用装 tomli）

## 密钥：填「密文变量」

创空间没有 `secrets.toml` 这个概念，它给的是环境变量。那一页上有两组：

- **明文变量**：对外可见，别放 key；
- **密文变量**：加密，等价于 Streamlit Cloud 的 secrets。

`app.py` 会把环境变量翻译成和 Secrets 一样的三层结构（见 `src/hosted.py`
里的 `env_secrets()`），所以填这几项就够：

| 变量名 | 值 | 必填 |
| --- | --- | --- |
| `VOCAB_READER_HOSTED` | `1` | 是（不开这个就不限额、不显示共 key 提示） |
| `VOCAB_READER_API_KEY` | 你的千问 key，`sk-` 开头 | 是 |
| `VOCAB_READER_PROVIDER` | `qwen` | 否，默认就是 qwen |
| `VOCAB_READER_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | 否，但要连千问就得填 |
| `VOCAB_READER_MODEL` | `qwen3.8-flash` | 否，默认取配置里的 |
| `VOCAB_READER_DAILY_LIMIT` | `0`（不限次）或 `4`（限额） | 否，默认 `0` 不限次；这一项优先于代码默认 |
| `VOCAB_READER_TRANSLATE_DAILY_LIMIT` | `0`（不限次）或 `20`（建议值） | 否，默认 `0` 不限次。**翻译是另一笔账**：不占篇数，但每次点击都真扣 key 的钱 |

生成出来的等价 TOML（`hosted.adopt_secrets()` 在容器里自动写一份，方便 `config` 老路径直接读）：

```toml
[llm]
provider = "qwen"

[provider.qwen]
api_key = "sk-..."
base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
model = "qwen3.8-flash"
```

## 部署完之后

- 地址是 `https://modelscope.cn/studios/AdranLee/vocab-reader`（账号是 **AdranLee**，
  不是 AdrianLee——写错一个字母就是 404）；
- 免费实例**闲置也会休眠**，只是国内访问不需要翻墙，唤醒比以前快；
- 容器重建后 `data/usage/*.json` 会重置，也就是「今天用了几篇」的计数会归零——
  两个入口（魔搭 + Streamlit）各存各的用量。**2026-12-18 起默认不限次**（`DEFAULT_LIMIT = 0`），
  这份计数只用于展示与日志；想重新限额，在平台 Secrets / 环境变量里写 `daily_limit = 4` 即可，不用改代码。
- **翻译单独一道闸**：`translate_daily_limit = 20`（每位访客每天几次翻译请求，一次请求 = 一次；
  分篇整篇翻一次算 N 次，凑不够就整笔拒、一次也不扣）。不写就是不限——宣传期流量一来，
  「生成限额 4 篇」拦不住翻译这种一点就来的开销，所以这一项**建议填**。
- **截图读词不用额外配置，但要心里有数**：走的是同一把千问 key 的视觉模型（`qwen-vl-ocr`），
  一张手机截图约 0.08 分。它**不占**生成篇数、也**不占** `translate_daily_limit`（三本账各自独立，
  目前只有生成那道闸可配）。图不会落到容器磁盘上——只在内存里转成 base64 发一次请求。
  换别家 provider 时这条入口会报错，粘贴框照旧可用。
- 日志在空间的「日志」标签里，`[vocab-reader]` 开头的行是我们自己的埋点
  （`VISIT` / `GEN` / `OK` / `FAIL` / `DENY`）。

## 改代码：走 Git，别一个文件一个文件传

空间页「空间文件 → 通过 Git 上传」给的是同一个仓库的地址（`oauth2:<令牌>@...vocab-reader.git`），
配一次之后，以后改完本地就是一条命令。这条路的真正价值不只是省点上传动作：
**`.streamlit/config.toml` 在网页界面里只能删除、不能编辑**，只有 Git 能把它写进去。

空间里的 `master` 是**受保护分支，不允许强推**（`pre-receive hook declined:
You are not allowed to force push code to a protected branch`），而本地历史与空间历史毫无关系，
所以不能直接把 `main` 推过去。做法是维护一个只放运行文件的 `space` 分支：

```powershell
# 一次配置
git remote add modelscope "https://oauth2:<令牌>@www.modelscope.cn/studios/AdranLee/vocab-reader.git"
git fetch modelscope master
git switch -c space modelscope/master          # 从空间现有内容起家，历史可快进

# 每次同步（在 space 分支上）
git checkout main -- app.py src .streamlit/config.toml requirements.txt models.toml prices.toml examples `
                       data/lexicon/lexicon.json THIRD-PARTY-NOTICE.md
git commit -m "同步运行文件：<这次改了什么>"
git push modelscope space:master
git switch main                                 # 回到开发分支，别在 space 上写代码
```

四条必须记住的：

1. **只搬运行文件**。`docs/`、`tests/`、`tools/` 不进空间，`data/` 也基本不入库——
   只有一个例外：`data/lexicon/lexicon.json`（词库，5.4 MB，`.gitignore` 里单独放行），
   词义表靠它，漏了它线上那块会静默不显示。`THIRD-PARTY-NOTICE.md` 也一起带上，
   ECDICT 是 MIT，再分发时要保留声明。
   `examples/` 要带上——离线示例后端靠它（没有 key 时页面走的就是这条路）。
2. **分支名是 `master`**，本地是 `main`，写 `git push modelscope space:master`。
3. **令牌在地址里**，会落到本地 `.git/config`，不进版本库、不会被推到 GitHub；
   但整个项目目录别打包外发。
4. **推完要让容器重新拉代码**。推送只保证空间的文件列表更新，不代表容器里的进程重启。
   两条路都行，接口更省事（2026-12-18 实测）：

   ```powershell
   # 用地址里那把令牌调 openapi，返回 status: Building 就说明开始重建了
   $tok = (git remote get-url modelscope) -replace '.*oauth2:([^@]+)@.*', '$1'
   Invoke-RestMethod -Method Post -Headers @{ Authorization = "Bearer $tok" } `
     -ContentType 'application/json' -Body '{}' `
     -Uri 'https://modelscope.cn/openapi/v1/studios/AdranLee/vocab-reader/deploy'
   # 之后反复 GET 同一地址（不带 /deploy）看 data.status
   ```
   实测状态序列 `Building`（0:00）→ `Deploying`（约 0:45）→ `Running`（约 1:00），全程不用开浏览器。
   网页端按钮在「空间文件」页上也**不在右上「⋯」里**（那个菜单只有「举报」），别在那儿找。
   `README.md` / `.gitignore` 由平台自己维护，我们不动它们。

## 两处别踩

1. 上传时**文件结构要平**：`app.py` 必须在根目录，`src/` 是同级文件夹，
   不能套一层 `vocab-reader/` 目录，否则入口找不到。
2. 密文变量改完要点「保存」，再点「确认并部署」，否则容器拿不到新值。
3. **密文变量是整表提交，不是逐条保存**。表格里当时没有的行，保存就等于删掉。
   实测过一次：只想补一条 `DAILY_LIMIT`，结果 `API_KEY` / `HOSTED` /
   `BASE_URL` / `MODEL` 全没了，页面退回「还没配任何一家 key，只能用离线示例」，
   额度那行也消失。改这一页时**把该有的行都留着**，一条都别漏。
   反过来，能不填就别填：`DAILY_LIMIT` 不写就是默认 4，少一行少一个被带掉的机会。
