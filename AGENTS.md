# AGENTS.md —— 项目级 Agent 工作规则

> 本文件只规定「如何正确地参与本项目开发」，不重复介绍项目功能。
> 项目是什么、有哪些功能，见 [docs/PROJECT_CONTEXT.md](docs/PROJECT_CONTEXT.md)。

## 0. 开工前必读（强制）

任何 Agent 在本项目动手之前，必须按顺序读完：

1. `AGENTS.md`（本文件）
2. `docs/PROJECT_CONTEXT.md`（项目现状、运行方式、已知问题）
3. `docs/ARCHITECTURE.md`（架构与数据流）

如果任务涉及具体模块，还必须继续读对应的**源代码**和**测试代码**。
不允许只凭 README 或文件名推断实现。

## 1. 项目定位

个人学习 + 求职展示用的**本地数据分析 Agent**：用户用自然语言提问，Agent 选择 SQL / Pandas / Plotly 工具完成分析并给出中文结论。

它**不是**生产级产品，不追求企业级架构。评价标准是：真实可运行、结构清晰、自己能讲清楚。

## 2. 技术栈（不要擅自更换）

- 后端：Python 3.11 · FastAPI · Pydantic · Uvicorn
- Agent：LangChain · LangGraph（单 Agent + 工具调用循环，**不要改成多 Agent**）
- 大模型：DeepSeek `deepseek-chat`（OpenAI 兼容接口）
- 数据：Pandas · NumPy · Plotly · SQLite
- 前端：Vue 3 · Vite · plotly.js
- 测试：pytest（后端）· `npm run build`（前端）

## 3. 代码修改原则

1. **保留现有项目**：在现有代码上改，不新建替代项目，不无理由重写整个模块。
2. **最小改动**：每一行改动都要能追溯到明确的需求或缺陷。不顺手重构、不顺手改格式、不清理无关死代码（发现问题可以指出，但不要擅自删）。
3. **不删功能**：已实现且可用的功能不得删除或退化。
4. **控制复杂度**：不为「将来可能」的需求加抽象层；不为了用新技术而用新技术。
5. **不扩大范围**：本项目明确不做的事（见 `docs/PROJECT_CONTEXT.md` 的「范围边界」）不要顺手加进来。
6. **不引入新依赖**：确有需要时，先说明理由，并同步更新 `requirements.txt` / `package.json`。
7. **接口稳定**：`POST /chat` 的字段名和语义是前后端契约，改动必须同步前端和测试。
8. **动态代码必须走子进程**：`run_pandas_code` / `create_chart` 的代码执行统一由
   `backend/agent/sandbox.py` 在子进程里完成，**不要改回服务进程内 `exec`**（无法真正超时、
   会污染全局状态、会让代码拿到 API Key）。新增类似能力时沿用同一套隔离方式。
9. **失败必须回滚会话**：`/chat` 里任何异常路径都要调用 `_rollback_turn`，
   否则会留下悬空的 `AIMessage(tool_calls)`，该 `thread_id` 之后将无法使用。
10. **不得把子进程执行描述成安全沙箱**：它不是，文档里必须如实说明（见 README 安全说明）。

## 4. 修改代码前必须做的事

1. 确认工作区状态：`git status`、`git diff`，不得覆盖用户未提交的修改（禁止 `git reset --hard`、`git clean`、擅自 `stash`）。
2. 确认当前不在 `main` 上直接开发，应在独立分支上工作。
3. 读懂要改的模块的**真实代码**和**现有测试**，先说清楚：原代码有什么问题、为什么必须改、改完解决了什么。
4. 涉及安全、数据库、接口契约的改动，先写能复现问题的验证，再改代码。

## 5. 测试要求

- 后端改动必须能通过 `pytest tests/ -v`（在项目根目录执行）。
- 新增/修复的缺陷，必须有对应测试覆盖。
- **自动化测试禁止依赖真实 DeepSeek API**。Agent 层测试用假模型替换 `agent.agent.llm_with_tools`；需要真实模型的验证必须标为「手动测试」。
- 破坏性 SQL 的测试必须验证**数据库内容确实没变**（比对行数 / 文件摘要）。
- 前端改动必须能通过 `npm run build`。
- 不允许为了让测试通过而删测试或降低断言强度。

## 6. Git 提交规范

- 提交信息用中文，格式 `类型: 简短描述`，类型取 `feat` / `fix` / `test` / `docs` / `refactor` / `chore`。
- 按实际内容分阶段提交，不把所有改动塞进一个提交。
- 提交前检查：`git status`、`git diff --check`。
- 严禁提交 `.env`、API Key、`.venv/`、`reference/`、`node_modules/`、`backend/data/*.db`。
- 禁止 `git push --force`、禁止改写已有提交历史、禁止未经用户确认合并 `main`。

## 7. 文档维护要求

改动完成后，只更新**受本次变更影响**的文档，不要整篇重写：

| 变更类型 | 需要更新的文件 |
|---|---|
| 架构、节点、数据流 | `docs/ARCHITECTURE.md` |
| 功能、运行方式、依赖、已知问题、开发状态 | `docs/PROJECT_CONTEXT.md` |
| 开发规范、测试要求 | `AGENTS.md` |
| 面向使用者的功能、启动方式、API、安全说明 | `README.md` |

## 8. 禁止事项

- 禁止把未经验证的功能写成「已支持」（README、功能列表、勾选框都不行）。
- 禁止把 `run_pandas_code` 描述为「安全沙箱」——它不是，见 `docs/PROJECT_CONTEXT.md` 的安全说明。
- 禁止为了增加工作量而制造优化内容。
- 禁止在未经说明的情况下改动示例数据库的生成逻辑或表结构（提示词、工具、测试都依赖 `orders` 表的字段名）。
