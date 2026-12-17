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
- 同一 `thread_id` 的请求用进程内锁串行执行；锁按引用计数管理，请求全部结束后删除条目
- `config["recursion_limit"] = MAX_STEPS`（15）；超限抛 `GraphRecursionError`
- **失败回滚**：任何异常（步数超限、模型接口报错、模型没给出结论）都会先用
  `agent.update_state(config, {"messages": [RemoveMessage(...)]}, as_node="tools")`
  删掉本轮新增的消息，把会话恢复到调用前的状态，再返回 500。
  不这样做的话，会话里会残留一条没有对应 `ToolMessage` 的 `AIMessage(tool_calls)`，
  该 `thread_id` 之后的请求都会因消息序列不完整而失败。
- 非本机请求在中间件层直接返回 403（即使有人用 `--host 0.0.0.0` 启动）

## 4. 三个工具的执行过程

### query_sql

```
sql 字符串
  → sqlite3.connect("file:.../ecommerce.db?mode=ro", uri=True)   # 第 1 层：只读连接
  → conn.set_authorizer(白名单)                                  # 第 2 层：只放行 SELECT/READ/FUNCTION/RECURSIVE
  → conn.set_progress_handler(超时回调, 10000)                     # 超过 5 秒中断查询
  → cursor = conn.execute(statement)                             # 第 3 层：驱动一次只执行一条语句
  → cursor.description 为 None（REINDEX 等不返回结果集的语句）→ 统一拒绝
  → cursor.fetchmany(MAX_SQL_ROWS + 1)                           # 限量拉取，不物化完整结果集
  → pd.DataFrame.from_records(...) → to_string → 超过 4000 字符截断
  → 被拒绝 / 超时 → 统一中文提示；其他异常 → "SQL 执行失败：<原因>"（回传给 LLM 自我修正）
  → finally：清掉 progress handler 并关闭连接
```
`uri=True` 不可省略，否则 SQLite 会把 `file:...?mode=ro` 当成普通文件名。

三层里没有任何一层依赖「字符串前缀判断」，因此 `WITH x AS (SELECT 1) DELETE FROM orders`
这类绕过前缀的语句同样会被拒绝。

### run_pandas_code / create_chart（子进程执行）

```
code 字符串
  → sandbox.run_code(mode, code)
      → 复制 ecommerce.db 到临时目录（子进程用的是副本）
      → subprocess.Popen([python, "-I", sandbox.py], env 只含 PATH/HOME/LANG)
      → communicate(timeout=30)；超时 → killpg(SIGKILL) 杀掉整个进程组
      → 解析子进程返回的 JSON；子进程崩溃 → 返回「子进程异常退出（退出码 N）」
  → 子进程内：ast.parse → redirect_stdout 捕获全部输出（含 df.info()）
      → pandas 模式：最后一条是表达式则 exec 前面的语句 + eval 最后一行
      → chart 模式：校验 fig 是 Figure，NaN/Infinity 转 null 后序列化
  → 父进程拼接 "print 输出 / 结果"，超过 4000 字符截断
```
这样做的原因：线程 timeout 无法真正终止死循环；进程内 exec 会污染 `pd` 全局状态、
让代码拿到 API Key、并且 `df.info()` 这类输出无法捕获。**它仍然不是安全沙箱**，详见 README 的安全说明。

## 5. 多轮对话记忆

```mermaid
flowchart TD
    A[请求 thread_id=abc] --> B[MemorySaver 按 thread_id 取历史]
    B --> C[llm_node: 系统提示 + 历史 + 新问题]
    C --> D[新消息追加并写回该 thread_id]
    D --> E[不同 thread_id 互相不可见]
```

- `thread_id` 由调用方传入；`/chat` 不传时由后端生成并在响应中回传，`agent.run()` 的默认值仍是 `"default"`（命令行单轮使用）。
- 记忆只在进程内存中，服务重启即丢失；`MemorySaver` 没有会话淘汰机制。
- 同一 `thread_id` 的并发请求在 `/chat` 里用进程内锁串行执行（引用计数，用完即删）。
- 请求失败时会回滚本轮新增的消息，因此失败不会污染会话，也不会影响之前的历史。

## 6. 数据在各模块间的流动

| 数据 | 产生方 | 消费方 | 形态 |
|---|---|---|---|
| 用户问题 | 前端 | `/chat` → `agent.invoke` | 字符串 → `HumanMessage` |
| 工具调用请求 | DeepSeek | `ToolNode` | `AIMessage.tool_calls[{name,args,id}]` |
| SQL 结果 / 分析结果 | 工具 | `llm_node`（下一轮推理） | `ToolMessage.content` 纯文本（≤4000 字符） |
| 图表 | `create_chart`（子进程） | `/chat` → 前端 | `{"chart_json": "..."}` JSON 字符串 |
| 执行步骤 | `/chat` 遍历**本轮**消息 | 前端可折叠面板 | `steps[{type,tool,args|output}]` |
| 会话 ID | `/chat`（生成或沿用） | 前端保存并回传 | 字符串 |
| 会话历史 | `MemorySaver` | 下一次同 `thread_id` 的 `llm_node` | `messages` 列表（失败时回滚本轮新增部分） |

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

前端交互细节：
- `postChat` 用 `AbortController` 控制 120 秒超时，超时或网络失败都抛出可读的中文错误。
- 发送失败时保留用户问题并标记「发送失败」，错误栏提供「重试」按钮；重试复用原消息，不会重复提交。
- `ChatInput` 用 `keydown` + `isComposing` 判断，中文输入法组字时按回车不会提交。
- 提交前校验长度（2000 字，与后端一致），超长时提示并保留输入内容。
- `tool_result` 是字符串时直接展示原文（保留多行换行），只有对象（工具调用参数）才格式化成 JSON。

前端通过 `fetch('http://localhost:8000/chat')` 调用后端；后端 CORS 只允许 `http://localhost:5173`，且只接受本机请求。
