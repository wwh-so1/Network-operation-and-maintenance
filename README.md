# 网络运维工具手册——智能网络故障诊断系统

面向企业组网与日常运维场景的故障诊断工具与配套手册。内置 15 个故障分类、68 个结构化案例，用户输入口语化的故障现象，系统基于 TF-IDF 文本向量化与模糊匹配按综合相似度推荐「可能原因—排查思路—解决方案」，并联动《企业组网案例故障排除手册》。

## 功能特性

- 故障智能诊断：支持自然语言与口语化描述（Wi-Fi、上不了网、加不了域、获取不到 IP 等），综合 TF-IDF、模糊匹配与关键词加权排序；
- 厂商设备配置建议：内置华为 VRP、H3C Comware、锐捷 RGOS、思科 IOS/NX-OS/ASA 与深信服 AF/AC/AD/aTrust 的结构化排障知识；按用户描述和故障分类展示只读检查、配置核对点、判定证据与变更边界；
- 故障综合研判：故障诊断页可调用当前模型，基于故障描述和前 3 条本地候选，流式生成初步研判、案例证据、待补信息、验证顺序及变更风险，结果支持引用核验、证据一致性检查与 Markdown 下载；
- 只读现场证据：故障诊断页可加载最多 3 份配置片段、接口状态或日志，自动脱敏口令、密钥、令牌和 SNMP 团体字，按故障相关性裁剪后发送模型；证据中的变更命令只作分析资料，不会自动执行；
- 动态分支排障向导：正常、异常和无法验证分别进入后续检查、聚焦处置或补充验证分支；支持回退、提前结束、未决疑点记录和分支证据报告；
- 运维控制台：把本地故障诊断与大模型对话融合为单一智能诊断工作区，每轮先匹配前 3 条本地案例，再由模型综合研判；模型、额度或网络不可用时自动降级为本地结果，并可在同一对话中查看证据、快捷追问和进入完整诊断；
- 检索增强问答：大模型回答前自动检索最多 3 条相关案例，支持快速定位、标准分析、深入排障和变更方案四种回答协议；回答先给出明确判断结果与置信程度，再列首选方向、需要同步排除的竞争假设、具体原因、建议动作和处置方向，并标注知识库案例、厂商资料、一般性建议或待验证假设来源；对话框可上传最多 3 张故障截图，图片问题优先路由到独立视觉模型，模型可用时提供继续深入、验证命令和风险检查快捷追问；
- 模型调用保护：密钥仅在服务端读取且不能跨来源沿用，远程地址默认强制 HTTPS，账号每小时调用额度可配置，调用日志不记录对话正文和密钥；
- 服务端安全状态：调用额度、连接测试冷却和登录失败锁定使用 SQLite 持久化；支持受信反向代理传入身份与管理员角色；
- 回答质量闭环：显示案例引用核验结果，支持“有帮助／未解决”反馈；反馈不保存问题和回答正文；
- 会话内历史诊断：点击“新建诊断”时先将当前对话归档，最多保留 20 个历史会话并支持一键恢复、单条删除和确认后清空全部；历史仅保存在当前浏览器会话，不下发到状态数据库，切换模型或知识库后自动清空，避免旧上下文串入新服务；
- 回答导出：每条助手回答可下载为 Markdown，文件包含原始问题、回答模型与方式、回答正文、参考案例、引用核验和生成耗时，便于值班记录与离线复盘；
- 现场验证回流：可将首要候选记录为“确认、排除、未决”并填写脱敏备注，管理员按案例查看确认率和待复审列表；
- 知识库运营：管理员可显式保存去重版本、下载和载入，并发布或回滚唯一的服务端默认版本；新会话自动生效，操作审计记录关键配置与版本动作；
- 按需页面渲染：仅执行当前选中的功能页面；有管理权限时增加“管理”页，切换页面时不重复绘制隐藏页图表；
- 回到网页顶部：所有页面右下角提供固定入口，点击平滑返回页面顶部，窄屏下自动收起文字；
- ChatGPT／Codex 风格 AI 工作区：控制台采用居中欢迎标题与底部一体化圆角输入卡；输入卡内集成添加截图、回答方式、对话模型与圆形发送按钮。输入内容或添加截图后发送按钮会从灰色切换为深色可用状态。辅助侧栏默认收起，知识库指标与图表下移为概览；生成回答后自动定位到新消息开头，避免停留在长回答末尾。手机端自动改为两列导航、单列输入区与完整操作按钮；
- 任务导向诊断页：输入框之后直接显示“开始诊断”，示例问题和相似度等高级设置按需展开；本地候选排序优先展示，之后才是模型研判、现场验证、厂商建议和排障向导，未配置模型时不再用不可用的大卡片占用结果首屏；
- 查找优先的知识库：分类、严重程度和关键词筛选位于首屏，使用明确的“应用筛选”和“重置筛选”操作；案例结果紧跟筛选区，分类分布与重点统计收进页面底部可选概览，手机端按单列排列；
- 独立管理中心：有管理权限的账号会看到单独的“管理”页面，并按权限展示 API 调用方、反馈与审计、模型与评测、知识运营与状态标签；知识版本审核发布、取消默认发布和 API 调用方吊销均要求在说明影响范围后显式确认。普通使用说明不再混入管理员工具，普通账号看不到管理入口；
- 无障碍操作反馈：仅显示图标的发送与截图入口仍保留“发送”“添加故障截图”等屏幕阅读器名称；任务页不重复展示宣传头图，并继续满足键盘焦点、手机重排和减少动态效果要求；
- 结构化知识库：JSON 为主数据、CSV 为等价导出，每条案例包含故障现象、常见描述、可能原因、排查思路、解决方案、相关命令、严重程度、频率与标签；
- 配套排障手册：与知识库同源自动生成，按 15 个分类组织，含排障方法论、命令速查与术语表；
- Streamlit 中文界面：运维控制台、故障诊断、知识库浏览、使用说明四个公共页面，以及仅授权账号可见的“管理”页；支持示例一键填充、参数调节、资料下载与自定义知识库上传；
- Windows 一键启动：双击 `启动控制台.bat` 自动检测 Python、创建虚拟环境并安装依赖，随后启动控制台并自动打开浏览器；
- 质量保障：知识库构建校验、26 项诊断回归测试、模型适配层测试、AppTest 界面与本地模拟对话测试。
- 自动化门禁：持续集成额外执行静态检查，拦截语法错误和未定义名称；依赖安全审计在依赖清单变化时自动触发。
- 容器与构建：提供健康检查镜像、Compose 持久化部署、精确依赖锁定和云端镜像构建任务。

## 下载与克隆

- [下载 main 分支源码压缩包](https://github.com/wwh-so1/Network-operation-and-maintenance/archive/refs/heads/main.zip)
- [打开 GitHub 仓库](https://github.com/wwh-so1/Network-operation-and-maintenance)
- [查看版本发布](https://github.com/wwh-so1/Network-operation-and-maintenance/releases)
- 克隆地址：`https://github.com/wwh-so1/Network-operation-and-maintenance.git`

```bash
git clone https://github.com/wwh-so1/Network-operation-and-maintenance.git
```

控制台侧边栏也提供“下载 main 分支压缩包”和仓库入口；上传自定义知识库后，可直接下载
当前会话正在使用的 JSON，同时保留内置 JSON、CSV 和排障手册下载。

## 快速开始

环境要求：Python 3.11 及以上。Windows 用户推荐直接双击项目根目录的 `启动控制台.bat`；Linux 和 macOS 可运行 `./scripts/start_console.sh`。启动器会按 Python 版本创建 `.venv-311`、`.venv-312` 等隔离环境并选择兼容的锁定文件。

```bash
cd D:\项目\运维手册项目\运维手册
python scripts/start_console.py
```

浏览器默认打开 http://localhost:8501 。如需更换端口：

```bash
python scripts/start_console.py --port 8502
```

### 依赖锁定与安全审计

`requirements.txt` 只声明直接依赖及最低版本。Python 3.12 及以上使用 `requirements.lock`，Python 3.11 使用 `requirements-py311.lock`；两份锁定文件的 Streamlit 界面版本保持一致，仅对不支持 Python 3.11 的 `numpy`、`scikit-learn`、`scipy` 选择兼容版本。`dependency_policy.py` 会检查所有直接依赖在两份锁定文件中均已锁定、
锁定文件不存在重复或范围版本、Dockerfile 使用锁定文件；对应测试为
`scripts/test_dependency_policy.py`。

仓库启用两层自动维护：

- Dependabot 每周检查 Python 依赖与 GitHub Actions，按组创建升级 Pull Request。
- “依赖安全审计”工作流每周运行依赖策略测试，并使用 `pip-audit` 检查锁定依赖和测试工具依赖的已知漏洞，
  也可在 GitHub Actions 页面手动触发。

涉及网络、证书、图片处理或数据库驱动的升级仍应通过全部 22 个测试脚本、Chromium 浏览器
测试和容器构建后再合并。

持续集成使用 `coverage.py` 汇总各测试脚本导入的业务模块覆盖率，并以分支覆盖率 75% 作为
最低门槛。覆盖范围排除 `legacy/`、`scripts/` 和虚拟环境，避免测试代码本身抬高数字；模型
协议、状态存储、接口和安全配置的新增逻辑应同时补充成功、拒绝和异常回退测试。本地需要
检查覆盖率时执行：

```powershell
python -m pip install -r requirements-dev.txt
python -m coverage erase
python scripts/test_all.py --coverage
python -m coverage combine
python -m coverage report
```

主题配置同时把服务默认绑定到 `127.0.0.1`，只有本机能访问。若确需让局域网设备访问，
应显式增加 `--server.address 0.0.0.0` 并设置 `CONSOLE_ACCESS_PASSWORD`。非本机监听且未设置
口令时，业务页面会拒绝显示；已验证会话可退出访问。远程模式下，普通访问用户不能修改模型
接口；还需要独立设置 `CONSOLE_ADMIN_PASSWORD` 并在侧边栏验证后，才可解锁模型配置。该保护
只覆盖控制台入口，正式多人部署仍应由反向代理提供独立账号、集中限流和审计。

代理身份模式支持细粒度角色组：`model-admin` 管理模型配置，`knowledge-editor` 编辑和提交知识版本，`knowledge-reviewer` 审核发布，`api-admin` 创建和吊销独立 API 调用方，`auditor` 查看审计与质量指标，`platform-admin` 管理状态数据库；`admin` 拥有全部权限。权限只从受信代理写入的身份组头读取。

一键启动脚本已自动统一命令行窗口与 Python 输出编码；手动运行时如出现中文乱码，可先执行 `set PYTHONUTF8=1`，或在 PowerShell 7 / Windows Terminal 中运行。

### 配置大模型助手

助手内置常用模型服务商预设，并实现三种原生协议：OpenAI Chat Completions（同时兼容
DeepSeek、通义千问、智谱、Kimi、硅基流动、Ollama 和自定义网关）、Anthropic Messages
与 Google Gemini。推荐用环境变量配置，在启动控制台的同一个 PowerShell 窗口中执行：

```powershell
$env:LLM_PROVIDER = "deepseek"
$env:LLM_MODEL = "deepseek-chat"
$env:LLM_API_KEY = "服务端密钥"
.\启动控制台.bat
```

`LLM_PROVIDER` 可设为下表的值；省略时仍使用 `openai-compatible`，保持对旧配置的兼容。
选择已知服务商后可以省略 `LLM_API_URL`，系统会使用对应的默认接口地址：

| `LLM_PROVIDER` | 服务商 | 协议 | 默认认证 | 默认接口地址 |
| --- | --- | --- | --- | --- |
| `openai-compatible` | 自定义兼容接口 | OpenAI Chat | Bearer | 需自行填写 |
| `openai` | OpenAI | OpenAI Chat | Bearer | `https://api.openai.com/v1/chat/completions` |
| `deepseek` | DeepSeek | OpenAI Chat | Bearer | `https://api.deepseek.com/chat/completions` |
| `qwen` | 阿里云通义千问 | OpenAI Chat | Bearer | `https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions` |
| `zhipu` | 智谱 GLM | OpenAI Chat | Bearer | `https://open.bigmodel.cn/api/paas/v4/chat/completions` |
| `moonshot` | Moonshot Kimi | OpenAI Chat | Bearer | `https://api.moonshot.cn/v1/chat/completions` |
| `siliconflow` | 硅基流动 | OpenAI Chat | Bearer | `https://api.siliconflow.cn/v1/chat/completions` |
| `anthropic` | Anthropic Claude | Messages | `x-api-key` | `https://api.anthropic.com/v1/messages` |
| `google` | Google Gemini | Generate Content | `x-goog-api-key` | `https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse` |
| `ollama` | 本机 Ollama | OpenAI Chat | 可留空 | `http://127.0.0.1:11434/v1/chat/completions` |

网页的“模型服务商”下拉框会同步填入默认地址、认证方式和常用模型，并提供“自定义模型名称”，
因此模型版本变更时无需改代码。列表中的模型名只是常用预设，具体可用性、账号权限与计费以
各供应商控制台为准。Anthropic 与 Gemini 使用各自原生请求、流式响应和令牌统计，不是把
它们伪装成 OpenAI 兼容接口；OpenAI 风格的服务则可在地址以 `/v1` 等版本号结尾时自动补全
`/chat/completions`。

也可以把配置写入项目内已被 Git 忽略的 `.streamlit/secrets.toml`，然后正常启动：

```toml
[llm]
provider = "qwen"
model = "qwen-plus"
api_key = "服务端密钥"
```

`api_url` 可省略并使用所选服务商的默认地址；使用自定义网关时再填写。环境变量优先于密钥
文件。连接无需密钥的本机兼容服务时可省略 `LLM_API_KEY`；不要把密钥
写入 `app.py`、提交到版本库或发送给别人。修改配置后需重启控制台，侧边栏会显示配置状态。
不要把密钥放在查询参数中，也不要在没有访问控制和调用配额的情况下把本机控制台开放到局域网或公网。

也可以不修改启动环境，直接在控制台侧边栏展开「模型接口设置」，选择服务商并填写接口
地址、模型名称和 API 密钥。点击「保存并测试文字」或「保存并测试图像」会用极小的对应请求验证
主模型或视觉模型连通性；接口地址可填写完整 `/chat/completions`，也可只填写以 `/v1`
等版本号结尾的基地址，系统会自动补全。`LLM_AUTH_MODE` 留空时采用服务商预设，也可显式设为
`bearer` 或 `api-key`；配置只保存在当前服务端
会话，重启后失效。密码控件在提交回调中立即清空，密钥只保留在受访问控制的会话内存中，
不会回显。同一服务来源更换模型名称时，密钥可以留空继续使用；协议、域名或端口变化后必须
重新输入新密钥，或明确勾选“无需密钥”，防止原密钥被带到其他服务。点击「恢复服务端模型
设置」可撤销会话覆盖。
控制台输入卡右下角还提供「配置模型／模型接口」快速入口，无需展开侧边栏即可选择常用服务商、
从常用模型下拉框选择模型、填写 API 密钥，并执行“保存并启用”或“保存并测试”。接口地址
留空时自动使用所选服务商的推荐默认值，自定义模型与接口地址按需展开；连接测试同样受调用
额度、测试冷却和令牌预算保护。选择“自定义 OpenAI 兼容接口”时，模型名称和接口地址会作为
必填项先展示，缺少任一项时在面板顶部明确提示并且不会保存不完整配置；无认证私有网关可以
留空密钥。密钥在提交时立即从输入框清除。没有模型管理权限的普通访问
用户不会看到该入口。
对话区的“对话模型”下拉框列出当前模型与所选服务商的常用模型，也可以先在模型设置中填写
任意自定义模型名。切换对话模型会清空旧对话，防止不同模型的上下文串用；后续文字请求使用
当前所选模型。上传图片时仍优先使用单独配置的视觉模型，未配置视觉模型时才使用对话模型。

### 厂商设备配置知识包

项目在 `data/vendor_device_profiles.json` 中维护五家主流厂商的结构化配置知识，覆盖
VLAN/Trunk、生成树、ARP/MAC、DHCP、路由与出口、无线、防火墙与 VPN、链路质量以及设备
高可用。它不是把网络设备配置直接交给模型自由生成，而是先按故障分类选择场景，再按问题中
出现的“华为、H3C、锐捷、思科、深信服”及常见英文别名匹配厂商。用户未写品牌时，还会
根据 `S5735`、`S5560`、`RG-S`、`C9300`、`AF-2000` 等具有区分度的型号系列推断厂商；
明确品牌始终优先，避免通用型号字符覆盖用户已说明的品牌：

- 完整故障诊断页在候选结果上方显示匹配厂商的配置核对点、只读检查、正常判定证据、备份方式和变更边界；未说明厂商时可用页签查看五家厂商，但不自动猜测设备型号。
- 运维控制台的本地降级结果会直接加入厂商配置建议；模型可用时，同一配置档的厂商资料只注入一次，随后前三条候选共享这份受限上下文，避免重复资料占用令牌和挤压案例证据，并要求模型只引用该厂商资料中的专用命令。
- 同一故障主题的追问会沿用首轮厂商与排障主题。服务器、业务系统和办公终端案例不会强行附加网络设备命令。
- 资料只包含排障、核验与变更前检查，不会自动登录设备或执行命令。每条厂商资料提供官方支持与版本核验入口，模型上下文和界面把检查项明确标记为“只读核验”。不同型号、软件版本和许可可能使用不同语法，实际操作前应核对设备版本说明并完成配置备份与变更审批。

配置知识包由 `vendor_knowledge.py` 校验和检索。它是可审计的结构化检索增强，不是在线抓取
厂商文档或对基础模型进行微调；升级知识包时应更新版本、执行
`scripts/test_vendor_knowledge.py`，并核对具体命令在目标型号与版本上的可用性。
可选的 `LLM_TIMEOUT_SECONDS`（5～300，默认 60）、`LLM_MAX_TOKENS`（64～4096，默认
900）、`LLM_TEMPERATURE`（0～2，默认 0.2）和 `LLM_MAX_REQUESTS_PER_HOUR`
（0～10000，默认 20，0 表示不限制）分别控制单次请求超时、回复长度、随机性和账号每小时
调用额度。额度、连接测试冷却与登录失败锁定保存在 `.state/console.sqlite3`，不会因新开
浏览器会话而重置；可通过 `CONSOLE_STATE_DB` 指定数据库路径。口令失败按客户端来源隔离，
单一来源连续失败 5 次锁定 60 秒，不会连带锁住其他来源；跨来源全局兜底阈值为 50 次。
`LLM_MAX_INPUT_CHARS`（3000～200000，默认 12000）控制发送给模型的系统提示、案例、历史和
当前问题的总字符预算；`LLM_MAX_RETRIES`（0～5，默认 2）控制首个流式片段到达前，对
`408/425/429/5xx` 和临时连接故障的最大重试次数；`LLM_TOTAL_TIMEOUT_SECONDS`
（10～900，默认 120）限制包含重试与等待在内的整次逻辑调用。每次逻辑调用生成一个幂等键，
所有底层重试复用同一键。`Retry-After` 超过 10 秒或超出剩余总时限时不自动重试。
连接测试同样计入调用额度，并限制每个账号每分钟最多测试一次。
可选的 `LLM_DAILY_TOKEN_LIMIT` 为每个账号设置滚动 24 小时输入与输出令牌总预算，默认 0
表示不限制；达到预算后停止新的付费模型调用，本地诊断仍可使用。最近 24 小时用量、预算余量
按账号持久化显示。`LLM_INPUT_COST_PER_MILLION`、`LLM_OUTPUT_COST_PER_MILLION` 和
`LLM_COST_CURRENCY`（默认 `CNY`）仅用于按当前配置单价估算费用，不代表供应商账单；也可在
网页模型设置的“24 小时令牌预算与费用估算”中填写。主模型、视觉模型和连接测试共用预算。
供应商返回真实 `usage` 时优先使用真实值；未返回时按中文近一字一令牌、英文约四字符一
令牌、每张图片 768 令牌保守估算，避免兼容服务绕过预算。令牌在调用完成后入账，因此同一
账号极端并发时最后一次在途调用仍可能使实际用量略微超过预算；后续调用会立即被阻止。
可选的 `LLM_FALLBACK_MODELS` 使用逗号分隔备用模型名称；备用模型必须与主模型属于同一
服务商、协议和接口地址。主模型在首个流式片段前失败时按顺序切换，已输出部分正文后不会
降级或拼接其他模型回答。界面和调用指标会记录最终模型、累计尝试次数与是否发生降级。
非本机模型地址默认必须使用 HTTPS；只有可信隔离内网确需明文连接时，才显式设置
`LLM_ALLOW_INSECURE_HTTP=true`。模型调用日志包含耗时、字符数、状态和供应商请求编号，
可选记录供应商返回的令牌用量，不记录问题、回答、检索资料或认证头。
面向多租户或受控内网部署时，可进一步设置 `LLM_ALLOWED_HOSTS`，用逗号分隔精确主机名或
`*.example.com` 通配域名；设置 `LLM_ALLOWED_CIDRS` 后，目标主机解析出的全部地址都必须
位于所列网段。`LLM_BLOCK_PRIVATE_ADDRESSES=true` 会拒绝私有、回环、链路本地和保留地址，
确需访问内部网关时应显式把对应网段加入 `LLM_ALLOWED_CIDRS`。这三项默认保持兼容行为，
生产环境建议至少配置主机白名单；策略在每次建立模型连接前执行，DNS 解析失败或任一地址
越界都会停止调用，不进行自动重试。
如果同一接口下文本模型和视觉模型名称不同，可设置可选的 `LLM_VISION_MODEL`，或在侧边栏
“图像识别模型”中填写；只发送图片时优先使用该模型，并自动追加“图中可见证据、图片推断、
现场确认”三层次约束。普通文字对话继续使用 `LLM_MODEL`。

可选的混合语义检索使用兼容 `/embeddings` 协议的服务，设置
`LLM_EMBEDDING_URL`、`LLM_EMBEDDING_MODEL`，密钥可用 `LLM_EMBEDDING_API_KEY`
（留空时沿用 `LLM_API_KEY`）。`LLM_EMBEDDING_WEIGHT` 默认 0.3，允许 0.05～0.8；
`LLM_EMBEDDING_TIMEOUT_SECONDS` 默认 30。未配置时完全使用本地算法；配置后首次查询会批量
索引当前案例，语义分数与本地分数加权融合。远程地址同样要求 HTTPS，服务失败、返回异常或
向量数量不一致时自动回退原诊断结果，不阻断排障。调用 Embeddings 时拒绝 HTTP 重定向，
避免 Bearer 密钥被转发到其他来源；配置对象的文本表示也不会包含密钥。Embeddings 同样
复用 `LLM_ALLOWED_HOSTS`、`LLM_ALLOWED_CIDRS` 和 `LLM_BLOCK_PRIVATE_ADDRESSES`
出口策略，策略拒绝时直接回退本地检索。

助手只使用 Python 标准库向模型服务发起服务端请求，不向页面下发密钥。每次提问会发送当前
问题、最近 8 条成功对话和诊断引擎检索出的最多 3 条相关案例，全部内容还会按配置的总输入
字符预算自动裁剪，不再依赖固定案例数保证上下文大小。
故障截图支持 PNG、JPEG 和 WebP，单张原始文件不超过 6 MB、最多 3 张。服务端会校验真实
图片格式，将最长边压缩到 2048 像素并重新编码，移除 EXIF、GPS 和原始文件元数据后再发送。
模型就绪时，输入卡下方会显示当前服务主机和数据外发提示，明确问题、检索依据、脱敏文本和
截图会发送到该服务。元数据清理不等同于画面脱敏，截图中仍可能包含客户名称、地址或凭据，
提交前应由操作者检查。
完整图片只随当前问题发送，聊天历史只保留小型预览，后续追问不会重复发送旧图片。仅上传
图片不填写问题时，会自动附带默认故障识别提示词；所选模型需要支持图片理解。
融合诊断会把本地前三名的排序、综合相似度、命中术语和总体检索置信度一并交给模型。
最高相似度低于 0.28 时，模型会被明确要求先补充故障范围、报错原文和设备信息，避免在弱匹配
结果上过度推断；同一诊断主题的快捷追问会沿用首轮本地证据，不发生候选无故漂移。
模型回复通过标准 SSE 事件帧逐段显示，能够合并同一事件的多行 `data:` 字段并忽略心跳注释；
兼容服务忽略流式参数并直接返回 JSON。模型服务不可用、
认证失败或返回格式异常时，控制台显示错误并保留下一条可重试的问题，不影响原有本地诊断。
已经输出部分回复后不会自动重试，避免重复内容和重复计费。更换接口地址或模型名称时会清空
旧对话，避免把原服务商上下文发送给新服务商；切换自定义知识库也会清除旧诊断结果和引用。

模型回答下方提供“有帮助”和“未解决”反馈。系统只保存评价、检索案例编号、模型名称和
时间，不保存问题与回答正文。回答中显式出现的案例编号会与本轮检索结果核对，界面会显示
引用有效或异常情况。系统还会检查带引用的实质结论与对应案例是否有足够证据重合；证据偏弱时显示警告，但不会把启发式检查当作事实裁决。管理员报表还可按引用案例查看有帮助占比，优先发现需要补充或修正的知识条目。

“有帮助／未解决”反馈仍不保存问答正文。模型回答另提供“加入评测集”入口：用户必须确认
内容已脱敏并主动点击保存，才会将问题、回答、引用和模型写入服务端评测样本库，管理员可
导出。仓库提供固定检索评测集和离线比较脚本：

```powershell
python scripts/build_evaluation_dataset.py
python scripts/evaluate_retrieval.py --dataset evaluation/diagnosis_benchmark.jsonl --top-k 3
```

脚本生成覆盖全部内置案例、标题、现象和常见描述的 282 条离线基准，并比较 TF-IDF、关键词、TF-IDF 加关键词和完整混合评分，输出 Top1、TopK、平均倒数排名（MRR）及固定随机种子的 95% bootstrap 置信区间。当前完整混合评分在覆盖基准上 Top1 为 98.58%、Top3 为 98.94%。该基准用于防止检索退化，不等同于独立用户样本。

论文实验所需工具位于 `docs/研究方法与实验方案.md`：

- `evaluation/expert_queries_template.csv`、`scripts/import_expert_queries.py` 和 `scripts/evaluate_expert_queries.py` 用于专家独立标注、平均 Jaccard 一致性、多数票共识和按难度评测；
- `evaluation/user_study_template.csv` 和 `scripts/analyze_user_study.py` 用于汇总完成率、正确率、危险命令率、完成时间、SUS 分数、配对胜负、精确 McNemar 检验、Wilcoxon 符号秩检验和配对秩二列效应量；
- 证据一致性结果增加断言级最强证据匹配、0～1 得分和 strong、medium、weak、none 强度；`scripts/evaluate_grounding_calibration.py` 可扫描阈值并输出精确率、召回率和 F1。
- `scripts/export_vendor_commands.py` 导出厂商命令风险、执行方式、版本范围和官方入口；`scripts/check_pilot_readiness.py` 检查专家标注与用户实验是否达到论文分析门槛。

比较多个真实模型时，必须显式确认接口费用：

```powershell
python scripts/evaluate_models.py --models "model-a,model-b" --confirm-api-cost --include-answers
```

脚本输出成功率、平均耗时、预期案例提及率、引用有效率、证据支撑率和令牌用量，结果写入 `evaluation/model_report.json`；未添加 `--confirm-api-cost` 时拒绝调用收费接口。只有显式添加 `--include-answers` 才会把回答正文写入本地报告，该报告可能包含内部业务信息，需要按敏感资料保管。

管理员模型指标页可按 `MODEL_METRICS_MIN_SUCCESS_RATE`（默认 `0.9`）和 `MODEL_METRICS_SLOW_MS`（默认 `30000`）显示成功率与慢请求告警；配置当前输入、输出百万令牌单价后，还会显示基于当前单价的估算费用。

`scripts/evaluate_models.py` 添加 `--include-answers` 后会在报告中保留已生成回答，并同时记录检索案例编号。需要进一步判断语义依据时，可显式确认费用后使用独立评审模型：

```powershell
python scripts/evaluate_grounding.py --report evaluation/model_report.json --model "judge-model" --confirm-api-cost
```

评审提示要求模型只返回受支持、部分支持、不支持及未支持断言，结果写入 `evaluation/grounding_report.json`。这是可选的人工质量分析工具，不会在普通诊断中自动增加第二次模型调用。

对抗性改写基准位于 `evaluation/adversarial_cases.jsonl`，包含 30 条不使用案例原标题的口语化描述。当前本地模糊检索基线为 Top1 93.33%、Top3 100%，应作为后续提示词和检索调整的回归门槛。

多轮追问基准位于 `evaluation/followup_cases.jsonl`，覆盖 15 组“上一轮故障主题 + 继续、下一步、风险是什么、详细说说”等追问。当前 Top1 为 93.33%、Top3 为 100%，可通过 `python scripts/evaluate_followups.py` 复核。

无答案与弱问题基准位于 `evaluation/no_answer_cases.jsonl`，包含 20 条概念咨询、采购、非网络故障、信息不足和域外问题。系统增加诊断意图门控后，当前误返回率为 0%；门控同时检查故障症状信号，“VLAN 不通是什么原因”这类真实故障问句不会被概念规则误拦截。可通过 `python scripts/evaluate_no_answer.py` 复核。

管理员可在侧边栏「知识库版本」中把当前自定义知识库显式保存为版本。系统不会自动收集
上传文件；只有点击保存后才写入服务端 SQLite。相同正文按 SHA-256 摘要去重，可更新名称与
说明。版本库支持下载 JSON、载入当前会话和返回内置知识库。管理员可将某个版本发布为唯一
的服务端默认版本，未上传文件且未指定版本的新会话会自动使用它，可随时取消发布或发布另一
版本完成回滚。用户上传和当前会话显式选择的版本优先于服务端默认；管理员也可以只在当前
会话覆盖为内置知识库，而不会改变全局发布状态。载入或切换版本会清理旧诊断与对话上下文。
新保存的版本先处于草稿，提交后进入待审核，审核通过才发布；审核人可以填写说明并退回
修改。模型配置修改、恢复，知识库版本保存、载入、提交、审核、发布和取消都会写入审计，摘要
不包含密钥和问答正文。

管理员还可在“管理”页的「知识运营与状态」中直接新增、修改或从新草稿中停用单个案例。
保存前会执行完整知识库校验，修改只生成草稿并在当前会话预览，不会直接覆盖已发布版本；
版本下载区会显示“当前知识库 → 所选版本”的新增、停用、修改数量和具体字段差异。

反向代理集中认证时，可设置 `CONSOLE_AUTH_MODE=proxy`，让 Streamlit 保持监听
`127.0.0.1`，由受信代理传入 `X-Auth-Request-User` 和 `X-Auth-Request-Groups`。角色组中
包含 `admin` 的用户可修改模型设置，其他已验证用户可以诊断和调用模型。代理必须覆盖而不能
透传客户端自行提供的同名请求头；具体代理配置取决于所选单点登录服务。容器私有网络中，
如果 Streamlit 只能由同网络受信代理访问，可额外设置 `CONSOLE_PROXY_TRUST_NETWORK=true`
允许非回环监听；不得在端口直接暴露给用户时启用该选项。

## 一键启动（Windows）

Windows 10/11 用户可直接双击项目根目录的 `启动控制台.bat`，无需手动安装依赖：

1. 首次运行：自动检测 Python（要求 3.11 及以上；未安装或版本过低时给出中文安装指引并暂停窗口），在项目目录创建带版本号的 `.venv-311` 或 `.venv-312` 虚拟环境，并安装对应的 `requirements-py311.lock` 或 `requirements.lock`；
2. 后续运行：检测到依赖完整且对应锁定文件未变化时跳过安装，直接启动；
3. 自定义端口：在命令行执行 `启动控制台.bat 8602`（默认使用 8501）；
4. 停止服务：关闭控制台窗口或按 `Ctrl+C`；
5. 异常处理：启动失败或异常退出时窗口自动暂停，保留错误信息便于排查；依赖安装失败时按提示设置国内镜像后重试。

实现说明：`.bat` 仅作为 ASCII 启动壳调用 PowerShell（cmd 无法可靠解析含中文的 UTF-8 批处理文件），全部中文提示与启动逻辑位于 `scripts/start_console.ps1`，由启动壳先执行 `chcp 65001` 统一控制台编码，脚本文件以 UTF-8（带 BOM）保存。启动壳依赖 Windows 自带的 PowerShell 5.1（Windows 10/11 默认包含），无需额外安装。

需要强制重装依赖时，删除对应的 `.venv-311` 或 `.venv-312` 目录后重新双击即可；锁定文件变化时，脚本会通过哈希比对自动补装。Linux 和 macOS 使用同一 Python 启动逻辑，可执行 `PYTHON_BIN=python3.11 ./scripts/start_console.sh --port 8501`。

## 容器部署

仓库提供 `Dockerfile`、锁定依赖 `requirements.lock` 和 `compose.yaml`。容器默认仅映射到
宿主机 `127.0.0.1:8501`，状态数据库挂载在持久化卷 `console_state`。启动前设置两个不同口令：

```powershell
$env:CONSOLE_ACCESS_PASSWORD = "普通访问口令"
$env:CONSOLE_ADMIN_PASSWORD = "模型配置管理员口令"
docker compose up --build -d
```

也可以把 Compose 变量写入项目根目录 `.env`。`.env`、`.env.*` 以及常见私钥扩展名已同时
加入 Git 与 Docker 忽略规则，不会因误提交或构建镜像而带入仓库；仍应限制本机文件权限并
使用独立的高强度凭据。

模型地址、名称和密钥可按需设置同名 `LLM_*` 环境变量；未设置时可启动后在网页中配置。
关闭命令为 `docker compose down`，默认保留状态卷。需要多人集中认证时，应让受信反向代理
负责单点登录，并按上一节设置 `CONSOLE_AUTH_MODE=proxy`；不要把容器端口直接暴露到公网。

`compose.auth.yaml` 提供独立的企业身份接入示例：控制台只在内部网络监听，Nginx 网关通过
OAuth2 Proxy 向 OIDC 身份提供商验证用户，并将用户名和角色组作为受信头传入应用。配置
`OIDC_ISSUER_URL`、`OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET` 和至少 32 字节的
`OAUTH2_COOKIE_SECRET` 后，还必须设置 `OAUTH2_EMAIL_DOMAIN` 限制允许登录的邮箱域，再用
`docker compose -f compose.auth.yaml config` 检查配置。示例只监听宿主机回环地址，正式
开放前必须在前面配置 HTTPS。Cookie 默认使用安全模式和 `SameSite=Lax`；只有本机纯 HTTP
调试时才应显式设置 `OAUTH2_COOKIE_SECURE=false`。

管理员可以在“管理”页生成状态数据库一致性备份、查看版本和记录占用，以及查看最近
30 天模型调用的成功率、平均耗时、平均尝试次数和令牌统计。命令行工具支持：

```powershell
python scripts/manage_state.py backup --output console-backup.sqlite3
python scripts/manage_state.py stats
python scripts/manage_state.py prune --audit-days 365 --feedback-days 365 --model-usage-days 90 --keep-unpublished 50
```

清理命令不会删除已发布知识库版本；备份包含 API 密钥摘要、额度、并发租约、反馈、审计和
私有知识库版本，应按敏感文件保管。恢复时将备份复制为 `.state/console.sqlite3` 并停止
应用后再启动。
模型调用记录默认保留 90 天，以支持 30 天调用指标和滚动令牌预算；可通过
`--model-usage-days` 调整保留时间。

## 独立诊断 API

诊断能力可脱离 Streamlit 以 HTTP 服务运行，默认绑定 `127.0.0.1:8088`：

```powershell
$env:OPS_API_KEY = "内部调用密钥"
python scripts/run_api.py
```

Compose 将独立 API 放在可选 `api` 配置组中，并与控制台共享同一状态卷，便于在网页创建
和管理调用方。先设置 `OPS_API_KEY` 或 `OPS_API_KEYS`，再运行：

```powershell
docker compose --profile api up --build -d
```

不启用该配置组时，普通的 `docker compose up` 仍只启动控制台。API 示例仅映射到宿主机
`127.0.0.1:8088`。

接口包括公开的 `GET /healthz`、需要 `Authorization: Bearer <密钥>` 的
`GET /v1/knowledge/stats`、`GET /v1/operations/metrics`、`POST /v1/diagnose` 和 `POST /v1/assistant/query`。诊断请求示例：

```json
{"query":"能上内网不能上网，NAT有问题","top_k":3,"min_score":0.12,"use_fuzzy":true}
```

服务复用内置知识库、本地综合诊断及可选混合检索；诊断请求体最大 16 KB、模型问答请求体
最大 40 KB，问题最长 2000 字符、历史最多 8 条且每条不超过 4000 字符，返回数量限制为
1～10。读取过程按实际字节计数，分块传输也不能绕过限制。可通过 `OPS_API_HOST`、
`OPS_API_PORT` 调整监听地址和端口。服务不暴露浏览器会话、模型密钥和人工对话正文；
远程开放时应放在带 TLS、认证和访问日志的受信网关后。

模型问答接口接收 `query`、最多 8 条 `history` 和可选只读现场证据 `evidence`（最长 12000 字符，自动脱敏口令、密钥与令牌），自动复用检索、主备模型、引用核验和持久化
调用额度。未配置模型时返回 503，超额度返回 429 与 `Retry-After`，模型调用失败返回 502，
错误响应不会包含供应商响应正文或密钥。`POST /v1/assistant/stream` 提供 SSE 流式响应，
依次发送 `delta`、`done` 或 `error` 事件；`done` 包含最终模型、引用核验、耗时和尝试次数。

`GET /v1/operations/metrics` 返回 `window_days=30` 的模型调用、性能阶段和现场验证汇总，以及查询时点的状态库存量；不包含问答正文或密钥。模型、性能与验证统一使用最近 30 天滚动窗口，存量快照不套用时间窗口。该接口沿用调用方鉴权、分钟/小时额度和并发限制。

接口检索、同步模型问答和流式模型回答还会记录不含正文的阶段耗时，指标中给出平均、P50、P95 和最大耗时。可使用以下命令接入外部定时任务，发现成功率或性能回归时返回非零退出码：

```powershell
python scripts/check_metrics.py --min-success-rate 0.9 --max-average-ms 30000 --max-p95-ms 30000
```

`GET /v1/operations/traces/{request_id}` 可查询某个 `X-Request-Id` 对应的检索、模型等阶段耗时链路；链路绑定认证调用方，不能按相同编号读取其他调用方的记录。结果只包含组件、操作、耗时、成功状态和时间，不保存问题、回答或现场证据正文。

团队试运行结束后，可生成不含问答正文的复盘摘要：

```powershell
python scripts/generate_pilot_report.py --days 30 --output evaluation/pilot_report.md
```

报告中的模型、性能、反馈与现场验证统一使用相同的最近 N 天窗口，汇总成功率、延迟、反馈、已决确认率、未决占比、性能 P95 和优先复审案例，适合作为下一轮知识修订与模型选择依据。完整统计口径见《数据统计标准》（`docs/数据统计标准.md`）。

多调用方部署可使用 `OPS_API_KEYS='{"client-a":"secret-a","client-b":"secret-b"}'` 配置独立
密钥，旧的 `OPS_API_KEY` 仍可同时使用。也可在控制台“管理”页创建调用方：
随机密钥只在创建成功时显示一次，状态库仅保存 SHA-256 摘要；管理员可查看最近一分钟、
一小时的用量和当前并发数，调整额度或立即吊销调用方。

独立 API 默认给每个调用方设置每分钟 60 次、每小时 1000 次、最多 2 个并发请求。环境密钥
首次登记时可分别用 `OPS_API_REQUESTS_PER_MINUTE`、`OPS_API_REQUESTS_PER_HOUR` 和
`OPS_API_MAX_CONCURRENCY` 修改默认值；已有调用方的单独设置和吊销状态在重启后保持不变。
将任一限制设为 0 表示不限制。受保护接口在响应中返回 `X-RateLimit-Limit-Minute`、
`X-RateLimit-Remaining-Minute`、对应的小时和并发响应头；超过限制返回 429、稳定的 `reason`
和 `Retry-After`。分钟与小时用量、并发租约均在同一 SQLite 状态库中原子检查，可跨请求和
进程生效；进程异常退出后的并发租约到期自动释放，不会永久占用名额。

`OPS_API_KEYS` 和 `OPS_API_KEY` 是启动引导凭据，只应保存在服务端环境或受保护的密钥文件中，
不应放入浏览器代码或提交到仓库。远程开放 API 时仍应放在带 TLS、认证、请求大小限制和
访问日志的受信网关后。

## 页面说明

应用顶部提供四个公共功能页面，默认进入「运维控制台」。有管理权限时额外显示「管理」页。页面内容按选择加载，不执行隐藏页面：

| 功能页面 | 页面内容 |
| --- | --- |
| 运维控制台 | 首屏以简洁的智能故障诊断入口开场：居中欢迎标题，底部输入卡集中提供“随心意输入”、截图入口、回答方式、对话模型与圆形发送按钮。输入后按 `Enter` 发送，按 `Shift+Enter` 换行。每次输入或追问先检索本地前 3 条案例，再把证据送入模型生成回答；回复中可展开本地诊断依据并进入完整诊断页。模型不可用时自动输出本地原因、处置和相似度。下方保留知识库 KPI、分类分布以及严重程度、发生频率环形图。页面右下角的“回到顶部”入口在所有功能页面中可用。 |
| 故障诊断 | 完整诊断页。支持调整返回数量、综合相似度阈值与模糊匹配开关，展示每条的综合相似度进度条及 TF-IDF、模糊匹配、关键词覆盖分数明细；结果顶部按问题识别华为、H3C、锐捷、思科或深信服并展示对应配置建议，随后提供基于前 3 条候选与匹配厂商资料的大模型综合研判、完整排查建议和动态分支排障向导。 |
| 知识库浏览 | 分类统计图、重点指标、按分类/严重程度筛选与关键词检索；每页最多显示 20 条案例，支持上一页和下一页。 |
| 使用说明 | 系统介绍、诊断原理、知识库扩展命令与常见问题。 |

控制台与诊断页共用同一诊断引擎与知识库（含侧边栏上传的自定义知识库），统计口径与结果排序一致。

## 项目结构

```text
运维手册/
├── app.py                          # Streamlit 界面（控制台 / 诊断 / 浏览 / 说明）
├── ui_theme.py                     # 控制台样式加载与回到顶部入口
├── project_links.py                # 仓库、克隆与 main 分支下载地址
├── quality_ui.py                   # 管理员反馈、调用指标、API 调用方和脱敏导出
├── knowledge_ui.py                 # 管理员知识库版本保存、下载、载入与审计
├── knowledge_editor.py             # 管理员网页案例新增、编辑、停用与草稿保存
├── knowledge_diff.py               # 知识库文档字段级差异与安全副本更新
├── assets/console.css              # 统一视觉、响应式布局和组件样式
├── session_state.py                # 知识库/模型切换时的会话清理规则
├── access_control.py               # 非本机监听时的访问口令与登录失败锁定
├── assistant_ui.py                 # 模型配置状态、流式对话与会话额度界面
├── image_input.py                  # 截图校验、元数据清理、缩放与多模态编码
├── diagnosis_ai_ui.py              # 故障诊断页的大模型综合研判与报告
├── usage_store.py                  # 服务端 SQLite 额度、API 密钥摘要、并发租约与反馈
├── statistics_standards.py         # 时间窗口、比例、反馈与现场验证统一统计口径
├── ops_api.py                      # 独立诊断与模型问答 HTTP 服务
├── embedding_api.py                # 可选 Embeddings 配置与调用
├── hybrid_retrieval.py             # 可选语义检索及失败回退
├── troubleshooting_wizard.py       # 动态分支排障向导界面与报告下载
├── wizard_core.py                  # 决策树构建、分支推进、回退和报告生成
├── wizard_routes.py                # 高频案例的声明式诊断分支
├── diagnosis.py                    # 诊断核心：预处理、同义词、TF-IDF、模糊匹配、术语加权
├── knowledge_base.py               # 知识库加载与校验、统一搜索文本组装
├── model_api.py                    # 模型配置校验、协议适配、流式调用与主备路由
├── model_context.py                # 系统提示词、回答协议、厂商资料与案例上下文组装
├── model_limits.py                 # 上下文、消息和图片数据共享限制
├── model_network_policy.py         # 模型出口主机、网段与私有地址策略
├── model_config_helpers.py         # 网页模型表单与服务端配置解析器共享校验
├── quick_model_ui.py               # 对话输入区快速模型配置与连接测试
├── dialog_model_state.py           # 对话模型选择、同步与上下文隔离
├── usage_maintenance.py            # 状态数据库备份、清理、统计与评测样本
├── dependency_policy.py            # 依赖声明、锁定文件与 Dockerfile 一致性检查
├── vendor_knowledge.py             # 厂商配置知识包校验、厂商识别与故障分类映射
├── vendor_ui.py                    # 诊断结果中的厂商设备配置建议界面
├── requirements.txt                # 运行依赖
├── requirements.lock               # 已验证的完整精确版本
├── requirements-py311.lock         # Python 3.11 兼容锁定版本
├── requirements-dev.txt            # 浏览器测试与覆盖率工具
├── .coveragerc                     # 业务模块分支覆盖率统计范围
├── Dockerfile                      # Python 3.12 容器镜像与健康检查
├── compose.yaml                    # 本机端口、口令和持久化状态卷
├── compose.auth.yaml               # 受信代理、OAuth2 Proxy 与内部控制台
├── deploy/nginx-auth.conf          # 认证请求、身份头覆盖和 WebSocket 代理
├── 启动控制台.bat                  # Windows 一键启动壳（双击运行，调用 PowerShell 主体）
├── README.md                       # 项目说明（本文件）
├── .venv/                          # 首次一键启动时自动创建（本机虚拟环境，可删除重建）
├── .streamlit/config.toml          # 界面主题
├── data/
│   ├── fault_knowledge_base.json   # 知识库主数据（68 案例 / 15 分类）
│   ├── fault_knowledge_base.csv    # 知识库 CSV 导出（utf-8-sig，多值以“；”分隔）
│   └── vendor_device_profiles.json # 五家主流厂商的结构化设备配置知识包
├── docs/
│   ├── 企业组网案例故障排除手册.md  # 由脚本根据知识库自动生成
│   └── 数据统计标准.md              # 运行指标、反馈、验证与报告口径
├── scripts/
│   ├── start_console.ps1           # 一键启动主体：检测 Python、创建 .venv、安装依赖、启动控制台
│   ├── kb_categories.py            # 分类定义（编号、名称、导语、排查重点）
│   ├── kb_part1.py                 # 案例：终端、VLAN、STP、ARP、DHCP（18 个）
│   ├── kb_part2.py                 # 案例：DNS、路由、无线、防火墙与 VPN（19 个）
│   ├── kb_part3.py                 # 案例：链路、出口、设备、服务器、办公、安全（31 个）
│   ├── build_kb.py                 # 校验数据并生成 JSON / CSV
│   ├── build_manual.py             # 生成《企业组网案例故障排除手册》
│   ├── manage_state.py             # 状态数据库备份、统计和保留策略清理
│   ├── run_api.py                  # 独立 API 启动入口
│   ├── test_diagnosis.py           # 诊断引擎回归测试
│   ├── test_knowledge_base.py      # 异常类型、大小、枚举与数量边界测试
│   ├── test_knowledge_editor.py    # 案例编辑、停用和字段差异测试
│   ├── test_access_control.py      # 远程监听判定与口令优先级测试
│   ├── test_project_hygiene.py     # 凭据忽略、上传上限与认证安全默认值检查
│   ├── test_usage_store.py         # 额度、API 限流、并发租约和吊销测试
│   ├── test_statistics_standards.py # 统计口径、空样本、时间窗口与确认率测试
│   ├── test_session_state.py       # 切换模型和知识库后的状态失效测试
│   ├── test_app.py                 # AppTest 界面冒烟测试（公共页面与独立管理中心）
│   ├── test_model_api.py           # 模型配置、请求、错误处理与上下文测试
│   ├── test_vendor_knowledge.py    # 厂商知识包、分类映射、上下文与诊断界面测试
│   ├── test_ops_api.py             # 独立 API、限流与真实并发集成测试
│   ├── test_diagnosis_ai.py        # 综合研判额度、引用、报告与界面端到端测试
│   ├── test_browser.py             # Chromium 桌面与手机响应式测试
│   ├── test_assistant_ui.py        # 本地模拟模型的完整对话测试
│   ├── test_image_input.py         # 图片校验、EXIF 清理、缩放和隐私测试
│   └── test_all.py                 # 顺序运行全部测试脚本
└── legacy/                         # 原始项目归档（保留参考，不参与运行）
    ├── main.py / main_complete.py  # 旧版 Streamlit 界面
    ├── model.py                    # 旧版诊断模型
    ├── 训练数据.xlsx               # 201 行原始训练素材（知识库主要来源）
    └── ...                         # 其余旧脚本、示例数据与说明
```

仓库包含 `.github/workflows/tests.yml`，推送、拉取请求或手动触发时，会在
持续集成使用 Python 3.11、3.12、3.13、3.14 在 Linux 运行，Python 3.11 在 macOS 运行，Python 3.11 和 3.12 在 Windows 运行，并单独验证 Chromium 和容器镜像。

## 系统架构与数据流

```text
scripts/kb_categories.py + kb_part1~3.py     （案例源数据）
            │
            ▼  python scripts/build_kb.py（字段与取值校验）
data/fault_knowledge_base.json  ──────────►  data/fault_knowledge_base.csv
            │
            ├─► python scripts/build_manual.py ─► docs/企业组网案例故障排除手册.md
            │
            ▼
knowledge_base.py（加载校验、组装搜索文本）
            │
            ▼
diagnosis.py（TF-IDF + 模糊匹配 + 术语加权）
            │
            ▼
app.py（Streamlit 中文界面：诊断、浏览、下载）
   │
   ├── access_control.py（远程监听口令）──► 本机会话状态
   ├── assistant_ui.py（流式对话与额度）
   ├── model_api.py（取最多 3 条诊断上下文）──► 兼容 Chat Completions 的模型服务
   ├── .streamlit/secrets.toml（仅服务端读取，可选；已被 Git 忽略）

ops_api.py（独立 Bearer 接口）
   ├── usage_store.py（密钥摘要、分钟/小时额度、并发租约）
   └── model_api.py（模型问答与流式输出）
```

知识库、CSV 与手册均由脚本从同一份源数据生成，避免文档与数据不一致。`legacy/` 中的旧代码不再被任何新模块引用。

## 诊断算法

1. 文本预处理：全角转半角（NFKC）、统一小写、去标点，保留中文、字母、数字与空格；
2. 同义词扩展：29 组口语化说法映射为知识库规范术语，如「Wi-Fi→无线」「上不了网→无法上网」「加不了域→加域」「169.254→获取不到IP」；
3. TF-IDF 向量化：字符级 1-3 gram（`analyzer="char"`），规避中文分词依赖，`sublinear_tf=True`，计算余弦相似度；
4. 模糊匹配：`difflib.SequenceMatcher` 对标题、常见描述与故障现象取最大相似度；
5. 关键词加权：基于 195 个网络运维术语统计命中覆盖率，并用术语在知识库中的出现频率降低「交换机、网络」等泛化词权重；
6. 综合打分：`0.62 × TF-IDF + 0.20 × 模糊匹配 + 0.18 × 关键词覆盖`（关闭模糊匹配时为 `0.78 / 0.22`），默认过滤低于 0.12 的结果，按得分降序返回。

以「能上内网不能上网，NAT可能有问题」为例：TF-IDF 0.282 + 模糊匹配 0.615 + 关键词 0.509，综合 0.390，正确命中 INET-01《能访问内网但无法访问互联网》。

## 知识库说明

### 分类分布

| 代码 | 分类 | 案例数 |
| --- | --- | --- |
| T | 终端接入与IP配置 | 3 |
| VLAN | VLAN与二层交换 | 4 |
| STP | STP与网络环路 | 4 |
| ARP | ARP与MAC地址 | 3 |
| DHCP | DHCP与地址分配 | 4 |
| DNS | DNS与域名解析 | 4 |
| RT | 路由协议与路由表 | 5 |
| WLAN | 无线网络 | 5 |
| FWVPN | 防火墙与VPN | 5 |
| LINK | 链路质量与丢包 | 4 |
| INET | 出口与互联网访问 | 4 |
| DEV | 网络设备与高可用 | 6 |
| SRV | 服务器与数据中心 | 5 |
| OFFICE | 统一通信与办公终端 | 6 |
| SEC | 安全与运维管理 | 6 |
| 合计 | 15 个分类 | 68 |

### 案例字段

| 字段 | 说明 |
| --- | --- |
| `id` | 案例编号，格式为「分类代码-序号」，如 DHCP-01、VLAN-02 |
| `category` | 分类 id，与 `categories` 对应 |
| `title` | 故障标题 |
| `phenomenon` | 故障现象描述 |
| `symptoms` | 用户常见描述列表，用于辅助文本匹配 |
| `causes` | 可能原因列表 |
| `troubleshooting` | 排查思路（有序步骤） |
| `solutions` | 解决方案列表 |
| `commands` | 相关排查命令（可为空列表） |
| `severity` | 严重程度：高 / 中 / 低 |
| `frequency` | 发生频率：高 / 中 / 低 |
| `tags` | 检索标签列表 |

## 知识库扩展方法

1. 在 `scripts/kb_part1.py` ~ `scripts/kb_part3.py` 中按现有结构新增案例，编号遵循「分类代码-序号」，分类必须已存在于 `scripts/kb_categories.py`；
2. 重建知识库（自动校验必填字段、编号唯一性、分类引用、列表字段与取值合法性）：

   ```bash
   python scripts/build_kb.py
   ```

3. 重新生成配套手册：

   ```bash
   python scripts/build_manual.py
   ```

4. 运行回归测试，确认诊断效果没有退化：

   ```bash
   python scripts/test_diagnosis.py
   python scripts/test_app.py
   ```

5. 启动界面抽查：

   ```bash
   streamlit run app.py
   ```

如新增了领域术语或新的口语表达，请同步维护 `diagnosis.py` 中的 `SYNONYM_GROUPS` 与 `DOMAIN_TERMS`，提升召回率。

## 测试与验证

### 诊断引擎回归测试

```bash
python scripts/test_diagnosis.py
```

覆盖内容：

- 15 条严格用例（要求首位命中，如「169.254 地址→DHCP-01」「IKE 第一阶段失败→FWVPN-01」）；
- 5 条宽容用例（要求前 3 位命中，覆盖无线信号弱、丢包、视频会议卡顿等模糊场景）；
- 无关与边界输入（空字符串、单字符、日常闲聊不返回结果）；
- 参数边界（关闭模糊匹配、提高综合相似度阈值）。

当前结果：26/26 项通过。知识库构建输出 68 个案例、15 个分类。

### 界面冒烟测试（AppTest）

```bash
python scripts/test_app.py
```

使用 Streamlit AppTest 在无浏览器环境下验证：

- 首屏渲染与 4 个页签结构（运维控制台、故障诊断、知识库浏览、使用说明）；
- 控制台 KPI 卡片数值、3 张分布图表（分类条形图、严重程度与发生频率环形图）；
- 融合诊断交互：模型缺失或服务故障时仍返回本地前三案例、综合相似度、首要原因与处置，并在大模型回复中保留同屏证据；
- 一键同步：查询自动带入故障诊断页并完成完整排序；
- 未匹配输入的提示行为，以及原有故障诊断、知识库浏览页面的回归检查。

当前结果：全部通过。

### 一键启动验证（Windows）

在本机实际运行 `启动控制台.bat` 验证：首次运行自动创建 `.venv` 并安装依赖、随后启动服务（健康检查 `/_stcore/health` 与首页均返回 200）；二次运行跳过安装直接启动；默认端口 8501、自定义端口、非法端口参数与端口占用失败暂停等分支均符合预期。验证结束后已停止测试服务，无残留进程。

## 自定义知识库

侧边栏支持上传 JSON 知识库（字段要求同上）。加载成功后本次会话使用自定义数据，加载失败自动回退内置知识库并提示具体错误。注意：上传的知识库将替换诊断与浏览的全部数据，CSV 与手册下载仍对应内置版本。

## legacy 归档说明

原始项目文件已完整归档至 `legacy/`，未删除任何原始资料，详见 `legacy/README.md`。其中：

- `legacy/训练数据.xlsx`（201 行）是新知识库的主要素材来源，已提炼扩展为企业组网 68 案例；
- `legacy/model.py` 的 TF-IDF 思路由 `diagnosis.py` 继承，并修复了默认分词对中文几乎无效的问题（改为字符级 n-gram）；
- 旧版界面依赖手动上传数据与点击训练，且存在两套重复界面，已被单一的中文界面 `app.py` 取代。

## 常见问题

**诊断结果不理想？** 补充设备类型、报错原文与影响范围；适当降低综合相似度阈值；或关闭模糊匹配使用标准术语。

**中文乱码？** Windows 命令行窗口执行 `set PYTHONUTF8=1`；Git Bash 使用 `PYTHONUTF8=1 PYTHONIOENCODING=utf-8 python ...`。一键启动脚本已自动设置 UTF-8，通常无需手动处理。

**依赖安装慢？** Python 3.12 及以上可执行 `pip install -r requirements.lock -i https://pypi.tuna.tsinghua.edu.cn/simple`，Python 3.11 请将文件名替换为 `requirements-py311.lock`。一键启动时，可先在命令行窗口执行 `set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`，再从同一窗口运行 `启动控制台.bat`。

**自定义知识库报错？** 按提示检查缺失字段、重复编号、分类引用与严重程度/频率取值；手册附录 B 与构建脚本 `build_kb.py` 中有一致的校验规则。

## 数据说明

案例内容基于原项目训练数据整理，并结合企业组网常见故障场景扩展编写，用于排障思路参考与培训演示。实际处置请结合现网设备型号、厂商文档与变更流程验证，命令以现网设备支持为准。
