"""三个数据分析工具：SQL 查询、Pandas 代码执行、Plotly 图表生成。"""
import json
import os
import sqlite3
import time

import pandas as pd
from langchain_core.tools import tool

from .sandbox import run_code

# 数据库文件绝对路径（保证任意目录下运行都能找到）
DB_PATH = os.path.join(
    os.path.dirname(__file__), "..", "data", "ecommerce.db"
)

# 返回给 LLM 的文本上限：结果太大会撑爆上下文，也可能让前端卡顿
MAX_OUTPUT_CHARS = 4000
# SQL 查询最多展示的行数
MAX_SQL_ROWS = 100
# 单条 SQL 最长执行时间（秒），超时由 progress handler 中断
SQL_TIMEOUT_SECONDS = 5

# 只读连接之外，再用 authorizer 做动作白名单：只放行「读」相关动作。
# INSERT/UPDATE/DELETE/DROP/CREATE/ALTER/ATTACH/PRAGMA 等动作码都不在白名单里。
_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,     # SELECT 语句
    sqlite3.SQLITE_READ,       # 读取某张表的某列
    sqlite3.SQLITE_FUNCTION,   # 调用 SQL 函数
    sqlite3.SQLITE_RECURSIVE,  # 递归 CTE
}


def _truncate(text: str) -> str:
    """超过上限时截断，并明确告诉 LLM 发生了截断。"""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n...（输出过长已截断，完整长度 {len(text)} 字符）"


@tool
def query_sql(sql: str) -> str:
    """对 SQLite 数据库执行一条 SELECT 查询，返回表格结果。

    适合回答：分组统计（各品类销量）、排序筛选（TopN）、过滤（某地区订单）等
    能用一条 SQL 解决的问题。参数 sql 必须是完整的一条 SELECT（或 WITH ... SELECT）语句。
    """
    statement = sql.strip().rstrip(";").strip()
    if not statement:
        return "SQL 执行失败：SQL 语句为空。"

    # 第一层：只读模式打开数据库，写操作在连接层就被拒绝。
    # uri=True 不能省，否则 SQLite 会把 "file:...?mode=ro" 当成普通文件名（静默建空库或直接报错）
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)

    # 第二层：动作白名单。denied 用来区分「被安全策略拒绝」和「SQL 本身写错了」
    denied = []
    timed_out = False
    start = time.monotonic()

    def authorizer(action, arg1, arg2, dbname, source):
        if action in _ALLOWED_ACTIONS:
            return sqlite3.SQLITE_OK
        denied.append(action)
        return sqlite3.SQLITE_DENY

    def progress_handler():
        """SQLite 每执行一批虚拟机指令就回调一次，返回非 0 表示中断查询。"""
        nonlocal timed_out
        if time.monotonic() - start > SQL_TIMEOUT_SECONDS:
            timed_out = True
            return 1
        return 0

    try:
        conn.set_authorizer(authorizer)
        conn.set_progress_handler(progress_handler, 10000)
        # 第三层：驱动一次只执行一条语句，"SELECT 1; DROP TABLE orders" 会直接报错
        cursor = conn.execute(statement)
        if cursor.description is None:
            # REINDEX 这类不返回结果集的语句不是查询，直接拒绝
            return "只允许执行查询语句（SELECT / WITH），已拒绝该操作。"
        columns = [d[0] for d in cursor.description]
        # 只拉取需要的行数（多取一行用来判断是否被截断），不把完整结果集读进内存
        rows = cursor.fetchmany(MAX_SQL_ROWS + 1)
    except Exception as e:
        if timed_out:
            return f"SQL 执行超时（超过 {SQL_TIMEOUT_SECONDS} 秒），已中断。"
        if denied or "not authorized" in str(e).lower():
            # 后者覆盖 load_extension 这类由 SQLite 原生层拒绝、未经过 authorizer 的情况
            return "只允许执行查询语句（SELECT / WITH），已拒绝该操作。"
        # SQL 写错时把错误信息回传给 LLM，让它自己改
        return f"SQL 执行失败：{e}"
    finally:
        conn.set_progress_handler(None, 0)   # 清掉回调，避免影响连接的后续使用
        conn.close()

    truncated = len(rows) > MAX_SQL_ROWS
    df = pd.DataFrame.from_records(rows[:MAX_SQL_ROWS], columns=columns)
    # to_string 返回纯文本表格，LLM 能直接读
    text = _truncate(df.to_string(index=False))
    if truncated:
        # 说明放在截断之后，保证不会被长度上限切掉
        text += f"\n（结果超过 {MAX_SQL_ROWS} 行，只展示前 {MAX_SQL_ROWS} 行）"
    return text


@tool
def run_pandas_code(code: str) -> str:
    """执行一段 Python 代码做数据分析。

    代码里可以直接用变量 df（已加载的订单表），以及 pd、np 两个库。
    适合回答：需要多步计算、透视表、自定义逻辑、统计等问题。
    约定：把「想返回的结果」写在最后一行（不带赋值号），
    例如最后一行写 df.groupby('category')['quantity'].sum()。
    """
    # 在独立子进程里执行：可超时终止、不污染全局状态、不接触真实密钥和原始数据库
    outcome = run_code("pandas", code)
    if not outcome["ok"]:
        return _truncate(outcome["error"])

    parts = []
    printed = outcome["printed"].strip()
    if printed:
        parts.append("print 输出：\n" + printed)
    if outcome["result"] is not None:
        parts.append("结果：\n" + outcome["result"])
    return _truncate("\n\n".join(parts)) if parts else "代码执行完成（无输出）"


@tool
def create_chart(code: str) -> str:
    """用 Plotly 生成一张交互式图表。

    代码里可以用变量 df（订单表）以及 px（plotly.express）。
    约定：把生成的图表赋值给变量 fig，例如 fig = px.bar(df, x='category')。
    返回图表的 JSON，前端用它渲染。
    """
    outcome = run_code("chart", code)
    if not outcome["ok"]:
        return _truncate(outcome["error"])

    return json.dumps({"chart_json": outcome["chart_json"]})
