# 架构说明（ARCHITECTURE）

> 所有图示均对应 `backend/` 与 `frontend/src/` 中的真实代码。
> 优化前的原始状态见 [PROJECT_AUDIT.md](PROJECT_AUDIT.md)。

## 1. 整体架构

```mermaid
flowchart LR
    U[用户] --> FE[Vue 3 前端<br/>localhost:5173]
    FE -->|POST /chat<br/>question + thread_id| API[FastAPI<br/>backend/main.py<br/>localhost:8000]
    API -->|agent.invoke| LG[LangGraph Agent<br/>backend/agent/agent.py]
    LG -->|OpenAI 兼容接口| DS[DeepSeek API<br/>deepseek-chat]
    LG -->|ToolNode 执行| T1[query_sql]
    LG --> T2[run_pandas_code]
    LG --> T3[create_chart]
    T1 --> DB[(SQLite<br/>backend/data/ecommerce.db)]
    T2 --> DB
    T3 --> DB
    LG -->|messages| API
    API -->|answer + steps + chart| FE
```

## 2. LangGraph 状态图

真实定义在 `backend/agent/agent.py`：

```mermaid
stateDiagram-v2
    [*] --> llm
    llm --> tools: 最后一条消息有 tool_calls
    llm --> [*]: 没有 tool_calls
    tools --> llm: ToolMessage 回传
```

| 元素 | 代码 | 说明 |
|---|---|---|
| 状态 | `MessagesState` | 只有 `messages` 一个键，使用 LangGraph 默认的 `add_messages` 合并 |
| 节点 `llm` | `llm_node(state)` | 每次都把 `SystemMessage(SYSTEM_PROMPT)` 拼在 `state["messages"]` 前面，调用 `llm_with_tools.invoke` |
| 节点 `tools` | `ToolNode([query_sql, run_pandas_code, create_chart])` | 自动执行 `AIMessage.tool_calls`，把返回值包成 `ToolMessage` |
| 条件边 | `should_continue(state)` | 看最后一条消息有没有 `tool_calls` |
| 边 | `START → llm`，`tools → llm` | 构成工具调用循环 |
| 检查点 | `MemorySaver()` | 按 `config["configurable"]["thread_id"]` 保存消息历史 |

**Agent 如何决定用哪个工具**：LLM 依据三处信息自行选择——
① 系统提示词里的工具说明与选择规则（`prompts.py`）；
② 每个工具 docstring 描述的适用场景（`tools.py`）；
③ `bind_tools(tools)` 生成的 JSON Schema。

## 3. 一次 `/chat` 请求的执行过程

```mermaid
sequenceDiagram
    participant FE as Vue 前端
    participant API as FastAPI /chat
    participant G as LangGraph
    participant L as DeepSeek
    participant T as 工具

    FE->>API: POST {question, thread_id?}
    API->>G: get_state(config) 记录已有消息 ID
    API->>G: agent.invoke({messages:[user question]}, config)
    G->>L: SystemMessage + 历史消息 + 本轮问题
    L-->>G: AIMessage(tool_calls=[query_sql])
    G->>T: 执行 query_sql
    T-->>G: ToolMessage(查询结果文本)
    G->>L: 再次推理（带上工具结果）
    L-->>G: AIMessage(最终中文结论，无 tool_calls)
    G-->>API: result["messages"]（含历史）
    API->>API: 按消息 ID 挑出本轮新增消息，提取 answer / steps / chart
    API-->>FE: {answer, steps, chart, thread_id}
```

提取规则（`main.py`）：
- 调用前用 `agent.get_state(config)` 取出该会话已有消息的 ID 集合，调用后只保留 ID 不在其中的消息 —— **本轮新增消息**
- `answer` = 本轮最后一条消息的 `content`（必须是不带 `tool_calls` 的 `AIMessage`，否则返回 500）
- `steps` = 遍历本轮消息：`AIMessage.tool_calls` → `{type:"tool_call", tool, args}`；非图表的 `ToolMessage` → `{type:"tool_result", tool, output}`（输出截断 500 字）
- `chart` = 名称为 `create_chart` 且内容以 `{` 开头的 `ToolMessage`，解析为 `{chart_json: "..."}`；一轮多张图时保留最后一张

其他保护：
- `thread_id` 缺省时后端生成 `web-<uuid>` 并在响应中回传，前端后续追问沿用该值
- 同一 `thread_id` 的请求用进程内 `threading.Lock` 串行执行，避免交错写同一会话状态
- `config["recursion_limit"] = MAX_STEPS`（15）；超限抛 `GraphRecursionError`，接口转成中文 500 提示
- 模型异常、工具异常统一由 `try/except` 转成 `HTTPException(500)`

## 4. 三个工具的执行过程

### query_sql

```
sql 字符串
  → sqlite3.connect("file:.../ecommerce.db?mode=ro", uri=True)   # 第 1 层：只读连接
  → conn.set_authorizer(白名单)                                  # 第 2 层：只放行 SELECT/READ/FUNCTION/RECURSIVE
  → pd.read_sql_query(sql, conn)                                 # 第 3 层：驱动一次只执行一条语句
  → 最多展示 100 行 → df.to_string(index=False) → 超过 4000 字符截断
  → 被白名单拒绝 → "只允许执行查询语句（SELECT / WITH），已拒绝该操作。"
  → 其他异常   → "SQL 执行失败：<原因>"（回传给 LLM 让它自我修正）
```
`uri=True` 不可省略，否则 SQLite 会把 `file:...?mode=ro` 当成普通文件名。

三层里没有任何一层依赖「字符串前缀判断」，因此 `WITH x AS (SELECT 1) DELETE FROM orders`
这类绕过前缀的语句同样会被拒绝。

### run_pandas_code

```
code 字符串
  → ast.parse(code)                       # 语法错误直接返回中文提示
  → namespace = {pd, np, df, print}       # df 由 _load_orders_df() 从 orders 表读入
  → 若最后一条语句是 ast.Expr：exec 前面的语句 + eval 最后一行 → 得到 result
    否则：整体 exec，result 为 None
  → 返回 "print 输出：...\n\n结果：..."（超过 4000 字符截断）
```
- `print` 是**注入到本次命名空间**的函数，写入内存缓冲；**不修改全局 `sys.stdout`**，
  因此并发请求之间不会串台，也不会破坏服务自身的日志输出。
- 「最后一行是不是表达式」用 AST 判断，而不是字符串规则（`"=" not in line` 之类），
  所以 `df[df.quantity >= 3]`、多行表达式、结尾是 `for` 循环的代码都能正确执行。

### create_chart

```
code 字符串
  → namespace = {pd, np, df, px, go}
  → exec(code)
  → 取出 namespace["fig"]：没有 → 中文提示；不是 Figure → 中文提示
  → fig.to_json() → json.loads(parse_constant=None) 把 NaN/Infinity 转成 null
  → json.dumps(allow_nan=False) → {"chart_json": "<Figure JSON 字符串>"}
```
前端拿到后 `JSON.parse(chart_json)` 再交给 `Plotly.newPlot`。

## 5. 多轮对话记忆

```mermaid
flowchart TD
    A[请求 thread_id=abc] --> B[MemorySaver 按 thread_id 取历史]
    B --> C[llm_node: 系统提示 + 历史 + 新问题]
    C --> D[新消息追加并写回该 thread_id]
    D --> E[不同 thread_id 互相不可见]
```

- `thread_id` 由调用方传入；`/chat` 不传时由后端生成并在响应中回传，`agent.run()` 的默认值仍是 `"default"`（命令行单轮使用）。
- 记忆只在进程内存中，服务重启即丢失。
- 同一 `thread_id` 的并发请求在 `/chat` 里用进程内锁串行执行。

## 6. 数据在各模块间的流动

| 数据 | 产生方 | 消费方 | 形态 |
|---|---|---|---|
| 用户问题 | 前端 | `/chat` → `agent.invoke` | 字符串 → `HumanMessage` |
| 工具调用请求 | DeepSeek | `ToolNode` | `AIMessage.tool_calls[{name,args,id}]` |
| SQL 结果 / 分析结果 | 工具 | `llm_node`（下一轮推理） | `ToolMessage.content` 纯文本（≤4000 字符） |
| 图表 | `create_chart` | `/chat` → 前端 | `{"chart_json": "..."}` JSON 字符串 |
| 执行步骤 | `/chat` 遍历**本轮**消息 | 前端可折叠面板 | `steps[{type,tool,args|output}]` |
| 会话 ID | `/chat`（生成或沿用） | 前端保存并回传 | 字符串 |
| 会话历史 | `MemorySaver` | 下一次同 `thread_id` 的 `llm_node` | `messages` 列表 |

## 7. 前端结构

```
frontend/src/
  main.js                 挂载 App.vue，引入 style.css
  App.vue                 页面骨架 + 对话状态（messages / threadId / loading / error）
  api/chat.js             唯一的后端请求入口：postChat(question, threadId) + 错误信息转换
  components/
    MessageList.vue       消息列表 + 空状态 + 加载提示 + 自动滚到底部
    MessageItem.vue       单条消息：用户气泡 / Agent 回答（执行过程 + 图表 + 结论）
    ChartView.vue         解析 chart_json 并用 Plotly.newPlot 渲染，解析失败时显示提示
    ChatInput.vue         输入框 + 发送按钮，请求中禁用
  style.css               全局重置
```

数据流：`App.vue` 调 `postChat` → 后端返回 `{answer, steps, chart, thread_id}` →
`App.vue` 把 `thread_id` 存下来用于后续追问，并把结果 push 进 `messages` →
`MessageList` / `MessageItem` 展示，`ChartView` 负责画图。

前端通过 `fetch('http://localhost:8000/chat')` 调用后端；后端 CORS 只允许 `http://localhost:5173`。
