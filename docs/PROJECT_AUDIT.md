# 项目审查报告（优化前基线）

- 审查对象：`main` 分支 `c50945b`，以及优化开始前工作区中已有的未提交修改（已原样保存为分支上的提交 `f137315`）
- 审查方式：通读全部源码 + 实际运行验证（脚本验证、pytest、前端构建）
- 审查日期：2026-12-17
- 环境：Python 3.11.1、Node 22.23.4、依赖版本与 `requirements.txt` 一致

> 本报告记录的是**优化前**的真实状态。每条问题都标注了「已运行验证」还是「仅静态审查」。
> 优化完成后的状态见 [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md)。

---

## 1. 真实目录结构

```
.
├── .env                       # 本地存在，已被 .gitignore 忽略（未跟踪）
├── .env.example
├── .gitignore
├── LICENSE
├── README.md
├── requirements.txt
├── backend/
│   ├── main.py                # FastAPI 入口：POST /chat、GET /health
│   ├── chat_cli.py            # 命令行单轮问答脚本（非测试）
│   ├── agent/
│   │   ├── __init__.py        # 空文件
│   │   ├── agent.py           # LangGraph 状态图：llm 节点 + tools 节点 + 条件边 + MemorySaver
│   │   ├── prompts.py         # 系统提示词
│   │   └── tools.py           # query_sql / run_pandas_code / create_chart
│   ├── db/init_db.py          # 生成 1000 行电商订单示例数据
│   └── data/ecommerce.db      # 本地已生成；被 .gitignore 忽略，克隆后需重新生成
├── frontend/                  # Vue 3 + Vite + plotly.js-dist
│   ├── index.html
│   ├── package.json / package-lock.json / vite.config.js
│   ├── public/favicon.svg
│   └── src/{App.vue, main.js, style.css}
├── tests/
│   └── tests/test_tools.py    # 注意：多嵌套了一层 tests/
├── docs/                      # 本次新增
└── reference/、LEARNING_ROADMAP.md、.venv/   # 本地文件，均被 .gitignore 忽略
```

已确认被忽略且未跟踪：`reference/`（第三方源码）、`LEARNING_ROADMAP.md`、`.venv/`、`.env`、`backend/data/*.db`。

## 2. 当前技术栈（以实际安装版本为准）

| 层次 | 技术 | 版本 |
|---|---|---|
| Agent 编排 | LangGraph / LangChain / langchain-openai | 1.2.11 / 1.4.2 / 1.6.2 |
| 大模型 | DeepSeek `deepseek-chat`（OpenAI 兼容接口） | — |
| 后端 | FastAPI / Uvicorn / Pydantic | 0.141.1 / 0.53.0 / 2.13.5 |
| 数据分析 | Pandas / NumPy / Plotly | 3.0.6 / 2.4.6 / 7.1.0 |
| 数据库 | SQLite（`sqlite3` 标准库） | — |
| 前端 | Vue 3 / Vite / plotly.js-dist | 3.5.x / 8.3.x / 4.1.x |
| 测试 | pytest | 9.1.1（`requirements.txt` 中未锁版本） |

## 3. 核心模块职责与调用关系

- `backend/main.py`：`from agent.agent import agent`（**必须在 `backend/` 目录下启动**）。`POST /chat` 接收 `{question, thread_id}`，调用 `agent.invoke`，再遍历 `result["messages"]` 提取 `answer` / `steps` / `chart`。
- `backend/agent/agent.py`：模块导入时创建 `ChatOpenAI` 实例并 `bind_tools`，构建 `StateGraph(MessagesState)`：`START → llm → (有 tool_calls) → tools → llm → … → END`，`compile(checkpointer=MemorySaver())`。另提供 `run(question, thread_id="default")` 供 CLI 使用。
- `backend/agent/tools.py`：三个 `@tool` 工具；`DB_PATH` 指向 `backend/data/ecommerce.db`。
- `backend/agent/prompts.py`：系统提示词，写明工具名、`orders` 表字段、金额口径。
- 前端 `src/App.vue`：单文件实现输入框、消息列表、可折叠执行过程、Plotly 渲染。

## 4. Agent 执行流程（与代码一致）

1. `/chat` 用 `{"configurable": {"thread_id": ...}}` 调用 `agent.invoke({"messages": [("user", question)]})`
2. `llm_node` 把 `SystemMessage(SYSTEM_PROMPT)` + `state["messages"]` 交给 `llm_with_tools`
3. `should_continue` 检查最后一条消息是否有 `tool_calls`：有则进 `tools` 节点（`ToolNode` 自动执行），无则 `END`
4. 工具结果以 `ToolMessage` 回到 `llm` 节点，循环直到模型不再调工具
5. `MemorySaver` 按 `thread_id` 保存消息历史，下次同 `thread_id` 调用时自动带上

## 5. 前后端调用流程

前端 `fetch('http://localhost:8000/chat')` → 后端 CORS 允许 `http://localhost:5173` → 返回 `{answer, chart, steps}` → 前端把 `chart.chart_json` 用 `JSON.parse` 后交给 `Plotly.newPlot`。

## 6. 已实现功能（经运行确认）

- 三个工具均可正常调用：SQL 查询、WITH CTE 查询、Pandas 聚合、Plotly 柱状图生成
- **SQL 只读保护真实有效**：实测 `DROP` / `DELETE` / `INSERT` / 多语句 / `WITH … DELETE` / `ATTACH` 全部无法改动数据库（执行前后数据库文件 SHA-256 与行数一致）
- LangGraph 工具循环可正常跑通（用假模型替换 `llm_with_tools` 验证：一轮内完成 2 次工具调用并给出答案）
- `MemorySaver` 多轮上下文可用（同一 `thread_id` 第二次调用返回 12 条消息，含上一轮 6 条）
- 前端生产构建通过（`npm run build` 成功）
- 现有 3 个 pytest 用例全部通过

## 7. 未实现 / 不完整功能

- 会话不持久化（重启即丢），无流式输出，无文件上传（均属本次范围外）
- 前端**没有**请求失败提示、图表解析异常处理、新建会话入口
- 没有任何 Agent 层、API 层、图表层的自动化测试

---

## 8. 发现的问题

### P0（安全 / 数据问题）

**未发现 P0 问题。** 已核实：
- `.env` 未被 Git 跟踪，`git log --all -S "sk-"` 未在历史中发现真实密钥
- 示例数据库只读保护经实测有效（见第 6 节）

### P1（影响核心功能或正确性，必须处理）

| # | 问题 | 原有表现 | 证据 |
|---|---|---|---|
| 1 | `/chat` 提取 steps/chart 时遍历**完整历史消息** | 第二轮请求会把上一轮的工具调用记录和图表一起返回给前端 | **已运行验证**：假模型下第 2 轮 `result["messages"]` 共 12 条，其中 `ToolMessage` 4 条（本轮实际只有 2 条） |
| 2 | `run_pandas_code` 替换全局 `sys.stdout` | 并发执行时输出丢失 / 互相串台，且执行结束后 `sys.stdout` 可能永久停留在 `StringIO`（uvicorn 日志会消失） | **已运行验证**：6 线程并发，6/6 输出异常，`T5` 拿到了 `T0` 的输出，结束后 `sys.stdout` 为 `StringIO` |
| 3 | 「最后一行是表达式」的判断靠字符串规则（`"=" not in last` 等） | 含 `>=`、`<=` 的表达式被当成语句 → 静默无输出；多行表达式、结尾为 `for` 循环的代码直接语法报错 | **已运行验证**：`df[df.quantity >= 3].head(2)` 返回「代码执行完成（无输出）」；多行 `.agg(...)` 报 `'(' was never closed`；`for` 循环报 `expected an indented block` |
| 4 | Pandas / SQL 工具输出无长度限制 | `print(df.to_string())` 产生 82 KB 文本，全部塞进 LLM 上下文 | **已运行验证**：输出长度 82086 字符 |
| 5 | `thread_id` 默认值为 `"default"`，且接口不回传会话 ID | 所有不传 `thread_id` 的调用共享同一上下文；前端无法获知后端实际使用的会话 | **已运行验证**：`agent.py` 与 `main.py` 默认值均为 `"default"` |

### P2（影响稳定性 / 可维护性 / 完整性）

| # | 问题 | 原有表现 | 证据 |
|---|---|---|---|
| 6 | SQL 安全检查不统一 | 前缀检查可被 `WITH … DELETE` 绕过（实际靠只读连接兜住）；错误提示中英混杂，直接回显驱动原始报错；`ATTACH` / `PRAGMA` 靠前缀拦截而非动作白名单 | **已运行验证**：`WITH x AS (SELECT 1) DELETE FROM orders` 通过了前缀检查，报错为 `attempt to write a readonly database` |
| 7 | `/chat` 无异常处理、无步数上限 | 模型或工具异常直接 500；递归深度依赖 LangGraph 默认值 25 | 静态审查 |
| 8 | 同一 `thread_id` 并发请求无保护 | 两个请求可能交错读写同一会话状态 | 静态审查（FastAPI 的 `def` 端点在线程池中执行，确有并发可能） |
| 9 | 测试薄弱且目录多嵌套一层 | 只有 3 个用例，无 Agent / API / 图表 / 多轮会话测试；`tests/tests/test_tools.py` | **已运行验证**：`pytest tests/ -q` → 3 passed |
| 10 | 前端健壮性不足 | 无请求失败提示；`JSON.parse(chart_json)` 无异常处理；全部逻辑堆在 `App.vue`；无新建会话入口；`thread_id` 只在页面加载时随机生成一次 | 静态审查 + 构建通过 |
| 11 | `create_chart` 未校验 `fig` 类型和 JSON 合法性 | `fig` 不是 Figure 时抛出未捕获的 `AttributeError`（由 `ToolNode` 兜底，模型只看到英文原始报错） | **已运行验证**：`fig = 123` → `AttributeError: 'int' object has no attribute 'to_json'` |
| 12 | `requirements.txt` 未包含测试 API 所需的 `httpx`，`pytest` 未锁版本 | `fastapi.testclient.TestClient` 依赖 `httpx`（当前由其他依赖间接带入，属隐式依赖） | 静态审查 |

### P3（本次不实施，仅记录）

| # | 问题 | 说明 |
|---|---|---|
| 13 | `plotly.js-dist` 全量引入 | 产物 4.7 MB（gzip 1.45 MB），可改用按需引入或动态导入 |
| 14 | `tools.py` 中 `_load_orders_df` 上方注释缩进错位 | 纯可读性问题，随本次修改一并整理 |
| 15 | 前端请求地址硬编码 `http://localhost:8000` | 本地项目可接受；如需部署再抽成环境变量 |

---

## 9. 修改范围与方案（本次实施）

原则：**保留现有架构与全部已实现功能，只做最小必要修复**。

| 问题 | 方案 |
|---|---|
| 1 | `/chat` 在调用前用 `agent.get_state(config)` 取得已有消息条数，只处理本次新增的消息；答案也取本轮最后一条 |
| 2 | 不再替换全局 `sys.stdout`，改为向执行命名空间注入一个写入内存缓冲的 `print` |
| 3 | 用 `ast` 判断最后一条语句是否为表达式节点，替代字符串规则 |
| 4 | 工具输出统一加长度上限，超出时截断并注明 |
| 5 | `thread_id` 改为可选；缺省时由后端生成 `uuid4` 并在响应中回传 |
| 6 | SQL 改为「只读连接 + `set_authorizer` 只放行读动作 + 单语句执行」三层；错误信息统一为中文，不回显底层细节；保留前缀检查作为第一层快速拦截 |
| 7 | `/chat` 加 `try/except`，区分模型异常与通用异常；显式设置 `recursion_limit` |
| 8 | 同一 `thread_id` 加进程内互斥锁（`threading.Lock`），不引入分布式锁 |
| 9 | 测试目录改为 `tests/`，补充 SQL / Pandas / Plotly / Agent（Mock 模型）/ API（TestClient）用例 |
| 10 | 前端拆分组件与 API 模块，补错误提示、加载态、会话管理、图表异常处理 |
| 11 | `create_chart` 校验 `fig` 类型，并对生成的 JSON 做严格解析校验 |
| 12 | `requirements.txt` 显式加入 `httpx` 并锁定 `pytest` |

## 10. 不在本次范围

CSV/Excel 上传、多数据源、其他数据库、多 Agent、RAG、MCP、Redis、Docker、登录鉴权、生产级代码沙箱、复杂前端动效、SSE 流式输出。
