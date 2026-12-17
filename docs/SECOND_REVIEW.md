# 第二轮独立代码审查报告（SECOND_REVIEW）

> 本报告为独立、客观的第二轮工程审查结论。所有问题均基于当前优化分支实际源码、Git 提交历史、既有测试与本次独立编写的临时验证脚本实测结果，不直接采信第一轮自述报告。

---

## 1. 审查概况

- **审查分支**：`feat/data-analysis-agent-improvements`
- **审查 Commit**：`6fc6026f35451acb28526e9bf394e16a079a89d7`（简写 `6fc6026`；相对基线 `c50945b` 共 7 个优化提交）
- **审查时间**：2026-12-17
- **审查范围**：
  - 项目规范与文档：`AGENTS.md`、`docs/PROJECT_CONTEXT.md`、`docs/ARCHITECTURE.md`、`docs/PROJECT_AUDIT.md`、`README.md`、`requirements.txt`
  - 后端代码：`backend/main.py`、`backend/chat_cli.py`、`backend/agent/agent.py`、`backend/agent/tools.py`、`backend/agent/prompts.py`、`backend/db/init_db.py`
  - 前端代码：`frontend/package.json`、`frontend/vite.config.js`、`frontend/src/App.vue`、`frontend/src/api/chat.js`、`frontend/src/components/{ChartView,ChatInput,MessageItem,MessageList}.vue`
  - 自动化测试：`tests/conftest.py`、`tests/test_{sql,pandas,chart,agent,api}.py`
- **执行的正式测试与构建命令**：
  - `.venv/bin/pytest tests/ -v` → `56 passed, 1 warning in 1.90s`
  - `cd frontend && npm run build` → `vite v8.3.5` 构建通过（`dist/assets/index-oddc7ge2.js 4,756.13 kB | gzip: 1,455.13 kB`）
  - 临时独立验证脚本（存放于对话沙箱 `scratch/verify_review.py`，未污染正式仓库）：验证 SQL 绕过与边界、Pandas AST/输出捕获、LangGraph 错误后 `MemorySaver` 状态、FastAPI 并发与锁释放、`_locks` 增长，以及数据库 SHA-256 与行数一致性。

---

## 2. 第一轮问题复核

| # | 第一轮优化项 | 复核结论 | 说明与依据 |
|---|---|---|---|
| 1 | 修复 Agent 历史消息重复处理问题 | **已确认修复** | `backend/main.py` L104-105、L116 通过 `seen_ids` 过滤出 `new_messages`，`test_multi_turn_and_current_turn_only` 验证通过。（注：异常中断场景下的状态残留问题见新问题 **P1-1**） |
| 2 | 优化 Pandas 动态代码执行中的 stdout 并发问题 | **修复不完整** | 已移除全局 `sys.stdout` 替换，改用注入局部 `_print` 写 `io.StringIO`（6 线程 `print` 并发测试通过）；**但** `df.info()` 等直接写 `sys.stdout` 的调用仍会绕过 `_print` 打到服务端标准输出，工具返回空结果；`create_chart` 也未捕获 `print`。见 **P2-1**。 |
| 3 | 优化 Pandas 最后一行表达式的判断逻辑 | **已确认修复** | `backend/agent/tools.py` L114-129 改用 `ast.parse` + `ast.Expr` 判断，实测兼容 `>=`、多行表达式、分号表达式、`for` 循环、`0`/`False`/空 DataFrame 等。 |
| 4 | 限制工具输出长度 | **已确认修复** | `tools.py` 统一使用 `MAX_OUTPUT_CHARS = 4000` 和 `MAX_SQL_ROWS = 100`；`main.py` 截断前端 `steps` 输出至 500 字。（注：SQL 大结果集在截断前仍会全量读入内存，见 **P1-2**） |
| 5 | 优化 `thread_id` 会话标识管理 | **已确认修复** | `main.py` L97 在缺省时生成 `web-<uuid>` 并回传，前端 `App.vue` 保存并在「新会话」时重置为 `null`。 |
| 6 | 增加 SQL 只读控制和 SQLite authorizer | **已确认修复** | 只读 URI 连接 + `set_authorizer` 白名单 + 单语句执行对写操作、`ATTACH`/`DETACH`、`PRAGMA`（含表值函数 `pragma_table_info`/`pragma_database_list`）、注释绕过、`WITH ... INSERT/DELETE`、多语句均拦截成功，数据库 SHA-256 与行数不变。（另有 `REINDEX` / `load_extension` 提示不一致与查询超时缺失，见 **P1-2**、**P2-5**） |
| 7 | 增加同一会话的并发控制 | **已确认修复** | `/chat` 采用同步 `def`（在 AnyIO 线程池执行，实测不阻塞事件循环，并发下 `/health` 延迟 `0.001s`）；`_thread_lock(thread_id)` 配合 `with` 保证异常释放锁、同会话严格串行（`max_concurrent_same=1`）、跨会话并行（`max_concurrent_total=3`）。（锁字典无界增长见 **P2-2**） |
| 8 | 完善 API 异常处理和 LangGraph 递归步数限制 | **修复不完整** | `MAX_STEPS = 15` 与 `try/except GraphRecursionError` 已接入，**但**奇数步数上限在触发 `GraphRecursionError` 时会在 `MemorySaver` 留下悬空 `AIMessage(tool_calls)`，导致该 `thread_id` 后续请求全部报错 400/500（见 **P1-1**）。 |
| 9 | 增加 Plotly 图表数据校验 | **已确认修复** | `tools.py` L161-175 校验 `fig` 存在性与 `Figure` 类型，并将 `NaN`/`Infinity` 转为 `null` 后以 `allow_nan=False` 序列化。 |
| 10 | 扩充 pytest 测试 | **已确认修复（仍有缺口）** | 测试目录已规范化为 `tests/`，56 个用例全通过且不依赖真实 API；但缺少 API 并发、`GraphRecursionError` 接口与会话恢复等核心测试（见 **P2-6**）。 |
| 11 | 拆分 Vue 前端组件与交互完善 | **修复不完整** | 组件拆分与 `npm run build` 通过；但存在 `tool_result` 被 `JSON.stringify` 破坏多行格式、失败后问题丢失、无请求超时、未处理 IME 输入法回车等缺陷（见 **P2-3**、**P2-4**）。 |
| 12 | 新增项目文档 | **已确认修复** | `AGENTS.md`、`PROJECT_CONTEXT.md`、`ARCHITECTURE.md` 内容与真实代码基本一致，且如实披露了 Pandas 非沙箱边界。 |

---

## 3. 新发现的问题

### P0（严重安全问题）

#### [P0-1] `run_pandas_code` 与 `create_chart` 在宿主进程内以完整 `__builtins__` 执行 `exec`，可任意执行系统命令、窃取密钥并绕过 SQL 只读保护

- **涉及文件**：`backend/agent/tools.py` 第 101–129 行（`run_pandas_code`）、第 154–157 行（`create_chart`）
- **触发条件**：LLM 生成（或经提示词注入诱导生成）包含 `__import__`、`open` 等内建函数的 Python 代码。
- **原因与过程**：
  1. 两处 `exec(..., namespace)` 均未覆写 `__builtins__`，Python 会自动注入完整内建命名空间；
  2. 代码在 FastAPI 主进程工作线程内执行，共享环境变量（`.env` 中的 `DEEPSEEK_API_KEY`）、本地文件系统与全局模块对象（`pd`、`np`、`px`）；
  3. 实测 `run_pandas_code.invoke("pd.options.display.max_rows = 2\ndf.head(5)")` 会永久改变后续所有请求中的 `pd` 全局显示配置；同理，`__import__('sqlite3')` 或 `open()` 可直接以读写模式打开 `backend/data/ecommerce.db`，完全绕过 `query_sql` 的三层只读防护。
- **实际影响**：存在任意代码执行、密钥泄露、数据库被篡改/破坏及跨请求全局状态污染风险。
- **客观说明**：`README.md` 与 `docs/PROJECT_CONTEXT.md` 已明确声明本项目定位为「本地可信环境」个人学习项目，未将「生产级沙箱」列入第一轮范围。但从安全审查口径出发，只要存在非本地可信调用或提示词注入风险，该问题仍属 P0 级安全隐患。
- **推荐修复方向**：至少在文档基础上明确进程仅绑定 `127.0.0.1`、禁止对外部署；若需真正防御，应将代码执行迁移至无密钥环境变量、只读挂载/副本数据的独立超时子进程或容器中。

---

### P1（重要功能错误 / 严重并发或可靠性问题）

#### [P1-1] `GraphRecursionError` 导致 `MemorySaver` 残留悬空 `AIMessage(tool_calls)`，永久损坏当前会话（`thread_id`）

- **涉及文件**：`backend/agent/agent.py` 第 59–64 行（`MemorySaver`、`MAX_STEPS = 15`）；`backend/main.py` 第 100–115 行（`chat`）
- **触发条件**：任一会话（如用户已有成功对话、前端已保存 `thread_id` 的多轮会话）在某一轮工具调用达到 `MAX_STEPS = 15` 步上限触发 `GraphRecursionError`。
- **原因与过程**：
  1. LangGraph 每执行一个节点计 1 步。`MAX_STEPS = 15` 为奇数：第 1 步 `llm` → 第 2 步 `tools` → … → 第 14 步 `tools` → 第 15 步 `llm`；
  2. 第 15 步 `llm` 节点正常返回了带 `tool_calls` 的 `AIMessage`，**该消息已被 `MemorySaver` 持久化到对应 `thread_id` 的状态中**，随后条件边尝试跳转 `tools` 节点时超出 `recursion_limit=15`，抛出 `GraphRecursionError`；
  3. `main.py` 捕获异常并返回 HTTP 500 提示「请换一种问法再试」，但**未清理或回滚本轮未闭合状态**；
  4. 当用户在前端按提示「换一种问法」继续提问时，前端沿用同一个 `thread_id`，`llm_node` 会把 `[..., AIMessage(tool_calls=[...]), HumanMessage(...)]`（缺少对应的 `ToolMessage`）发送给 DeepSeek/OpenAI 接口，接口因违反消息序列协议直接返回 400 错误，**该会话永久不可用**。
  5. 同理，若本轮第 1 次或中途调用 LLM 抛出网络/接口异常，未得到答复的 `HumanMessage` / 半截工具消息也会永久残留在 `MemorySaver` 中。
- **实际影响**：多轮会话在触发步数上限后彻底卡死，与接口提示的「请换一种问法再试」矛盾。
- **复现与验证证据**：使用 `TestClient` 对 `/chat` 复现：
  - 第 1 次请求 `thread_id='t-brick'` 触发 `GraphRecursionError`，返回 `500: 分析步骤超过上限，模型可能反复调用了工具，请换一种问法再试。`
  - 此时检查 `agent.get_state(config)`，最后一条消息为 `AIMessage(tool_calls=[{'name': 'query_sql', ...}])`，无后续 `ToolMessage`。
  - 第 2 次在同一 `thread_id='t-brick'` 发起请求，模拟 OpenAI/DeepSeek 消息格式校验器直接报错：`500: 分析过程出错：400 Bad Request: An assistant message with tool_calls must be followed by tool messages (found HumanMessage at idx 17)`。
- **推荐修复方向**：在 `main.py` 调用 `agent.invoke` 前通过 `agent.get_state(config).config` 记录调用前快照/检查点配置；当发生 `GraphRecursionError` 或其他异常时，回滚该 `thread_id` 到调用前状态（或清理本轮新增的未闭合消息），再向前端返回错误。

#### [P1-2] `query_sql` 先全量拉取结果再截断，且 SQL 与 Python 执行均无超时与内存限制，易引发线程卡死或 OOM

- **涉及文件**：`backend/agent/tools.py` 第 75–87 行（`query_sql`）、第 120–129 行（`run_pandas_code`）、第 156–158 行（`create_chart`）
- **触发条件**：
  1. LLM 生成无限递归 CTE（`_ALLOWED_ACTIONS` 明确放行了 `sqlite3.SQLITE_RECURSIVE`），如 `WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT * FROM c`；
  2. LLM 生成大表多表笛卡尔积，如 `SELECT * FROM orders a, orders b, orders c`；
  3. LLM 生成包含死循环（`while True: pass`）或超大数组分配的 Python 代码。
- **原因与过程**：
  1. `query_sql` 直接调用 `pd.read_sql_query(statement, conn)` 把完整查询结果集物化为内存 DataFrame 后，才在 Python 侧切片 `df.head(MAX_SQL_ROWS)`，且未注册 `conn.set_progress_handler` 超时回调；
  2. `run_pandas_code` 与 `create_chart` 在 FastAPI 线程池线程中同步执行 `exec`，无执行超时与内存上限；一旦死循环，该工作线程将被永久占死，且会永久持有 `_thread_lock(thread_id)`，使该会话及（累积至 AnyIO 默认 40 线程上限后）整个服务丧失响应能力。
- **实际影响**：单次异常查询或代码即可令会话锁死、线程池耗尽或进程内存溢出。
- **推荐修复方向**：SQL 侧改用 `cursor.execute(statement)` + `fetchmany(MAX_SQL_ROWS + 1)` 避免全量物化，并设置 `conn.set_progress_handler` 控制单条 SQL 最大执行时间；Python 侧尽量迁移至带 `timeout` 的独立子进程执行。

---

### P2（一般功能缺陷 / 边界情况 / 测试覆盖不足）

#### [P2-1] `run_pandas_code` 无法捕获 `df.info()` 等直接写入 `sys.stdout` 的输出，`create_chart` 未隔离 `print`

- **涉及文件**：`backend/agent/tools.py` 第 106–112 行（`run_pandas_code`）、第 154–157 行（`create_chart`）
- **触发条件**：代码调用 `df.info()`、`print(..., file=sys.stdout)`，或在 `create_chart` 中调用 `print()`。
- **原因与过程**：`run_pandas_code` 仅向局部命名空间注入了 `_print` 函数，未拦截标准输出流；而 Pandas `df.info()` 默认写入 `sys.stdout`。
- **验证证据**：实测 `run_pandas_code.invoke("df.info()")` 将表结构直接输出至后端进程 `sys.stdout`，而工具向 LLM 返回 `'代码执行完成（无输出）'`；`create_chart.invoke("print('hello')\nfig = ...")` 同样将 `'hello'` 直接打印到服务端 `sys.stdout`。
- **推荐修复方向**：在系统提示词中明确 `df.info()` 需传 `buf` 或改用 `df.dtypes`/`df.describe()`，或者改为子进程执行后统一捕获子进程 `stdout`。

#### [P2-2] `_locks` 锁字典与 `MemorySaver` 会话存储无界增长，缺少淘汰机制

- **涉及文件**：`backend/main.py` 第 29–35 行（`_locks`）；`backend/agent/agent.py` 第 59 行（`MemorySaver`）
- **触发条件**：持续有新请求到达（尤其是未携带 `thread_id` 自动生成 `web-<uuid>`，或用户刷新页面/点击「新会话」）。
- **原因与过程**：`_locks.setdefault(thread_id, threading.Lock())` 与 `MemorySaver` 均只在内存中追加，没有任何 TTL、容量上限或清理逻辑。
- **验证证据**：实测连续发起 5 次缺省 `thread_id` 的 `/chat` 请求，`_locks` 条目数量从 4 增至 9，且请求结束后不释放。
- **推荐修复方向**：将 `_locks` 改为引用计数或随会话淘汰一并清理，并为 `MemorySaver`（或外部轻量存储）增加最大会话数限制/LRU 淘汰。

#### [P2-3] 前端 `MessageItem.vue` 对 `tool_result` 文本使用 `JSON.stringify`，导致多行表格显示为单行转义字符串

- **涉及文件**：`frontend/src/components/MessageItem.vue` 第 9–11 行、第 29 行
- **触发条件**：`query_sql` 或 `run_pandas_code` 返回多行结果，用户在前端展开「执行过程」折叠面板。
- **原因与过程**：第 29 行写为 `<pre>{{ formatJson(s.type === 'tool_call' ? s.args : s.output) }}</pre>`，`formatJson` 无条件调用 `JSON.stringify(value, null, 2)`。当 `s.output` 为包含 `\n` 的字符串时，输出被包上双引号且换行符被转义为字面量 `\n`。
- **实际影响**：执行过程中的 SQL 查询表与 Pandas 统计表挤在单行里，影响可读性与答辩/演示效果。
- **推荐修复方向**：仅对对象类型（如 `s.args`）调用 `formatJson`，字符串类型 `s.output` 直接在 `<pre>` 中展示原文。

#### [P2-4] 前端错误处理丢失用户输入、无请求超时控制、未处理中文输入法回车（IME）及前端长度预校验

- **涉及文件**：`frontend/src/App.vue` 第 17–41 行；`frontend/src/api/chat.js` 第 12–31 行；`frontend/src/components/ChatInput.vue` 第 22–28 行
- **原因与过程**：
  1. `App.vue` 在 `await postChat(...)` 之前已执行 `input.value = ''` 并向 `messages` 压入用户气泡；一旦后端返回 500 或网络中断，用户问题既不能一键重发也不在输入框中，消息列表留下无回复的悬空用户消息；
  2. `App.vue` 未限制输入长度（后端 `ChatRequest` 限制 2000 字），超长提交时 `readError` 会直接把 Pydantic 英文报错展示给用户；
  3. `api/chat.js` 的 `fetch` 没有 `AbortController` 超时机制，后端卡死时前端 `loading` 会一直锁定输入与「新会话」按钮；
  4. `ChatInput.vue` 使用 `@keyup.enter="submit"` 且未检查 `e.isComposing`，使用中文输入法按回车确认英文字母/候选词时会直接提交半截问题。
- **推荐修复方向**：失败时恢复输入框内容或标记该条消息失败可重试；`fetch` 增加超时控制（如 60s–120s）；`ChatInput.vue` 改用 `@keydown.enter` 并过滤 `e.isComposing`。

#### [P2-5] `query_sql` 对 `REINDEX` 与 `load_extension` 的拦截提示未走统一的中文安全拒绝对话

- **涉及文件**：`backend/agent/tools.py` 第 66–80 行
- **触发条件**：执行 `REINDEX` / `REINDEX orders` 或 `SELECT load_extension('/tmp/x.so')`。
- **原因与过程**：
  1. 实测在无用户自定义索引的只读 `ecommerce.db` 上，`conn.execute("REINDEX")` 未触发非白名单 `authorizer` 拒绝且 `cursor.description` 为 `None`，导致 `pd.read_sql_query` 抛出 `TypeError: 'NoneType' object is not iterable`，返回 `'SQL 执行失败：\'NoneType\' object is not iterable'`；
  2. `SELECT load_extension(...)` 在未启用扩展加载的 `sqlite3` 连接上触发原生 `OperationalError: not authorized` 而未经过 `denied.append(...)`，同样回显英文底层错误而非统一的中文提示。
- **实际影响**：虽均未修改数据库（`mode=ro` 仍保证只读），但违背「错误信息统一为中文、不回显底层驱动细节」的设计目标。
- **推荐修复方向**：补充 `SQLITE_REINDEX` 等白名单外的语句检查或改用 `cursor.execute` 检查 `cursor.description is None`，并将包含 `not authorized` 的安全错误统一归入中文拒绝提示。

#### [P2-6] 自动化测试存在关键覆盖盲区（API 并发、异常恢复、接口级步数超限、边界 SQL/Pandas）

- **涉及文件**：`tests/test_api.py`、`tests/test_agent.py`、`tests/test_sql.py`、`tests/test_pandas.py`、`tests/test_chart.py`
- **具体缺口**：
  1. **缺少 API 并发测试**：`test_api.py` 未测试 `_thread_lock` 的同会话串行、跨会话并行与异常释放锁行为；
  2. **`main.py` 关键分支未测试**：`except GraphRecursionError`（L108-112）、`not isinstance(last, AIMessage) or last.tool_calls`（L118-120）、`create_chart` 失败回退入 `steps`（L79-84）、单轮多张图保留最后一张、`STEP_OUTPUT_CHARS` 截断均无测试；
  3. **Mock 写法隐患**：`tests/test_api.py` 第 76 行直接赋值 `agent_module.llm_with_tools = Boom()` 而非通过 `monkeypatch.setattr`，实际依赖前一行 `fake_llm` 的副作用才得以在测试结束后恢复；
  4. **边界用例缺口**：缺少 `GraphRecursionError` 之后同一 `thread_id` 继续对话测试、表值 `pragma_*` / SQL 注释绕过、`df.info()`、`create_chart` 语法错误等用例。

---

### P3（性能、可维护性或体验改进建议）

#### [P3-1] `/health` 改为 `async def` 与预校验语法可减少无谓线程池与 DB 读取开销
- **涉及文件**：`backend/main.py` 第 128–130 行；`backend/agent/tools.py` 第 101–115 行、第 150–157 行
- **说明**：`/health` 当前为同步 `def`，若 40 个 AnyIO 工作线程全被慢请求占满，健康检查也会排队；`run_pandas_code` 和 `create_chart` 可先做 `ast.parse(code)` 再调用 `_load_orders_df()`，避免语法错误时白读一遍 `orders` 表。

#### [P3-2] `ChartView.vue` 未捕获 `Plotly.newPlot` 异步 Promise 拒绝，且 `plotly.js-dist` 全量打包 4.76 MB
- **涉及文件**：`frontend/src/components/ChartView.vue` 第 18 行；`frontend/package.json` 第 12 行
- **说明**：`Plotly.newPlot(...)` 返回 Promise，仅靠外层同步 `try/catch` 无法捕获异步渲染失败，建议补充 `.catch(...)`；构建产物 `4,756.13 kB`（已记录于文档已知限制）。

#### [P3-3] `DB_PATH` 建议用 `Path.as_uri()` 构造 SQLite URI，`main.py` 可规范 `AIMessage.content` 与空白 `thread_id` 处理
- **涉及文件**：`backend/agent/tools.py` 第 41、61 行；`backend/main.py` 第 97、122 行
- **说明**：若项目所在目录包含 `#` 或 `?`，`f"file:{DB_PATH}?mode=ro"` 拼接会破坏 URI 解析；`main.py` 第 97 行未对纯空白 `thread_id`（如 `"   "`）做 strip 归一化。

---

## 4. 测试与验证结果

| 验证项 | 命令 / 方式 | 结果 | 备注 |
|---|---|---|---|
| 后端自动化测试 | `.venv/bin/pytest tests/ -v` | **56 passed, 1 warning (1.90s)** | 全量使用假模型 `ScriptedLLM` |
| 前端生产构建 | `cd frontend && npm run build` | **构建成功 (1.11s)** | 产物 `4,756.13 kB`，有 chunk > 500 kB 警告 |
| SQL 绕过与边界实测 | `scratch/verify_review.py` | **大多数阻断有效，2 处异常提示不一致** | `pragma_table_info` / `pragma_database_list` / `pragma_compile_options` / 注释绕过 / `WITH...INSERT` / `ATTACH` / `DETACH` / `VACUUM` / `ANALYZE` / `REPLACE` / `BEGIN` / `SAVEPOINT` 均被拒绝；数据库 SHA-256 与 1000 行不变；`REINDEX` 报 `NoneType` 错误，`load_extension` 报英文 `not authorized` |
| Pandas/Chart 边界实测 | `scratch/verify_review.py` + 独立 python 命令 | **AST 修复有效，存在全局污染与 `df.info()` 漏捕获** | `0`/`False`/空 df/分号表达式/末尾注释/函数/列表推导均正常；`df.info()` 与 `create_chart` 中的 `print` 输出直达服务端控制台；`pd.options.display.max_rows` 跨调用污染已复现 |
| LangGraph 异常状态实测 | `scratch/verify_review.py` + `TestClient` | **复现 P1-1 会话永久损坏** | `GraphRecursionError` 后 `MemorySaver` 留有 1 条悬空 `AIMessage(tool_calls)`，同一 `thread_id` 下次请求必报 500/400 |
| FastAPI 异步与并发实测 | `scratch/verify_review.py` (`httpx.AsyncClient` + `ASGITransport`) | **串行/并行与不阻塞事件循环均符合预期** | 4 个并发 `/chat`（每请求睡 0.25s）总耗时 `0.598s`，同 `thread_id` 最大并发 `1`，跨 `thread_id` 最大并发 `3`，并发期间 `/health` 延迟 `0.001s`；异常后锁正确释放；`_locks` 5 次无 ID 请求后从 4 增至 9 |

---

## 5. 工程质量评价

- **架构合理性（良好）**：坚持单 Agent + 3 工具循环 + FastAPI + Vue 3 极简架构，未引入过度抽象，与项目个人学习/求职展示定位高度匹配。
- **后端代码质量（中等偏上）**：结构清晰、注释克制且解释了关键「为什么」（如 `uri=True`、`seen_ids`、不替换全局 `sys.stdout`），但 `tools.py` 边界异常收敛与 `main.py` 错误回滚仍有缺口。
- **Agent 工作流可靠性（存在关键缺陷）**：正常与常见工具报错闭环良好，但 `MAX_STEPS = 15` 触发 `GraphRecursionError` 后会导致 `MemorySaver` 状态损坏（**P1-1**），严重影响多轮会话可靠性。
- **SQL 安全性（良好）**：只读 URI + `set_authorizer` 白名单 + 单语句执行三层防护扎实，未依赖脆弱前缀正则，破坏性操作与表值 `PRAGMA` 均无法修改或越权读取；主要短板是缺乏大结果集流式拉取限制与查询超时（**P1-2**）。
- **Pandas 执行安全性（仅限可信本地环境）**：AST 表达式判定与局部 `_print` 显著改善了正确性与 `print` 并发隔离；但未限制 `__builtins__`、共享全局模块且无超时/内存隔离（**P0-1**、**P1-2**、**P2-1**），严格意义上不具备安全沙箱能力。
- **并发处理（基本合理，有资源上限隐患）**：同步 `def` 路由配合线程池 + 按 `thread_id` 加锁成功避免了阻塞事件循环并保障了同会话串行，但缺少锁与内存会话的清理机制（**P2-2**）。
- **前端交互（可用但细节不足）**：组件职责划分合理、基本交互闭环完整，但 `tool_result` 格式渲染（**P2-3**）、失败恢复、请求超时与 IME 回车处理（**P2-4**）有明显改进空间。
- **自动化测试质量（中等）**：相比优化前已有明显提升，56 个用例均有真实行为断言而非敷衍检查类型；但完全缺失 API 并发测试与关键异常路径（`GraphRecursionError` 接口响应与恢复）覆盖（**P2-6**）。

---

## 6. 合并建议

**结论：修复后合并**

**依据**：
1. 第一轮优化总体方向正确，保留了原有简洁架构，SQL 只读防护、Pandas AST 判定、图表 JSON 校验、同会话锁保护等核心改动已收到实效，56 项已有 pytest 与前端构建均通过；
2. 但本次审查复现并确认了 **1 个会直接损坏多轮会话的 P1 功能缺陷（`P1-1`：`GraphRecursionError` 导致 `MemorySaver` 残留悬空 `AIMessage(tool_calls)` 进而永久阻塞该 `thread_id`）**，以及 **SQL 大结果集/无限递归/Python 死循环缺少超时与流式截断的 P1 可靠性隐患（`P1-2`）**；
3. 此外，前端执行过程表格被 `JSON.stringify` 破坏格式（`P2-3`）、失败丢失输入/无超时/IME 回车误触（`P2-4`）及并发/异常恢复测试缺失（`P2-6`）也较影响实际演示体验；
4. 建议在当前分支优先修复 `P1-1`（至少在异常时回滚或重置本轮损坏状态）与 `P2-3`/`P2-4`、补齐 `P1-2` SQL 行数/超时保护及对应回归测试后，再合并入 `main`（关于 `P0-1` 的进程内 `exec`，若继续保持「仅本地可信演示」定位，需确保不对外暴露并知悉共享进程风险；若要对外部署则必须先做子进程/容器隔离）。

---

## 7. 本次仍然无法验证的事项

1. **真实 DeepSeek API 端到端联调**：遵循「自动化审查不依赖真实外部 API 与密钥」规则，本次未请求真实 DeepSeek 接口，真实模型的工具选择稳定性、线上 429/超时响应与多轮追问效果需人工联调验证。
2. **真实浏览器（含无头 Chrome）端到端交互**：本次通过代码审查与 `npm run build` 验证前端，未启动服务在浏览器中实测 Plotly DOM 渲染、错误提示展示及中文输入法 IME 交互。
3. **`backend/chat_cli.py` 命令行交互脚本**：该脚本依赖真实 `DEEPSEEK_API_KEY` 与终端交互输入，本次未执行。
