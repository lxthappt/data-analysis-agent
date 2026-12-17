"""FastAPI 接口测试：请求校验、响应结构、多轮会话、后端异常、失败恢复与并发。

使用 TestClient + 假模型，不请求真实 DeepSeek API。
"""
import threading
import time

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

import main as main_module


@pytest.fixture
def client():
    return TestClient(main_module.app)


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_normal_request(client, fake_llm):
    fake_llm([
        ("tool", "query_sql", {"sql": "SELECT category FROM orders LIMIT 1"}),
        ("text", "共有 5 个品类"),
    ])
    resp = client.post("/chat", json={"question": "有哪些品类？", "thread_id": "api-1"})
    assert resp.status_code == 200

    body = resp.json()
    assert body["answer"] == "共有 5 个品类"
    assert body["thread_id"] == "api-1"
    assert body["chart"] is None
    assert [s["type"] for s in body["steps"]] == ["tool_call", "tool_result"]
    assert body["steps"][0]["tool"] == "query_sql"
    assert "sql" in body["steps"][0]["args"]


def test_chart_is_returned_separately(client, fake_llm):
    fake_llm([
        ("tool", "create_chart", {"code": "fig = px.bar(df, x='category', y='quantity')"}),
        ("text", "图已生成"),
    ])
    body = client.post("/chat", json={"question": "画个图", "thread_id": "api-chart"}).json()

    assert body["chart"] is not None
    assert "chart_json" in body["chart"]
    # 图表不放进步骤里，避免 JSON 撑爆前端
    assert all(s["tool"] != "create_chart" or s["type"] == "tool_call" for s in body["steps"])


def test_thread_id_is_generated_when_missing(client, fake_llm):
    fake_llm([("text", "回答")])
    body = client.post("/chat", json={"question": "你好"}).json()
    assert body["thread_id"].startswith("web-")


def test_missing_question(client):
    assert client.post("/chat", json={}).status_code == 422


@pytest.mark.parametrize("question", ["", "   "])
def test_blank_question(client, question):
    assert client.post("/chat", json={"question": question}).status_code == 422


def test_too_long_question(client):
    assert client.post("/chat", json={"question": "x" * 3000}).status_code == 422


def test_backend_exception_returns_500(client, fake_llm, monkeypatch):
    class Boom:
        def invoke(self, messages):
            raise RuntimeError("模拟模型接口失败")

    import agent.agent as agent_module
    fake_llm([("text", "不会走到这里")])
    monkeypatch.setattr(agent_module, "llm_with_tools", Boom())   # 用 monkeypatch，测试结束后自动还原

    resp = client.post("/chat", json={"question": "你好", "thread_id": "api-boom"})
    assert resp.status_code == 500
    assert "模拟模型接口失败" in resp.json()["detail"]


def test_multi_turn_and_current_turn_only(client, fake_llm):
    """同一会话连续提问；第二次返回的步骤和图表只能来自本轮。"""
    fake_llm([
        ("tool", "query_sql", {"sql": "SELECT category FROM orders LIMIT 1"}),
        ("text", "第一轮答案"),
    ])
    first = client.post("/chat", json={"question": "问题一", "thread_id": "api-multi"}).json()
    assert [s["tool"] for s in first["steps"]] == ["query_sql", "query_sql"]

    fake_llm([
        ("tool", "create_chart", {"code": "fig = px.bar(df, x='category', y='quantity')"}),
        ("text", "第二轮答案"),
    ])
    second = client.post("/chat", json={"question": "问题二", "thread_id": "api-multi"}).json()

    assert second["answer"] == "第二轮答案"
    assert second["chart"] is not None
    # 关键：不能混入上一轮的 query_sql
    assert [s["tool"] for s in second["steps"]] == ["create_chart"]


def test_new_thread_does_not_inherit_context(client, fake_llm):
    """换了 thread_id 就是全新会话，模型看不到旧会话的内容。"""
    llm = fake_llm([("text", "答案A"), ("text", "答案B")])
    client.post("/chat", json={"question": "旧会话的问题", "thread_id": "api-old"})
    client.post("/chat", json={"question": "新会话的问题", "thread_id": "api-new"})

    contents = [m.content for m in llm.calls[1]]
    assert "旧会话的问题" not in contents
    assert "新会话的问题" in contents


# ---------------------------------------------------------------- 失败恢复与会话状态

def _assert_no_dangling_tool_calls(messages):
    """每条带 tool_calls 的 AIMessage 后面必须紧跟 ToolMessage，否则模型接口会报 400。"""
    for i, m in enumerate(messages):
        if isinstance(m, AIMessage) and m.tool_calls:
            nxt = messages[i + 1] if i + 1 < len(messages) else None
            assert isinstance(nxt, ToolMessage), f"第 {i} 条 AIMessage(tool_calls) 后面没有 ToolMessage"


def _thread_messages(thread_id):
    from agent.agent import agent, make_config
    return agent.get_state(make_config(thread_id)).values.get("messages", [])


def test_recursion_error_does_not_break_the_session(client, fake_llm):
    """一轮正常对话后触发步数上限：会话必须回滚，同一 thread_id 之后还能继续用。"""
    fake_llm([("text", "第一轮答案")])
    assert client.post("/chat", json={"question": "问题一", "thread_id": "rec-1"}).status_code == 200
    before = _thread_messages("rec-1")

    # 永远要求调工具 → 触发 GraphRecursionError
    fake_llm([("tool", "query_sql", {"sql": "SELECT 1"})])
    failed = client.post("/chat", json={"question": "问题二", "thread_id": "rec-1"})
    assert failed.status_code == 500
    assert "步骤超过上限" in failed.json()["detail"]

    # 状态回到调用前，没有悬空的 AIMessage(tool_calls)
    assert [m.id for m in _thread_messages("rec-1")] == [m.id for m in before]
    _assert_no_dangling_tool_calls(_thread_messages("rec-1"))

    # 同一 thread_id 再次提问可以正常完成
    fake_llm([("text", "第二轮答案")])
    ok = client.post("/chat", json={"question": "问题三", "thread_id": "rec-1"})
    assert ok.status_code == 200
    assert ok.json()["answer"] == "第二轮答案"


def test_llm_exception_does_not_pollute_session(client, fake_llm, monkeypatch):
    """模型接口抛异常时，本轮提问不能残留在会话里。"""
    import agent.agent as agent_module

    class Boom:
        def invoke(self, messages):
            raise RuntimeError("接口挂了")

    fake_llm([("text", "不会用到")])
    monkeypatch.setattr(agent_module, "llm_with_tools", Boom())

    failed = client.post("/chat", json={"question": "问题一", "thread_id": "boom-1"})
    assert failed.status_code == 500
    assert _thread_messages("boom-1") == []   # 本轮提问已回滚

    fake_llm([("text", "之后正常")])
    ok = client.post("/chat", json={"question": "问题二", "thread_id": "boom-1"})
    assert ok.status_code == 200 and ok.json()["answer"] == "之后正常"


# ---------------------------------------------------------------- 并发与锁

class SlowLLM:
    """记录同时在执行的模型调用数，用来验证同会话串行、跨会话并行。"""

    def __init__(self, delay=0.3):
        self.delay = delay
        self._lock = threading.Lock()
        self.current = 0
        self.max_concurrent = 0

    def invoke(self, messages):
        with self._lock:
            self.current += 1
            self.max_concurrent = max(self.max_concurrent, self.current)
        time.sleep(self.delay)
        with self._lock:
            self.current -= 1
        return AIMessage(content="ok")


def _run_parallel(client, payloads):
    results = {}

    def worker(i, body):
        results[i] = client.post("/chat", json=body).status_code

    threads = [threading.Thread(target=worker, args=(i, b)) for i, b in enumerate(payloads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_same_thread_requests_are_serialized(client, monkeypatch):
    import agent.agent as agent_module
    slow = SlowLLM()
    monkeypatch.setattr(agent_module, "llm_with_tools", slow)

    results = _run_parallel(client, [
        {"question": f"问题{i}", "thread_id": "same"} for i in range(3)
    ])
    assert set(results.values()) == {200}
    assert slow.max_concurrent == 1   # 同一会话严格串行


def test_different_threads_run_in_parallel(client, monkeypatch):
    import agent.agent as agent_module
    slow = SlowLLM()
    monkeypatch.setattr(agent_module, "llm_with_tools", slow)

    results = _run_parallel(client, [
        {"question": f"问题{i}", "thread_id": f"diff-{i}"} for i in range(3)
    ])
    assert set(results.values()) == {200}
    assert slow.max_concurrent > 1    # 不同会话互不阻塞


def test_locks_are_released_and_cleaned_up(client, fake_llm, monkeypatch):
    """请求结束后锁条目会被删除，不会随会话数无限增长；异常后锁也必须释放。"""
    fake_llm([("text", "答案")])
    for i in range(3):
        client.post("/chat", json={"question": "你好"})   # 不传 thread_id，每次新建会话

    assert main_module._locks == {}
    assert main_module._lock_users == {}

    # 异常路径：锁同样要释放
    import agent.agent as agent_module

    class Boom:
        def invoke(self, messages):
            raise RuntimeError("接口挂了")

    monkeypatch.setattr(agent_module, "llm_with_tools", Boom())
    assert client.post("/chat", json={"question": "你好", "thread_id": "lock-boom"}).status_code == 500
    assert main_module._locks == {}


# ---------------------------------------------------------------- 访问限制

def test_non_local_client_is_rejected(fake_llm):
    """非本机请求返回 403：即使有人用 --host 0.0.0.0 启动也不会对外暴露。"""
    fake_llm([("text", "答案")])
    remote = TestClient(main_module.app, client=("203.0.113.7", 12345))
    assert remote.post("/chat", json={"question": "你好"}).status_code == 403
    assert remote.get("/health").status_code == 403


# ---------------------------------------------------------------- 同轮中途崩溃 / 回滚降级 / 图表解析降级

class ToolThenCrash:
    """第一次调用要求调工具；第二次调用（已经拿到工具结果）抛异常，模拟同一轮中途崩溃。"""

    def __init__(self):
        self.calls = []

    def invoke(self, messages):
        self.calls.append(list(messages))
        if len(self.calls) == 1:
            return AIMessage(content="", tool_calls=[{
                "name": "query_sql",
                "args": {"sql": "SELECT category FROM orders LIMIT 1"},
                "id": "call-1",
            }])
        raise RuntimeError("模型在工具执行后崩溃")


def test_llm_crash_after_tool_call_recovers_session(client, fake_llm, monkeypatch):
    """工具已经执行过、随后同一轮的 LLM 调用崩溃：会话必须回滚且仍可继续使用。"""
    import agent.agent as agent_module

    # 先建立一轮正常会话，作为「不能被删掉的历史」
    fake_llm([("text", "第一轮答案")])
    assert client.post("/chat", json={"question": "问题一", "thread_id": "mid-crash"}).status_code == 200
    before = _thread_messages("mid-crash")

    crashing = ToolThenCrash()
    monkeypatch.setattr(agent_module, "llm_with_tools", crashing)
    failed = client.post("/chat", json={"question": "问题二", "thread_id": "mid-crash"})
    assert failed.status_code == 500
    assert "分析过程出错" in failed.json()["detail"]

    # 工具确实执行过：崩溃前的那次模型调用已经收到了 query_sql 的 ToolMessage
    assert len(crashing.calls) == 2
    assert any(isinstance(m, ToolMessage) and m.name == "query_sql" for m in crashing.calls[1])

    # 本轮新增的消息（含已执行的工具消息）被清理，之前的历史原样保留，且没有悬空 tool_calls
    after = _thread_messages("mid-crash")
    assert [m.id for m in after] == [m.id for m in before]
    _assert_no_dangling_tool_calls(after)

    # 同一个 thread_id 之后仍然可以正常对话
    fake_llm([("text", "第三轮答案")])
    ok = client.post("/chat", json={"question": "问题三", "thread_id": "mid-crash"})
    assert ok.status_code == 200
    assert ok.json()["answer"] == "第三轮答案"


def test_rollback_failure_adds_new_session_hint(client, fake_llm, monkeypatch):
    """回滚本身失败时：错误详情要提示用户开新会话，并且不能丢掉原始异常信息。"""
    import agent.agent as agent_module

    class Boom:
        def invoke(self, messages):
            raise RuntimeError("接口挂了")

    fake_llm([("text", "不会用到")])
    monkeypatch.setattr(agent_module, "llm_with_tools", Boom())

    # 让真实的 _rollback_turn 照常执行，只是底层的 update_state 抛异常 → 回滚失败
    def broken_update_state(*args, **kwargs):
        raise RuntimeError("模拟回滚失败")

    monkeypatch.setattr(main_module.agent, "update_state", broken_update_state)

    resp = client.post("/chat", json={"question": "你好", "thread_id": "rb-fail"})
    assert resp.status_code == 500

    detail = resp.json()["detail"]
    assert "点击「新会话」重新开始" in detail   # 降级提示
    assert "分析过程出错" in detail and "接口挂了" in detail   # 原始异常信息没有丢


def test_invalid_chart_json_falls_back_to_steps(client, fake_llm, monkeypatch):
    """图表工具返回非法 JSON 时降级成普通步骤，不应让整个请求失败。"""
    from agent.tools import create_chart

    original_func = create_chart.func
    # 内容以 { 开头会进入图表分支，但不是合法 JSON
    monkeypatch.setattr(create_chart, "func", lambda code: "{这不是合法 JSON")

    fake_llm([
        ("tool", "create_chart", {"code": "fig = px.bar(df, x='category')"}),
        ("text", "图表已生成"),
    ])
    resp = client.post("/chat", json={"question": "画个图", "thread_id": "bad-json"})
    assert resp.status_code == 200

    body = resp.json()
    assert body["answer"] == "图表已生成"
    assert body["chart"] is None   # 解析失败，不返回图表
    results = [s for s in body["steps"] if s["type"] == "tool_result" and s["tool"] == "create_chart"]
    assert len(results) == 1      # 降级成普通步骤
    assert "这不是合法 JSON" in results[0]["output"]

    # 还原工具后，正常的图表结果仍然走 chart 字段（原有逻辑不受影响）
    monkeypatch.setattr(create_chart, "func", original_func)
    fake_llm([
        ("tool", "create_chart", {"code": "fig = px.bar(df, x='category')"}),
        ("text", "图表已生成"),
    ])
    ok = client.post("/chat", json={"question": "再画一次", "thread_id": "bad-json-ok"})
    assert ok.status_code == 200
    assert ok.json()["chart"] is not None
    assert all(s["type"] != "tool_result" or s["tool"] != "create_chart" for s in ok.json()["steps"])
