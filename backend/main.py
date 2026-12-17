"""FastAPI 入口：把 Agent 包装成 /chat 接口。"""
import json
import threading
import uuid
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langchain_core.messages import AIMessage, RemoveMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, Field, field_validator

from agent.agent import agent, make_config

app = FastAPI(title="数据分析 Agent")

# CORS：允许 Vue3 开发服务器（默认 5173 端口）跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 本项目会在子进程里执行模型生成的 Python 代码，只适合本地可信环境。
# uvicorn 默认只监听 127.0.0.1；这里再加一道应用层限制，
# 即使有人用 --host 0.0.0.0 启动，非本机请求也会被拒绝。
# "testclient" 是 pytest 的 TestClient 使用的伪地址。
_LOCAL_CLIENTS = {"127.0.0.1", "::1", "localhost", "testclient"}


@app.middleware("http")
async def _local_only(request: Request, call_next):
    host = request.client.host if request.client else None
    if host not in _LOCAL_CLIENTS:
        return JSONResponse({"detail": "本服务只允许本机访问。"}, status_code=403)
    return await call_next(request)


# 工具输出给前端看的最大长度（完整内容已经给过 LLM，这里只是展示）
STEP_OUTPUT_CHARS = 500

# 同一 thread_id 的请求排队执行，避免两个请求交错写同一个会话状态。
# 用引用计数管理锁：还有请求持有或等待时绝不删除，没人用时删除，避免字典无限增长。
_locks: dict[str, threading.Lock] = {}
_lock_users: dict[str, int] = {}
_locks_guard = threading.Lock()


@contextmanager
def _thread_lock(thread_id: str):
    with _locks_guard:
        lock = _locks.setdefault(thread_id, threading.Lock())
        _lock_users[thread_id] = _lock_users.get(thread_id, 0) + 1
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _locks_guard:
            _lock_users[thread_id] -= 1
            if _lock_users[thread_id] == 0:
                del _lock_users[thread_id]
                del _locks[thread_id]


class ChatRequest(BaseModel):
    """请求体：问题 + 会话 ID。"""
    question: str = Field(..., min_length=1, max_length=2000)
    thread_id: str | None = Field(None, max_length=100)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("问题不能为空")
        return v


class ChatResponse(BaseModel):
    """响应体：答案 + 执行过程 + 图表 + 实际使用的会话 ID。"""
    answer: str
    steps: list[dict]
    chart: dict | None
    thread_id: str


def _extract_turn(messages) -> tuple[list[dict], dict | None]:
    """从「本轮新增的消息」中提取执行步骤和图表。

    只处理本轮消息，所以返回的步骤和图表一定对应当前这次提问。
    """
    steps: list[dict] = []
    chart = None
    for m in messages:
        if isinstance(m, AIMessage) and m.tool_calls:
            # LLM 这轮想调工具 → 记下「调了什么、传了什么参数」
            for tc in m.tool_calls:
                steps.append({
                    "type": "tool_call",
                    "tool": tc["name"],
                    "args": tc.get("args", {}),
                })
        elif isinstance(m, ToolMessage):
            output = m.content if isinstance(m.content, str) else str(m.content)
            # 图表工具的结果单独拎出来，不放步骤里（避免 JSON 撑爆前端）
            if m.name == "create_chart" and output.startswith("{"):
                try:
                    chart = json.loads(output)
                except json.JSONDecodeError:
                    steps.append({"type": "tool_result", "tool": m.name, "output": output[:STEP_OUTPUT_CHARS]})
            else:
                steps.append({
                    "type": "tool_result",
                    "tool": m.name,
                    "output": output[:STEP_OUTPUT_CHARS],   # 截断，只给前端看前 500 字
                })
    return steps, chart


def _rollback_turn(config: dict, seen_ids: set) -> bool:
    """把本轮新增的消息从会话里删掉，恢复到调用前的状态。

    MemorySaver 没有回滚接口，但 checkpointer 支持 update_state，
    用 RemoveMessage 就能精确删掉本轮新增的消息，之前的多轮历史不受影响。

    as_node="tools" 是必须的：update_state 会执行该节点的写入器，
    如果让 LangGraph 自己推断（多半是 "llm"），就会顺带执行条件边 should_continue，
    在消息被删空时直接抛 IndexError。tools 节点没有条件边，回滚不会触发任何路由。

    返回是否回滚成功。
    """
    try:
        current = agent.get_state(config).values.get("messages", [])
        added = [m for m in current if m.id not in seen_ids]
        if added:
            agent.update_state(
                config,
                {"messages": [RemoveMessage(id=m.id) for m in added]},
                as_node="tools",
            )
        return True
    except Exception:
        return False


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    """核心接口：接收问题，返回答案 + 图表 + 执行过程。"""
    # 没传 thread_id 就新建一个独立会话，并把 ID 回传给前端，后续追问沿用它
    thread_id = req.thread_id or f"web-{uuid.uuid4().hex[:12]}"
    config = make_config(thread_id)

    with _thread_lock(thread_id):
        # 记录调用前已有的消息 ID：checkpointer 里存的是整个会话的历史，
        # 之后只挑出本轮新增的消息，避免把上一轮的步骤和图表返回给前端。
        history = agent.get_state(config).values.get("messages", [])
        seen_ids = {m.id for m in history}

        def fail(message: str) -> HTTPException:
            """回滚本轮消息后再返回错误；回滚失败时明确告诉用户需要新开会话。"""
            if not _rollback_turn(config, seen_ids):
                message += "（会话状态未能清理，请点击「新会话」重新开始。）"
            return HTTPException(status_code=500, detail=message)

        try:
            result = agent.invoke({"messages": [("user", req.question)]}, config=config)
        except GraphRecursionError:
            # 触发步数上限时，会话里会留下一条没有对应 ToolMessage 的 AIMessage(tool_calls)，
            # 不清理的话这个 thread_id 之后的请求都会因为消息序列不完整而失败。
            raise fail("分析步骤超过上限，模型可能反复调用了工具，请换一种问法再试。")
        except Exception as e:
            # 模型接口报错时，本轮的提问也会残留在会话里，同样需要回滚
            raise fail(f"分析过程出错：{str(e)[:200]}")

        new_messages = [m for m in result["messages"] if m.id not in seen_ids]
        last = new_messages[-1] if new_messages else None
        if not isinstance(last, AIMessage) or last.tool_calls:
            # 正常情况下本轮最后一条一定是「不带工具调用的 AIMessage」，否则说明模型没给出结论
            raise fail("模型没有给出最终结论，请重试。")

        answer = last.content  # 本轮最后一条消息就是最终答案
        steps, chart = _extract_turn(new_messages)

    return ChatResponse(answer=answer, steps=steps, chart=chart, thread_id=thread_id)


@app.get("/health")
def health():
    return {"status": "ok"}
