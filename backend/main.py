"""FastAPI 入口：把 Agent 包装成 /chat 接口。"""
import json
import threading
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.messages import AIMessage, ToolMessage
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

# 工具输出给前端看的最大长度（完整内容已经给过 LLM，这里只是展示）
STEP_OUTPUT_CHARS = 500

# 同一 thread_id 的请求排队执行，避免两个请求交错写同一个会话状态。
# 进程内简单实现即可，本项目是本地单进程服务，不需要分布式锁。
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _thread_lock(thread_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(thread_id, threading.Lock())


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


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    """核心接口：接收问题，返回答案 + 图表 + 执行过程。"""
    # 没传 thread_id 就新建一个独立会话，并把 ID 回传给前端，后续追问沿用它
    thread_id = req.thread_id or f"web-{uuid.uuid4().hex[:12]}"
    config = make_config(thread_id)

    with _thread_lock(thread_id):
        try:
            # 记录调用前已有的消息 ID：checkpointer 里存的是整个会话的历史，
            # 之后只挑出本轮新增的消息，避免把上一轮的步骤和图表返回给前端。
            history = agent.get_state(config).values.get("messages", [])
            seen_ids = {m.id for m in history}

            result = agent.invoke({"messages": [("user", req.question)]}, config=config)
        except GraphRecursionError:
            raise HTTPException(
                status_code=500,
                detail="分析步骤超过上限，模型可能反复调用了工具，请换一种问法再试。",
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"分析过程出错：{str(e)[:200]}")

    new_messages = [m for m in result["messages"] if m.id not in seen_ids]
    last = new_messages[-1] if new_messages else None
    if not isinstance(last, AIMessage) or last.tool_calls:
        # 正常情况下本轮最后一条一定是「不带工具调用的 AIMessage」，否则说明模型没给出结论
        raise HTTPException(status_code=500, detail="模型没有给出最终结论，请重试。")

    answer = last.content  # 本轮最后一条消息就是最终答案
    steps, chart = _extract_turn(new_messages)

    return ChatResponse(answer=answer, steps=steps, chart=chart, thread_id=thread_id)


@app.get("/health")
def health():
    return {"status": "ok"}
