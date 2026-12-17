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

    FE->>API: POST {question, thread_id}
    API->>G: agent.invoke({messages:[user question]}, config)
    G->>L: SystemMessage + 历史消息 + 本轮问题
    L-->>G: AIMessage(tool_calls=[query_sql])
    G->>T: 执行 query_sql
    T-->>G: ToolMessage(查询结果文本)
    G->>L: 再次推理（带上工具结果）
    L-->>G: AIMessage(最终中文结论，无 tool_calls)
    G-->>API: result["messages"]
    API->>API: 从消息中提取 answer / steps / chart
    API-->>FE: {answer, steps, chart}
```

提取规则（`main.py`）：
- `answer` = 最后一条消息的 `content`
- `steps` = 遍历消息：`AIMessage.tool_calls` → `{type:"tool_call", tool, args}`；`ToolMessage`（非图表）→ `{type:"tool_result", tool, output}`（输出截断）
- `chart` = 名称为 `create_chart` 且内容以 `{` 开头的 `ToolMessage`，解析为 `{chart_json: "..."}`

## 4. 三个工具的执行过程

### query_sql

```
sql 字符串
  → 语句检查（只放行查询语句）
  → sqlite3.connect("file:.../ecommerce.db?mode=ro", uri=True)   # 只读连接
  → pd.read_sql_query(sql, conn)
  → df.to_string(index=False) 文本返回给 LLM
  → 异常时返回 "SQL 执行失败：..." 让模型自我修正
```
`uri=True` 不可省略，否则 SQLite 会把 `file:...?mode=ro` 当成普通文件名。

### run_pandas_code

```
code 字符串
  → namespace = {pd, np, df}          # df 由 _load_orders_df() 从 orders 表读入
  → 捕获 print 输出
  → 判断最后一行是否为「表达式」：是则 exec 前面的语句 + eval 最后一行；否则整体 exec
  → 返回 "print 输出：...\n\n结果：..."
```
`df` 每次调用都重新从数据库加载（1000 行）。

### create_chart

```
code 字符串
  → namespace = {pd, np, df, px, go}
  → exec(code)
  → 取出 namespace["fig"]（没有则返回中文提示）
  → fig.to_json() → {"chart_json": "<Figure JSON 字符串>"}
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

- `thread_id` 由调用方传入；`/chat` 的默认值为 `"default"`，`run()` 的默认值也是 `"default"`。
- 记忆只在进程内存中，服务重启即丢失。

## 6. 数据在各模块间的流动

| 数据 | 产生方 | 消费方 | 形态 |
|---|---|---|---|
| 用户问题 | 前端 | `/chat` → `agent.invoke` | 字符串 → `HumanMessage` |
| 工具调用请求 | DeepSeek | `ToolNode` | `AIMessage.tool_calls[{name,args,id}]` |
| SQL 结果 / 分析结果 | 工具 | `llm_node`（下一轮推理） | `ToolMessage.content` 纯文本 |
| 图表 | `create_chart` | `/chat` → 前端 | `{"chart_json": "..."}` JSON 字符串 |
| 执行步骤 | `/chat` 遍历消息 | 前端可折叠面板 | `steps[{type,tool,args|output}]` |
| 会话历史 | `MemorySaver` | 下一次同 `thread_id` 的 `llm_node` | `messages` 列表 |

## 7. 前端结构

```
frontend/src/
  main.js      挂载 App.vue，引入 style.css
  App.vue      聊天界面：输入框、消息列表、执行过程折叠面板、Plotly 渲染
  style.css    全局重置
```

前端通过 `fetch('http://localhost:8000/chat')` 调用后端；后端 CORS 只允许 `http://localhost:5173`。
