# 数据分析 Agent

自然语言驱动的数据分析助手：用一句话提问，Agent 自动判断该用 **SQL** 还是 **Pandas**，完成查询、分析、图表生成，并给出中文结论。

无需手写 SQL 或 Python，也无需在多个工具之间来回切换。

## 功能特性

- 🧠 **双引擎自动选择** —— 简单聚合走 `query_sql`，多步计算 / 自定义逻辑走 `run_pandas_code`，由 LLM 根据问题自行判断
- 📊 **交互式图表** —— 说「画个图」，Agent 调用 `create_chart` 生成 Plotly 图表，前端直接渲染，支持缩放、悬停
- 🔍 **执行过程可视化** —— 每一步调用了哪个工具、传了什么参数、返回了什么，前端可折叠回看（只显示**本轮**的步骤，多行结果保持原始换行）
- 💬 **多轮对话** —— 基于 LangGraph `MemorySaver` + `thread_id` 记住同一会话的上下文，支持「刚才那个结果里……」这类追问；不同会话互相隔离；单次请求失败不会损坏会话
- 🔒 **SQL 只读防护** —— 只读连接 + SQLite `authorizer` 动作白名单 + 单语句执行，三层拦截，写操作无法执行；另有 5 秒执行超时
- 🧪 **动态代码在子进程执行** —— Pandas / 图表代码在独立子进程里运行：可超时终止、不继承 API Key、使用数据库副本、输出统一捕获
- 🛡️ **失败可恢复** —— 请求失败时保留问题并可一键重试；请求超时、模型异常、步数超限都有明确中文提示
- 🧪 **自动化测试** —— 80 个 pytest 用例，覆盖三个工具、Agent 工具循环、多轮会话、失败恢复、并发和接口；Agent 层全部使用假模型，不依赖真实 API
- ⚡ **零外部数据库** —— SQLite 文件由脚本一键生成，克隆即可跑

## 技术栈

| 层次 | 技术 |
|------|------|
| Agent 编排 | LangGraph · LangChain |
| 大模型 | DeepSeek `deepseek-chat`（OpenAI 兼容接口） |
| 后端接口 | FastAPI · Uvicorn · Pydantic |
| 前端 | Vue 3 · Vite · plotly.js |
| 数据分析 | Pandas · NumPy · Plotly |
| 数据库 | SQLite |
| 测试 | pytest |

## 架构

```
┌──────────────┐   HTTP POST /chat   ┌────────────────┐
│  Vue3 前端    │ ──────────────────▶ │  FastAPI 后端   │
│  localhost:  │ ◀────────────────── │  localhost:8000 │
│  5173        │  answer/chart/steps │                 │
└──────────────┘  + thread_id        └────────┬────────┘
                                              │ invoke
                                     ┌────────▼────────┐
                                     │  LangGraph Agent │
                                     │                  │
                                     │   ┌──────────┐   │
                              ┌──────┼──▶│ llm 节点  │   │
                              │      │   └────┬─────┘   │
                              │      │        │ 有 tool_calls?
                              │      │   ┌────▼─────┐   │
                              │      └───│ tools 节点 │   │
                              │          └────┬─────┘   │
                              │               │          │
                              │   query_sql / run_pandas_code / create_chart
                              │               │          │
                              │        ┌──────▼───────┐  │
                              │        │ SQLite       │  │
                              │        │ ecommerce.db │  │
                              │        └──────────────┘  │
                              └──────────────────────────┘
                                     │
                              ┌──────▼───────┐
                              │ DeepSeek API │
                              └──────────────┘
```

**一次请求的流程**

1. 前端把 `question` 和 `thread_id`（首次提问不传）发给 `POST /chat`
2. LangGraph 的 `llm` 节点带着系统提示词和历史消息调用 DeepSeek
3. 若模型决定调工具，路由到 `tools` 节点执行，结果回传给 `llm` 继续推理，循环直到不再调用工具（最多 15 步）
4. 后端只从**本轮新增的消息**中提取最终答案、图表 JSON 和中间步骤，一次性返回，并回传实际使用的 `thread_id`
5. 前端展示答案，可折叠查看执行过程，并用 `Plotly.newPlot` 渲染图表

更详细的节点、数据流说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 项目结构

```
.
├── AGENTS.md                   # 给后续 Agent 的开发规范（先读这个）
├── backend/
│   ├── main.py                 # FastAPI 入口：/chat、/health
│   ├── chat_cli.py             # 命令行交互脚本（非 pytest）
│   ├── agent/
│   │   ├── agent.py            # LangGraph 状态图组装（LLM ⇄ 工具循环）
│   │   ├── tools.py            # 三个工具：SQL / Pandas / 图表
│   │   ├── sandbox.py          # 独立子进程执行模型生成的代码（超时 / 不传密钥 / 数据库副本）
│   │   └── prompts.py          # 系统提示词（表结构、工具选择规则）
│   ├── db/
│   │   └── init_db.py          # 生成示例数据库（1000 行电商订单）
│   └── data/
│       └── ecommerce.db        # 由 init_db.py 生成，不提交
├── frontend/
│   ├── src/
│   │   ├── App.vue             # 页面骨架 + 对话状态
│   │   ├── api/chat.js         # 后端请求封装与错误处理
│   │   ├── components/         # MessageList / MessageItem / ChartView / ChatInput
│   │   ├── main.js
│   │   └── style.css
│   ├── index.html
│   ├── vite.config.js
│   └── package.json
├── tests/                      # pytest 用例（SQL / Pandas / 图表 / Agent / API）
├── docs/
│   ├── PROJECT_CONTEXT.md      # 项目真实状态、运行方式、已知问题
│   ├── ARCHITECTURE.md         # 架构与数据流
│   ├── PROJECT_AUDIT.md        # 优化前的审查报告
│   ├── SECOND_REVIEW.md        # 第二轮独立审查报告
│   ├── THIRD_FIX_REPORT.md     # 第三轮修复报告
│   └── FOURTH_REVIEW.md        # 第四轮独立审查报告
├── .env.example                # 环境变量模板
├── requirements.txt            # Python 依赖（版本已锁定）
└── LICENSE
```

## 快速开始

**环境要求**：Python 3.10+、Node.js 18+、一个可用的 DeepSeek API Key。

### 1. 获取代码并安装 Python 依赖

```bash
git clone https://github.com/lxthappt/data-analysis-agent.git
cd data-analysis-agent

python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. 配置 API Key

```bash
cp .env.example .env
```

编辑 `.env`，把 `DEEPSEEK_API_KEY` 换成你自己的 key：

```dotenv
DEEPSEEK_API_KEY=sk-你的key
```

> `.env` 已被 `.gitignore` 忽略，不会进入版本库。没有配置时，后端启动会直接报「未找到 DEEPSEEK_API_KEY」。

### 3. 初始化示例数据库

```bash
cd backend
python db/init_db.py
```

输出 `数据库已生成：.../ecommerce.db，共 1000 行` 即成功。脚本可重复执行，每次会重建数据（固定随机种子，结果一致）。

### 4. 启动后端（终端 A）

```bash
# 必须在 backend 目录下启动（main.py 里是 from agent.agent import agent）
uvicorn main:app --reload --port 8000 --host 127.0.0.1
```

> `--host 127.0.0.1` 是默认值，这里显式写出来是为了强调：**本服务只允许本机访问**。
> 即使用 `--host 0.0.0.0` 启动，后端也会拒绝非本机请求（返回 403）。

- 接口地址：<http://localhost:8000>
- 自动生成的接口文档：<http://localhost:8000/docs>

### 5. 启动前端（终端 B）

```bash
cd frontend
npm install
npm run dev
```

打开 <http://localhost:5173>，即可开始提问。

### 6. 命令行模式（可选）

不启动前端，直接在终端里对话（单轮）：

```bash
cd backend
python chat_cli.py
```

## 示例问题

| 问题 | 预期调用 |
|------|---------|
| 各品类销售额排名前 3 是哪些？ | `query_sql` |
| 哪个地区的平均订单金额最高？ | `query_sql` |
| 用透视表算每个地区各品类的平均订单金额 | `run_pandas_code` |
| 订单金额的分布情况，画个直方图 | `query_sql` + `create_chart` |
| 按月统计销售额趋势并画折线图 | `create_chart` |
| 刚才的结果里，华东占多少比例？ | 多轮追问，复用上下文 |

示例数据为 **1000 行电商订单**，表名 `orders`，字段如下：

| 字段 | 含义 |
|------|------|
| `order_id` | 订单 ID |
| `order_date` | 下单日期（2024 年内） |
| `category` | 品类（电子产品 / 服饰 / 家居 / 食品 / 美妆） |
| `quantity` | 数量（1–4） |
| `price` | 单价（10–500） |
| `customer_id` | 客户 ID |
| `region` | 地区（华东 / 华南 / 华北 / 西南 / 东北） |

> 销售额 = `quantity * price`。

## API 文档

### `POST /chat`

请求体：

```json
{
  "question": "各品类销售额排名前3是哪些？",
  "thread_id": "demo"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `question` | string | 是 | 自然语言问题，1–2000 字，不能为空白 |
| `thread_id` | string | 否 | 会话 ID。不传则由后端新建一个独立会话，并在响应中返回；同一 ID 共享上下文 |

响应体：

```json
{
  "answer": "销售额排名前三的品类是……",
  "chart": null,
  "steps": [
    { "type": "tool_call", "tool": "query_sql", "args": { "sql": "SELECT ..." } },
    { "type": "tool_result", "tool": "query_sql", "output": "category  revenue\n..." }
  ],
  "thread_id": "web-3f2a1c9d7b8e"
}
```

| 字段 | 说明 |
|------|------|
| `answer` | 最终中文结论 |
| `chart` | 图表对象 `{ "chart_json": "<Plotly Figure JSON 字符串>" }`；无图表时为 `null` |
| `steps` | **本轮**执行过程，`tool_call` 记录参数，`tool_result` 记录输出（截断 500 字） |
| `thread_id` | 本次请求实际使用的会话 ID，前端保存它用于后续追问 |

错误响应：

| 状态码 | 场景 |
|--------|------|
| 422 | 参数不合法（缺少 `question`、问题为空白、超过 2000 字） |
| 500 | 模型调用失败、工具执行异常、超过最大步数、模型没有给出结论；`detail` 为中文说明 |

<details>
<summary>curl 示例</summary>

```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"question": "各品类销售额排名前3是哪些？", "thread_id": "demo"}'
```

</details>

### `GET /health`

```json
{ "status": "ok" }
```

## 安全设计

**定位：这是一个本地可信环境下的个人学习 / 演示项目，不是可以对外提供服务的产品。**

| 措施 | 实现位置 | 说明 |
|------|---------|------|
| 只读连接 | [tools.py](backend/agent/tools.py) `query_sql` | 以 `mode=ro` URI 打开 SQLite，写操作在驱动层失败 |
| 动作白名单 | 同上 | `conn.set_authorizer` 只放行 `SELECT` / `READ` / `FUNCTION` / `RECURSIVE`，`INSERT`/`UPDATE`/`DELETE`/`DROP`/`CREATE`/`ALTER`/`ATTACH`/`PRAGMA` 全部拒绝 |
| 单语句执行 | 同上 | 驱动一次只执行一条语句，`SELECT 1; DROP TABLE orders` 直接报错 |
| 查询超时 | 同上 | `set_progress_handler` 超过 5 秒中断查询，返回中文提示 |
| 限量拉取 | 同上 | `cursor.fetchmany(101)`，不把完整结果集读进内存 |
| 统一拒绝提示 | 同上 | 被安全策略拒绝的语句统一返回「只允许执行查询语句（SELECT / WITH），已拒绝该操作。」 |
| 子进程执行 | [sandbox.py](backend/agent/sandbox.py) | Pandas / 图表代码在独立子进程执行：30 秒超时后终止整个进程组；只传 `PATH`/`HOME`/`LANG`，**不传 API Key**；使用数据库副本；stdout 统一捕获 |
| 仅本机访问 | [main.py](backend/main.py) | 应用层中间件拒绝非本机请求（403）；CORS 仅允许 `http://localhost:5173` |
| 密钥隔离 | `.env` + `.gitignore` | Key 不进入代码、不进入提交 |

### ⚠️ 关于动态代码执行，必须如实说明

`run_pandas_code` 和 `create_chart` 执行的是**模型生成的 Python 代码**。子进程隔离解决了
「死循环占死线程」「跨请求污染全局状态」「进程内拿到 API Key」「通过 SQL 连接改库」这几类问题，
但它**不是安全沙箱**：

- 代码仍以**同一个系统用户**身份运行，可以读写本机文件（包括 `.env`）、访问网络、再启动进程；
- 内存上限依赖 `setrlimit`，**在 macOS 上不生效**（系统拒绝设置），只有 Linux 上有效；
- 数据库副本只能防止「通过 SQLite 连接写入」影响原始库，代码仍可直接操作文件系统。

因此：

- **禁止**把当前版本部署为面向不可信用户的公网服务；
- 只在**本地可信环境**、自己知道数据不重要、模型输入可控的前提下使用；
- 如果确实需要对外部署，必须改成真正的隔离（独立进程 + 无密钥环境 + 只读挂载 / 文件系统隔离 + 资源限制 + 超时），
  这已超出当前项目范围。

## 测试

在项目根目录执行：

```bash
pytest tests/ -v
```

覆盖内容（80 个用例，全部使用假模型，不请求真实 DeepSeek API）：

| 文件 | 覆盖 |
|------|------|
| `tests/test_sql.py` | 正常查询、CTE、递归 CTE、非法 SQL、6 类写操作、多语句、ATTACH/PRAGMA；统一拒绝提示；超时中断；大结果集不完整物化；并验证数据库内容未被改动 |
| `tests/test_pandas.py` | 统计分析、DataFrame 操作、print / `df.info()` 输出、异常、未定义变量、语法错误、输出截断、多次执行互不影响、并发输出不串台、死循环超时终止、子进程崩溃、看不到 API Key、全局状态不污染 |
| `tests/test_chart.py` | 正常生成、JSON 在浏览器语义下合法、NaN/Infinity 处理、空数据、非法配置、缺少 `fig`、绘图代码超时、`print` 不打到服务端控制台 |
| `tests/test_agent.py` | 工具调用循环、工具失败回传、多轮上下文、会话隔离、步数上限 |
| `tests/test_api.py` | 正常请求、参数校验、图表单独返回、会话 ID 生成、后端异常；**递归上限后同会话恢复**、模型异常不污染会话、同会话串行 / 跨会话并行、锁用完即删、非本机请求 403 |

前端检查：

```bash
cd frontend && npm run build     # 生产构建
```

`backend/chat_cli.py` 是手工交互脚本，不含测试用例，需按上文「命令行模式」单独运行。

## 技术难点与解决

| 难点 | 解决方案 |
|------|---------|
| 如何让 LLM 选对工具 | 工具 docstring 写清适用场景 + 系统提示词双重引导 |
| Text2SQL 准确率低 | 系统提示词注入表结构与字段含义 + 执行报错回传让 LLM 自我修正 |
| LLM 生成的 SQL 不安全 | 只读连接 + `authorizer` 白名单 + 单语句执行，不依赖字符串前缀判断 |
| LLM 生成的 Python 代码不可控 | 放到独立子进程执行（`sandbox.py`：超时终止、不传 API Key、用数据库副本），仍**不是安全沙箱**，见安全说明 |
| 判断「最后一行是不是要返回的表达式」 | 用 `ast` 判断最后一条语句是否为表达式节点，兼容 `>=`、多行表达式、结尾是 `for` 循环的代码 |
| 并发请求的 print 输出互相串台 | 每次执行都在独立子进程里，输出互不干扰，也不会影响服务自身的 stdout |
| 多轮对话上下文 | LangGraph `MemorySaver` 按 `thread_id` 持久化消息 |
| 多轮会话把上一轮的步骤也返回 | 调用前记录已有消息 ID，只处理本轮新增的消息 |
| 一次请求失败把整个会话弄坏 | 失败后用 `update_state` + `RemoveMessage` 精确回滚本轮新增消息，保留之前的历史 |
| 死循环 / 慢查询占死服务线程 | 动态代码放独立子进程（超时杀进程组）；SQL 用 `progress handler` 超时中断 |
| `df.info()` 这类输出捕获不到 | 子进程内统一 `redirect_stdout`，所有输出都回传给 LLM |
| 前端如何渲染后端生成的图表 | Plotly `fig.to_json()` 序列化 → 前端 `JSON.parse` 后 `Plotly.newPlot` |

## 已知限制

- **不是安全沙箱**：见上方安全说明，禁止对外部署。
- **内存上限在 macOS 上不生效**：只有 30 秒超时有效；Linux 上 `setrlimit` 生效。
- **子进程有启动开销**：每次 Pandas / 图表调用约 0.3 秒（导入 pandas / plotly）。
- **会话只存在内存中**：`MemorySaver` 重启即丢；前端刷新页面会丢失当前 `thread_id`，相当于新会话；
  `MemorySaver` 本身没有会话淘汰机制，长期运行会持续占用内存。
- **数据源固定**：表名、字段、数据库路径写死在提示词和工具里，换数据集需要改代码。
- **无流式输出**：`/chat` 会等 Agent 全部跑完才返回，复杂分析需要等待（前端 120 秒超时）。
- **一次只渲染一张图表**：一轮里多次调用 `create_chart` 时，后端只保留最后一张。
- **前端不渲染 Markdown**：Agent 回答里的 `**加粗**`、表格会按纯文本显示。
- **前后端地址硬编码**：前端请求 `http://localhost:8000`，CORS 仅允许 5173 端口。
- **前端包体积较大**：`plotly.js-dist` 全量引入，构建产物约 4.7 MB。

## 后续计划

- [ ] 会话持久化：改用 SQLite checkpointer，刷新不丢历史
- [ ] 流式输出：SSE 推送执行步骤，改善长任务体验
- [ ] 支持上传 CSV / 接入多个数据源，自动生成 schema
- [ ] Pandas / 图表代码进一步隔离为真正的安全沙箱（容器 / 文件系统隔离 + 资源限制）；
      当前子进程方案只适用于本地可信环境，不可对外部署
- [ ] 前端按需引入 plotly.js，减小包体积
- [ ] Docker Compose 一键启动

## License

[MIT](LICENSE) © 2026 lxt
