"""Agent 层测试：全部使用假模型，不请求真实 DeepSeek API。"""
import pytest
from langchain_core.messages import ToolMessage
from langgraph.errors import GraphRecursionError

from agent.agent import agent, make_config


def test_answers_directly(fake_llm):
    llm = fake_llm([("text", "直接回答")])
    result = agent.invoke({"messages": [("user", "你好")]}, config=make_config("t-direct"))
    assert result["messages"][-1].content == "直接回答"
    assert len(llm.calls) == 1


def test_tool_call_loop(fake_llm):
    """模型先要求调工具，工具执行完再回到模型给出结论。"""
    llm = fake_llm([
        ("tool", "query_sql", {"sql": "SELECT category FROM orders LIMIT 1"}),
        ("text", "查询完成"),
    ])
    result = agent.invoke({"messages": [("user", "有哪些品类？")]}, config=make_config("t-tool"))

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert tool_messages[0].name == "query_sql"
    assert "家居" in tool_messages[0].content or "电子产品" in tool_messages[0].content
    assert result["messages"][-1].content == "查询完成"
    assert len(llm.calls) == 2   # 调工具前一次，拿到结果后一次


def test_tool_failure_is_fed_back_to_model(fake_llm):
    """工具执行失败时，错误信息回传给模型，流程不中断。"""
    fake_llm([
        ("tool", "query_sql", {"sql": "SELEC 1"}),
        ("text", "SQL 写错了，已改用别的方式"),
    ])
    result = agent.invoke({"messages": [("user", "查一下")]}, config=make_config("t-fail"))

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert tool_messages[0].content.startswith("SQL 执行失败")
    assert result["messages"][-1].content == "SQL 写错了，已改用别的方式"


def test_multi_turn_context_is_kept(fake_llm):
    """同一 thread_id 连续提问，第二次调用能看到第一次的对话。"""
    llm = fake_llm([("text", "第一轮答案"), ("text", "第二轮答案")])

    agent.invoke({"messages": [("user", "问题一")]}, config=make_config("t-multi"))
    agent.invoke({"messages": [("user", "问题二")]}, config=make_config("t-multi"))

    second_call_messages = llm.calls[1]
    contents = [m.content for m in second_call_messages]
    assert "问题一" in contents and "第一轮答案" in contents
    assert "问题二" in contents


def test_different_threads_are_isolated(fake_llm):
    """不同 thread_id 之间不共享上下文。"""
    llm = fake_llm([("text", "答案A"), ("text", "答案B")])

    agent.invoke({"messages": [("user", "A会话的问题")]}, config=make_config("thread-a"))
    agent.invoke({"messages": [("user", "B会话的问题")]}, config=make_config("thread-b"))

    contents = [m.content for m in llm.calls[1]]
    assert "A会话的问题" not in contents
    assert "B会话的问题" in contents


def test_recursion_limit_stops_infinite_tool_loop(fake_llm):
    """模型一直要求调工具时，达到步数上限就停止，不会无限循环。"""
    fake_llm([("tool", "query_sql", {"sql": "SELECT 1"})])
    with pytest.raises(GraphRecursionError):
        agent.invoke({"messages": [("user", "死循环")]}, config=make_config("t-loop"))
