"""query_sql 工具测试：正常查询、只读保护、输出限制。"""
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
