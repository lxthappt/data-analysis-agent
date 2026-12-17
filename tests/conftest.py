"""pytest 公共配置：让测试能直接 import backend 里的模块，并提供假模型。"""
import hashlib
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

# agent.py 在导入时就会创建 LLM 客户端，缺少密钥会直接报错。
# 测试全部用假模型，不会真的请求 DeepSeek，这里只需要一个占位值。
os.environ.setdefault("DEEPSEEK_API_KEY", "test-key")

DB_PATH = BACKEND / "data" / "ecommerce.db"


@pytest.fixture(scope="session", autouse=True)
def ensure_db():
    """示例数据库不存在时自动生成（克隆仓库后还没跑过 init_db.py 的情况）。"""
    if not DB_PATH.exists():
        from db.init_db import init_db
        init_db()


@pytest.fixture
def db_state():
    """返回当前数据库的「内容指纹」，用于验证破坏性 SQL 没有改动数据。"""
    def snapshot():
        digest = hashlib.sha256(DB_PATH.read_bytes()).hexdigest()
        conn = sqlite3.connect(DB_PATH)
        try:
            rows = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        finally:
            conn.close()
        return digest, rows
    return snapshot


class ScriptedLLM:
    """测试用假模型：按剧本依次返回消息，并记录每次收到的消息列表。

    剧本里每一项是：
      ("text", "最终答案")                        → 不调工具，直接回答
      ("tool", "query_sql", {"sql": "SELECT 1"})  → 要求调用一个工具
    剧本用完后重复最后一项（方便模拟「一直调工具」的死循环）。
    """

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(list(messages))
        kind, *rest = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if kind == "text":
            return AIMessage(content=rest[0])
        name, args = rest
        return AIMessage(
            content="",
            tool_calls=[{"name": name, "args": args, "id": f"call-{len(self.calls)}"}],
        )


@pytest.fixture
def fake_llm(monkeypatch):
    """把 Agent 里的真实模型换成假模型。返回的函数用来设定剧本。"""
    import agent.agent as agent_module

    def install(script):
        llm = ScriptedLLM(script)
        monkeypatch.setattr(agent_module, "llm_with_tools", llm)
        return llm

    return install
