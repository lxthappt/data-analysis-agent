"""FastAPI 接口测试：请求校验、响应结构、多轮会话、后端异常。

使用 TestClient + 假模型，不请求真实 DeepSeek API。
"""
import pytest
from fastapi.testclient import TestClient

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


def test_backend_exception_returns_500(client, fake_llm):
    class Boom:
        def invoke(self, messages):
            raise RuntimeError("模拟模型接口失败")

    import agent.agent as agent_module
    fake_llm([("text", "不会走到这里")])
    agent_module.llm_with_tools = Boom()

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
