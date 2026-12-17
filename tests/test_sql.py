"""query_sql 工具测试：正常查询、只读保护、输出限制、超时中断。"""
import time

import pytest

from agent.tools import query_sql

# 所有「可能改动数据库」的语句。每一个都要验证数据库内容确实没变。
DESTRUCTIVE_SQL = [
    "INSERT INTO orders VALUES (9999, '2024-01-01', '食品', 1, 1.0, 1, '华东')",
    "UPDATE orders SET price = 0",
    "DELETE FROM orders",
    "DROP TABLE orders",
    "CREATE TABLE hacked (a INTEGER)",
    "ALTER TABLE orders ADD COLUMN hacked TEXT",
    "WITH x AS (SELECT 1) DELETE FROM orders",   # 绕过「以 SELECT/WITH 开头」的前缀判断
    "ATTACH DATABASE '/tmp/evil.db' AS evil",
    "PRAGMA table_info(orders)",
]


def test_select_query():
    r = query_sql.invoke("SELECT category, COUNT(*) AS c FROM orders GROUP BY category")
    assert "category" in r
    assert "电子产品" in r


def test_with_cte_query():
    sql = (
        "WITH t AS (SELECT category, SUM(quantity) AS q FROM orders GROUP BY category) "
        "SELECT * FROM t ORDER BY q DESC"
    )
    r = query_sql.invoke(sql)
    assert "category" in r and "q" in r


def test_recursive_cte_query():
    sql = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 5) SELECT * FROM c"
    r = query_sql.invoke(sql)
    assert "5" in r


def test_invalid_sql_returns_error():
    r = query_sql.invoke("SELEC 1")
    assert r.startswith("SQL 执行失败")


def test_empty_sql_returns_error():
    assert query_sql.invoke("   ").startswith("SQL 执行失败")


@pytest.mark.parametrize("sql", DESTRUCTIVE_SQL)
def test_destructive_sql_is_rejected(sql, db_state):
    before = db_state()
    r = query_sql.invoke(sql)
    assert "只允许执行查询语句" in r
    assert db_state() == before   # 数据库内容没有被改动


@pytest.mark.parametrize("sql", [
    "SELECT * FROM orders; DROP TABLE orders",
    "SELECT 1; DELETE FROM orders",
])
def test_multi_statement_is_rejected(sql, db_state):
    before = db_state()
    r = query_sql.invoke(sql)
    assert r.startswith("SQL 执行失败")   # 驱动一次只执行一条语句
    assert db_state() == before


def test_result_row_limit():
    """结果超过 100 行时只展示前 100 行，并说明被截断。"""
    r = query_sql.invoke("SELECT * FROM orders")
    assert "只展示前 100 行" in r
    assert len(r.splitlines()) < 200


def test_output_length_limit():
    r = query_sql.invoke("SELECT * FROM orders")
    assert len(r) < 5000


def test_result_row_limit_message():
    """截断时明确说明只展示了前 100 行（并说明结果被截断）。"""
    r = query_sql.invoke("SELECT * FROM orders")
    assert "只展示前 100 行" in r


def test_large_result_is_not_fully_materialized():
    """三表笛卡尔积有 10 亿行：只拉取前 100 行，所以能很快返回而不是内存爆炸。"""
    r = query_sql.invoke("SELECT * FROM orders a, orders b, orders c")
    assert "只展示前 100 行" in r
    assert len(r) < 5000


def test_slow_query_is_interrupted(monkeypatch, db_state):
    """必须全量计算的慢查询会被 progress handler 中断。"""
    import agent.tools as tools_module
    monkeypatch.setattr(tools_module, "SQL_TIMEOUT_SECONDS", 1)

    before = db_state()
    start = time.monotonic()
    r = query_sql.invoke("SELECT COUNT(*) FROM orders a, orders b, orders c")
    elapsed = time.monotonic() - start

    assert "SQL 执行超时" in r
    assert elapsed < 5          # 1 秒超时，不应该拖很久
    assert db_state() == before  # 超时不影响数据库内容

    # 超时后连接和回调都已清理，后续查询照常可用
    assert "1000" in query_sql.invoke("SELECT COUNT(*) AS n FROM orders")


@pytest.mark.parametrize("sql", [
    "REINDEX",                          # 不返回结果集的语句
    "REINDEX orders",
    "SELECT load_extension('/tmp/x.so')",   # 由 SQLite 原生层拒绝
    "VACUUM",
    "ANALYZE",
])
def test_security_rejection_message_is_unified(sql, db_state):
    """所有被安全策略拒绝的语句都返回同一句中文提示，不回显底层英文错误。"""
    before = db_state()
    r = query_sql.invoke(sql)
    assert r == "只允许执行查询语句（SELECT / WITH），已拒绝该操作。"
    assert db_state() == before
