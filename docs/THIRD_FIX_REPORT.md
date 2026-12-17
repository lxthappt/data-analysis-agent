# 第三轮针对性修复报告（THIRD_FIX_REPORT）

- 修复分支：`fix/data-analysis-agent-review-fixes`（基于 `feat/data-analysis-agent-improvements` @ `6fc6026`）
- 依据：`docs/SECOND_REVIEW.md`（第二轮独立审查）
- 日期：2026-12-17
- 原则：保留现有架构，只修复审查确认的问题；每项修复都有可复现的回归测试

---

## 1. 修复概览

| 问题 | 修复状态 | 验证方式 |
|---|---|---|
| P0-1 动态代码执行安全边界 | **部分处理** | 子进程隔离 + 应用层仅本机访问 + 文档如实说明；非安全沙箱，macOS 内存上限不生效 |
| P1-1 GraphRecursionError 后会话损坏 | **已修复** | `tests/test_api.py::test_recursion_error_does_not_break_the_session` |
| P1-2 SQL 结果限制与执行超时 | **已修复** | `tests/test_sql.py` 超时、限量拉取、连接可复用、数据库未变 |
| P1-2 Python 动态执行资源限制 | **部分处理** | 独立子进程 + 30 秒超时终止；内存上限仅 Linux 生效 |
| P2-1 Pandas / 图表输出捕获 | **已修复** | `df.info()`、多行 print、create_chart 内 print 的测试 |
| P2-2 会话与锁资源清理 | **部分处理** | 锁改为引用计数用完即删；`MemorySaver` 无会话淘汰（已记录限制） |
| P2-3 前端 tool_result 显示格式 | **已修复** | 无头 Chrome 实测：4 行文本、无字面量 `\n` |
| P2-4 前端交互边界 | **已修复** | 无头 Chrome 实测：失败保留 + 重试、IME 回车、长度校验；Node 脚本验证 fetch 超时 |
| P2-5 SQL 安全错误提示统一 | **已修复** | REINDEX / load_extension / VACUUM / ANALYZE 统一中文提示测试 |
| P2-6 核心测试覆盖 | **已完成** | 用例从 56 增至 80，新增并发、失败恢复、超时、沙箱行为 |

审查报告中的 P3 三项（`/health` 改 async、`ChartView` Promise 捕获、`DB_PATH` 用 `as_uri()`）本次未处理，属可选优化。

---

## 2. 修改文件清单

| 文件 | 类型 | 修改内容 |
|---|---|---|
| `backend/agent/sandbox.py` | 新增 | 子进程执行：超时终止进程组、最小环境变量、数据库副本、stdout 捕获、尽力而为的内存上限 |
| `backend/agent/tools.py` | 修改 | SQL 改 `cursor` + `fetchmany` + `progress handler` 超时；非查询语句与 `not authorized` 统一提示；Pandas / 图表改为调用子进程 |
| `backend/main.py` | 修改 | 失败回滚（`update_state` + `RemoveMessage`）；锁改引用计数；非本机请求 403 |
| `frontend/src/components/MessageItem.vue` | 修改 | 字符串直接展示、对象才 JSON 化；用户消息增加「发送失败」标记 |
| `frontend/src/components/ChatInput.vue` | 修改 | `keydown` + `isComposing` / `keyCode 229`，输入法组字回车不提交 |
| `frontend/src/api/chat.js` | 修改 | `AbortController` 120 秒超时；错误文案更简洁 |
| `frontend/src/App.vue` | 修改 | 失败保留消息并可重试（复用原消息，不重复提交）；2000 字长度校验 |
| `tests/test_sql.py` / `test_pandas.py` / `test_chart.py` / `test_api.py` | 修改 | 新增超时、限量、统一提示、子进程行为、失败恢复、并发、锁清理、本机限制用例 |
| `AGENTS.md` | 修改 | 增加「动态代码必须走子进程」「失败必须回滚」「不得把子进程描述成沙箱」三条规则 |
| `README.md`、`docs/PROJECT_CONTEXT.md`、`docs/ARCHITECTURE.md` | 修改 | 安全边界、已知限制、工具执行流程、测试覆盖同步为当前实际 |
| `docs/SECOND_REVIEW.md` | 新增（纳入版本管理） | 第二轮审查报告原文 |

未新增任何第三方依赖（`requirements.txt` 与 `package.json` 本轮无变化）。

---

## 3. 每个问题的具体修复方案

### P0-1 动态 Python 代码执行安全边界 —— 部分处理

1. **子进程执行**（见 P1-2 Python）：代码不再在服务进程内 `exec`。
2. **仅本机访问**：`main.py` 增加中间件，非本机来源的请求直接 403；
   README 启动命令显式写 `--host 127.0.0.1`（uvicorn 默认值也是它）。
3. **文档如实说明**：README「安全设计」、`PROJECT_CONTEXT` 第 11 节、`AGENTS.md` 均明确
   **子进程不是安全沙箱**，并写明禁止对外部署。

没有做的事：没有删除 `__builtins__` 冒充沙箱，也没有引入容器方案。

### P1-1 GraphRecursionError 后会话状态损坏 —— 已修复

- 复现确认：递归上限后 `MemorySaver` 残留 16 条消息，最后一条是悬空的 `AIMessage(tool_calls)`；
  同一 `thread_id` 下次请求因消息序列不合法而失败。
- 修复：`main.py::_rollback_turn` 在**所有异常路径**（步数超限、模型异常、模型没给出结论）
  用 `agent.update_state(config, {"messages": [RemoveMessage(id=...)]}, as_node="tools")`
  删除本轮新增的消息，把会话恢复到调用前状态。
- 关键细节：`as_node="tools"` 是必需的。`update_state` 会执行该节点的写入器，
  若让 LangGraph 自行推断（通常是 `llm`），会顺带执行条件边 `should_continue`，
  在消息被删空时抛 `IndexError`（实测发现并修正）。`tools` 节点没有条件边，回滚不会触发任何路由。
- 代价：回滚失败时（极少见）会在错误提示里追加「请点击新会话重新开始」，不静默吞掉问题。

### P1-2 SQL 结果限制与执行超时 —— 已修复

- 不再 `pd.read_sql_query` 全量物化：`conn.execute()` → `cursor.fetchmany(MAX_SQL_ROWS + 1)`，
  多取一行用于判断截断；列名取自 `cursor.description`，返回结构与字段类型不变。
- 执行时间：`conn.set_progress_handler(回调, 10000)`，超过 5 秒返回非 0 中断查询；
  `finally` 中清除回调并关闭连接。
- 实测：无限递归 CTE 因限量拉取直接快速返回；必须全量计算的
  `SELECT COUNT(*) FROM orders a, orders b, orders c` 在 5.0 秒被中断，之后普通查询正常，数据库未变。

### P1-2 Python 动态执行资源限制 —— 部分处理

- `run_pandas_code` / `create_chart` 改为 `sandbox.run_code(mode, code)`：
  `subprocess.Popen([sys.executable, "-I", sandbox.py], env=仅 PATH/HOME/LANG, start_new_session=True)`，
  `communicate(timeout=30)`，超时后 `os.killpg(SIGKILL)` 杀掉整个进程组（不是线程 timeout）。
- 子进程使用数据库**副本**，读取 df 后原库不受 SQL 层面的写入影响。
- 内存上限：`resource.setrlimit(RLIMIT_AS, 1GB)`，**macOS 上系统拒绝设置，不生效**（已实测），
  仅 Linux 有效；因此 macOS 上只有超时保护。
- 子进程崩溃（`os._exit`）返回「子进程异常退出（退出码 N）」，不影响后续请求。

### P2-1 Pandas / 图表输出捕获 —— 已修复

子进程内用 `contextlib.redirect_stdout` 统一捕获，`df.info()`、多行 `print`、
`create_chart` 里的 `print` 都能拿到，且不会再写到服务端控制台。
因为是子进程单线程，不存在第一轮遇到的「替换全局 stdout 导致并发串台」问题。

### P2-2 会话与锁资源清理 —— 部分处理

- 锁：改为引用计数的上下文管理器 `_thread_lock`，请求全部结束后删除条目；
  仍有请求持有或等待时绝不删除，同会话串行保证不变。
- `MemorySaver`：确认其提供 `delete_thread`，但没有可靠且安全的淘汰策略
  （淘汰正在使用或用户仍持有的会话会带来上下文丢失），**未实现会话淘汰**，已记录为已知限制。

### P2-3 前端 tool_result 显示格式 —— 已修复

`formatValue`：字符串直接返回原文，只有对象才 `JSON.stringify`。
实测 SQL 结果显示为 4 行、无字面量 `\n`。

### P2-4 前端交互边界 —— 已修复

1. 失败保留：用户问题保留在列表并标记「发送失败」，错误栏出现「重试」按钮；
   重试复用原消息，**不会重复提交**（实测用户气泡始终为 1 条）。
2. `fetch` 增加 `AbortController`，120 秒超时后抛出明确提示并恢复 loading（Node 脚本实测 1.5 秒版按预期中断）。
3. 输入法：`keydown` + `isComposing` / `keyCode 229`，组字回车不提交（实测）。
4. 长度校验：与后端一致的 2000 字，超长时提示并保留输入（实测 2001 字拦截、2000 字放行）。

### P2-5 SQL 安全错误提示统一 —— 已修复

- `cursor.description is None`（REINDEX 等不返回结果集的语句）→ 统一拒绝提示。
- 包含 `not authorized` 的原生错误（`load_extension`）→ 统一拒绝提示。
- 普通 SQL 语法错误仍返回 `SQL 执行失败：<原因>`，保留 LLM 自我修正能力。

### P2-6 核心测试覆盖 —— 已完成

新增：API 同会话串行 / 跨会话并行、异常后锁释放、锁清理、递归上限后同会话恢复、
模型异常不污染会话、非本机 403、SQL 超时与限量拉取、统一拒绝提示、
子进程超时 / 崩溃 / 密钥不可见 / 全局状态不污染、图表内 print 不泄漏。
同时把审查指出的直接赋值 Mock 改为 `monkeypatch.setattr`。

---

## 4. 每项修复对应的测试

| 修复 | 测试 |
|---|---|
| P1-1 会话回滚 | `test_recursion_error_does_not_break_the_session`、`test_llm_exception_does_not_pollute_session` |
| P1-2 SQL 超时 / 限量 | `test_slow_query_is_interrupted`、`test_large_result_is_not_fully_materialized`、`test_result_row_limit*` |
| P1-2 Python 子进程 | `test_infinite_loop_is_terminated`、`test_child_crash_is_reported`、`test_api_key_is_not_visible_in_child`、`test_global_state_is_not_polluted_across_calls` |
| P2-1 输出捕获 | `test_df_info_output_is_captured`、`test_multiline_output_keeps_line_breaks`、`test_print_in_chart_does_not_leak_to_server_stdout` |
| P2-2 锁清理 | `test_locks_are_released_and_cleaned_up`、`test_same_thread_requests_are_serialized`、`test_different_threads_run_in_parallel` |
| P2-5 统一提示 | `test_security_rejection_message_is_unified` |
| P0-1 仅本机 | `test_non_local_client_is_rejected` |
| P2-3 / P2-4 前端 | 无自动化测试框架；用无头 Chrome 实测（见第 6 节） |

---

## 5. pytest 完整结果

```
$ .venv/bin/python -m pytest tests/ -v
80 passed, 1 warning in 17.43s
```

用例分布（`pytest --collect-only` 实测）：`test_sql.py` 26、`test_pandas.py` 20、`test_chart.py` 11、
`test_agent.py` 6、`test_api.py` 17，合计 80。

唯一的 warning 来自第三方库（starlette TestClient 对 anyio 的弃用别名），与本项目代码无关。

---

## 6. 前端构建与手动验证结果

| 项目 | 方式 | 结果 |
|---|---|---|
| 生产构建 | `cd frontend && npm run build` | 通过（`✓ built in 1.05s`，产物约 4.76 MB，含 chunk 体积警告） |
| tool_result 多行显示 | 无头 Chrome + DevTools | 通过：4 行、无字面量 `\n` |
| 失败保留与重试 | 无头 Chrome（停后端 → 提问 → 拉起后端 → 点重试） | 通过：错误提示 + 「发送失败」标记 + 重试成功，用户气泡始终 1 条 |
| 输入法回车 | 无头 Chrome（`isComposing: true` 的 keydown） | 通过：组字回车不提交，普通回车提交 |
| 输入长度校验 | 无头 Chrome | 通过：2001 字拦截并提示、2000 字放行 |
| fetch 超时 | Node 脚本 + 挂起服务端（临时把超时改为 1.5 秒） | 通过：按预期中断并返回中文提示 |
| 真实 DeepSeek 多轮联调 | uvicorn + curl / 浏览器 | 通过：SQL 分析、多轮追问正常，服务日志无异常 |

数据库校验：`backend/data/ecommerce.db` 的 SHA-256 前缀 `e4ecb9dddd8adaf2` 与优化前基线一致，1000 行未变。

---

## 7. Git 分支和 commit 信息

- 基线：`feat/data-analysis-agent-improvements` @ `6fc6026`（与第二轮审查的 commit 一致，无更新版本）
- 修复分支：`fix/data-analysis-agent-review-fixes`，未合并 `main`，`main` 仍为 `c50945b`
- 提交：

| commit | 内容 |
|---|---|
| `96d5ea6` | fix: 动态代码改子进程执行、SQL 限量与超时、异常后会话回滚 |
| `ce017f8` | test: 覆盖失败恢复、并发、超时与沙箱行为 |
| `9439a6c` | fix(frontend): 修复工具结果显示、失败恢复、超时与输入法回车 |
| （本报告所在提交） | docs: 更新安全边界与上下文文档，新增第三轮修复报告 |

- 推送：未推送（远程代理不可用，见第 8 节）。可执行：
  `git push -u origin fix/data-analysis-agent-review-fixes`
- 工作区：干净；未提交 `.env`、API Key 或数据库文件。

---

## 8. 尚未解决的问题

1. **不是安全沙箱**：子进程隔离只解决资源与状态问题，代码仍可以读写本机文件、访问网络、启动进程。
2. **内存上限在 macOS 上不生效**（系统拒绝 `setrlimit`），只有 30 秒超时保护；Linux 上有效。
3. **`MemorySaver` 无会话淘汰**：长期运行会持续占用内存；锁泄漏已修复。
4. **数据库副本不能防文件操作**：只能防止通过 SQLite 连接写入影响原库，代码仍可直接改文件。
5. **P3 三项未处理**：`/health` 改 async、`ChartView` 捕获 `Plotly.newPlot` 的 Promise 拒绝、`DB_PATH` 用 `Path.as_uri()`。
6. **前端没有自动化测试**：本轮用无头 Chrome 手动验证；如需长期保障，需要引入前端测试框架（会新增依赖）。
7. **远程推送未完成**：代理返回 `CONNECT tunnel failed, 502`，未修改远程配置。

---

## 9. 安全边界和已知限制

- 定位：**本地可信环境下的个人学习 / 演示项目**。
- **禁止**将当前版本部署为面向不可信用户的公网服务。
- 服务只接受本机请求（中间件 403 + 启动参数 `--host 127.0.0.1`）。
- SQL 只读保护三层 + 5 秒超时；动态代码子进程 30 秒超时、无 API Key、用数据库副本。
- 对外部署前必须做真正的隔离：独立进程 + 无密钥环境 + 文件系统隔离 + 资源限制 + 超时。

---

## 10. 是否建议进入下一轮独立审查

**结论：可以进入下一轮审查。**

依据：第二轮确认的 P1-1（会话损坏）、P1-2（SQL 超时与限量、Python 死循环）、P2-1、P2-3、P2-4、P2-5
已实际修复并有回归测试；P2-6 的并发与失败恢复覆盖已补齐；80 个用例与前端构建全部通过；
原有功能与接口格式未变；未引入新依赖；架构仍为单 Agent + 三工具。

需要在下一轮重点确认的部分处理项：P0-1 / P1-2（Python）的隔离强度与 macOS 内存限制、
P2-2 的 `MemorySaver` 会话增长，以及前端缺少自动化测试这一点。
