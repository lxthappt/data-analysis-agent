# 项目上下文（PROJECT_CONTEXT）

> 本文件记录项目的**真实状态**，供后续 Agent 和开发者快速接手。
> 内容以实际代码和运行结果为准，不从 README 推断。
> 审查过程与问题清单见 [PROJECT_AUDIT.md](PROJECT_AUDIT.md)；开发规范见 [../AGENTS.md](../AGENTS.md)。

## 1. 项目背景与目标

个人项目：用自然语言驱动电商订单数据分析，展示 LangChain / LangGraph / FastAPI / Vue 3 的完整应用能力。
目标是「真实可运行、结构清晰、自己能讲明白」，而不是功能堆砌。

## 2. 当前实际实现的功能

| 功能 | 状态 | 实现位置 |
|---|---|---|
| SQL 查询工具（只读 + 5 秒超时 + 限量拉取） | 已实现 | `backend/agent/tools.py::query_sql` |
| Pandas 分析工具（子进程执行） | 已实现 | `tools.py::run_pandas_code` + `agent/sandbox.py` |
| Plotly 图表工具（子进程执行） | 已实现 | `tools.py::create_chart` + `agent/sandbox.py` |
| LangGraph 单 Agent + 工具循环（最多 15 步） | 已实现 | `backend/agent/agent.py` |
| 多轮对话记忆（内存） | 已实现 | `agent.py` 的 `MemorySaver` + `thread_id` |
| 会话 ID 自动生成并回传前端 | 已实现 | `main.py`（缺省时生成 `web-<uuid>`） |
| 同一会话并发请求串行保护（引用计数，用完即删） | 已实现 | `main.py` |
| 请求失败后回滚本轮消息，会话不被损坏 | 已实现 | `main.py::_rollback_turn` |
| 仅允许本机访问（非本机 403） | 已实现 | `main.py` 中间件 |
| `POST /chat`（答案 + 本轮步骤 + 图表 + thread_id） | 已实现 | `backend/main.py` |
| `GET /health` | 已实现 | `backend/main.py` |
| 命令行单轮问答 | 已实现 | `backend/chat_cli.py` |
| Vue 聊天界面（输入 / 消息 / 执行过程 / 图表 / 新会话 / 失败重试 / 超时 / 输入法） | 已实现 | `frontend/src/` |
| 示例数据库生成脚本 | 已实现 | `backend/db/init_db.py` |
| 后端自动化测试（80 个用例，不依赖真实 API） | 已实现 | `tests/` |

## 3. 技术栈与版本（实际安装版本）

| 层次 | 技术 | 版本 |
|---|---|---|
| 语言 | Python | 3.11.1 |
| Agent | langgraph / langchain / langchain-openai | 1.2.11 / 1.4.2 / 1.6.2 |
| 后端 | fastapi / uvicorn / pydantic / python-dotenv | 0.141.1 / 0.53.0 / 2.13.5 / 1.2.3 |
| 数据 | pandas / numpy / plotly | 3.0.6 / 2.4.6 / 7.1.0 |
| 数据库 | SQLite（标准库 `sqlite3`） | — |
| 前端 | vue / vite / @vitejs/plugin-vue / plotly.js-dist | 3.5.x / 8.3.x / 6.0.x / 4.1.x |
| 测试 | pytest / httpx | 9.1.1 / 0.28.1 |

## 4. 目录结构与模块职责

```
backend/
  main.py            FastAPI 入口；/chat 调 agent.invoke 后只从本轮新增消息中提取答案、步骤、图表
  chat_cli.py        命令行脚本：input 一个问题 → 打印答案（单轮）
  agent/
    agent.py         创建 LLM、绑定工具、组装 StateGraph、编译并挂 MemorySaver；导出 agent、run()、make_config()
    prompts.py       SYSTEM_PROMPT：工具说明、orders 表字段、工具选择规则
    tools.py         三个 @tool；DB_PATH 指向 backend/data/ecommerce.db
    sandbox.py       在独立子进程里执行模型生成的代码（超时、环境变量隔离、数据库副本、输出捕获）
  db/init_db.py      固定随机种子生成 1000 行 orders 表（可重复执行，每次重建）
  data/ecommerce.db  由 init_db.py 生成，.gitignore 忽略
frontend/
  src/App.vue        页面骨架与对话状态
  src/api/chat.js    后端请求封装
  src/components/    MessageList / MessageItem / ChartView / ChatInput
tests/               pytest 用例（conftest.py 提供路径、数据库检查、假模型）
docs/                项目文档
AGENTS.md            Agent 开发规范
```

## 5. 运行方式（均已实际验证）

```bash
# 0) 安装依赖
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1) 配置密钥
cp .env.example .env        # 填入 DEEPSEEK_API_KEY

# 2) 生成示例数据库（在 backend 目录下）
cd backend && python db/init_db.py

# 3) 启动后端（必须在 backend 目录下，main.py 用的是 `from agent.agent import agent`）
uvicorn main:app --reload --port 8000

# 4) 启动前端
cd ../frontend && npm install && npm run dev     # http://localhost:5173

# 5) 测试（在项目根目录）
pytest tests/ -v
```

## 6. 环境变量

| 变量 | 必填 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | 是 | DeepSeek 平台密钥。`agent.py` 在**导入时**读取，缺失会导致导入失败 |

`.env` 已被 `.gitignore` 忽略；`.env.example` 是模板，不含真实密钥。

## 7. 数据说明

- 表名 `orders`，1000 行，字段：`order_id, order_date, category, quantity, price, customer_id, region`
- 品类：电子产品 / 服饰 / 家居 / 食品 / 美妆；地区：华东 / 华南 / 华北 / 西南 / 东北
- 日期范围：2024 年内；金额口径：`quantity * price`
- 随机种子固定为 42，重跑 `init_db.py` 得到的数据一致（测试依赖这一点）

## 8. 当前已知问题

- 第一轮审查的问题见 [PROJECT_AUDIT.md](PROJECT_AUDIT.md)，第二轮见 [SECOND_REVIEW.md](SECOND_REVIEW.md)，
  第三轮修复结果见 [THIRD_FIX_REPORT.md](THIRD_FIX_REPORT.md)。
- 第二轮确认的 P0-1、P1-1、P1-2（SQL）、P1-2（Python）、P2-1、P2-2（锁）、P2-3、P2-4、P2-5、P2-6 均已处理，
  其中 P0-1 与 P1-2（Python）为**部分处理**（子进程隔离，但不是安全沙箱，macOS 上内存上限不生效）。
- 仍然存在的限制见本文件第 9 节、第 11 节与 README 的「已知限制」。

## 9. 尚未完成 / 范围边界

**明确不做**（本次及当前阶段）：CSV/Excel 上传、多数据源、MySQL/PostgreSQL、多 Agent、RAG/向量库、MCP、Redis、Docker 微服务、登录鉴权、生产级代码沙箱、复杂前端动效、SSE 流式输出。

**未来可考虑**：会话持久化（SQLite checkpointer）、流式输出、图表按需引入减小体积。

## 10. 重要技术决策

| 决策 | 原因 |
|---|---|
| 单 Agent + 工具循环，不做多 Agent | 场景单一，多 Agent 只会增加复杂度 |
| `MemorySaver` 而非持久化 checkpointer | 本地演示够用，避免引入存储依赖 |
| SQL 安全靠 SQLite 自身能力（只读连接等），不引第三方框架 | 依赖少、可解释 |
| 图表通过 `fig.to_json()` 传给前端，前端用 plotly.js 渲染 | 避免后端出图片，前后端职责清晰 |
| 后端 `/chat` 用同步 `def`（FastAPI 线程池执行） | 逻辑简单；并发通过线程池获得 |
| 前端不引入 UI 框架 | 只做基本交互，避免体积和学习成本 |

## 11. 安全说明（必须如实描述）

- **SQL**：只读保护有效（只读连接 + authorizer 白名单 + 单语句 + 5 秒超时），破坏性语句无法改动数据库（已实测）。
- **Pandas / 图表工具**：代码在独立子进程执行（`backend/agent/sandbox.py`），
  解决了死循环占死线程、跨请求污染全局状态、进程内拿到 API Key、通过 SQLite 连接改库这几类问题，
  但**仍然不是安全沙箱**：
  - 代码以同一系统用户运行，可读写本机文件（含 `.env`）、访问网络、再启动进程；
  - 内存上限依赖 `setrlimit`，**macOS 上不生效**，仅 Linux 有效；
  - 数据库副本只能防「通过 SQLite 连接写入」，不能防直接文件操作。
- 服务只允许本机访问：应用层中间件对非本机请求返回 403；启动命令显式使用 `--host 127.0.0.1`。
- **禁止把当前版本部署为面向不可信用户的公网服务。** 对外部署前必须做真正的隔离
  （独立进程 + 无密钥环境 + 文件系统隔离 + 资源限制 + 超时）。

## 12. 当前开发状态

- 第三轮修复分支 `fix/data-analysis-agent-review-fixes`（基于 `6fc6026`），尚未合并 `main`。
- 后端：子进程执行、SQL 限量与超时、失败回滚、锁引用计数、仅本机访问均已实现并有回归测试。
- 测试：`pytest tests/ -v` → 80 passed；前端 `npm run build` 通过。
- 手动验证：真实 DeepSeek API 多轮联调、无头 Chrome 验证多行结果显示、失败保留与重试、
  输入法回车、长度校验；fetch 超时用独立 Node 脚本验证。这些都不在自动化测试里。
- 尚未实施：P3 项（`/health` 改 async、`ChartView` 的 Promise 捕获、`DB_PATH` 用 `as_uri()`）、
  `MemorySaver` 会话淘汰（无可靠且安全的方案，已记录为限制）。
