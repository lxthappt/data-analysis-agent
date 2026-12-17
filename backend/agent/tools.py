"""三个数据分析工具：SQL 查询、Pandas 代码执行、Plotly 图表生成。"""
import ast
import io
import json
import os
import sqlite3

import numpy as np
import pandas as pd
from langchain_core.tools import tool

# 数据库文件绝对路径（保证任意目录下运行都能找到）
DB_PATH = os.path.join(
    os.path.dirname(__file__), "..", "data", "ecommerce.db"
)

# 返回给 LLM 的文本上限：结果太大会撑爆上下文，也可能让前端卡顿
MAX_OUTPUT_CHARS = 4000
# SQL 查询最多展示的行数
MAX_SQL_ROWS = 100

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


def _load_orders_df() -> pd.DataFrame:
    """把 orders 表整表读成 DataFrame，供 Pandas / 图表工具使用。"""
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return pd.read_sql_query("SELECT * FROM orders", conn)
    finally:
        conn.close()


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

    def authorizer(action, arg1, arg2, dbname, source):
        if action in _ALLOWED_ACTIONS:
            return sqlite3.SQLITE_OK
        denied.append(action)
        return sqlite3.SQLITE_DENY

    try:
        conn.set_authorizer(authorizer)
        # 第三层：驱动一次只执行一条语句，"SELECT 1; DROP TABLE orders" 会直接报错
        df = pd.read_sql_query(statement, conn)
    except Exception as e:
        if denied:
            return "只允许执行查询语句（SELECT / WITH），已拒绝该操作。"
        # SQL 写错时把错误信息回传给 LLM，让它自己改
        return f"SQL 执行失败：{e}"
    finally:
        conn.close()

    if len(df) > MAX_SQL_ROWS:
        # 先截断再补行数说明，保证说明不会被长度上限切掉
        text = _truncate(df.head(MAX_SQL_ROWS).to_string(index=False))
        return text + f"\n（共 {len(df)} 行，只展示前 {MAX_SQL_ROWS} 行）"
    # to_string 返回纯文本表格，LLM 能直接读
    return _truncate(df.to_string(index=False))


@tool
def run_pandas_code(code: str) -> str:
    """执行一段 Python 代码做数据分析。

    代码里可以直接用变量 df（已加载的订单表），以及 pd、np 两个库。
    适合回答：需要多步计算、透视表、自定义逻辑、统计等问题。
    约定：把「想返回的结果」写在最后一行（不带赋值号），
    例如最后一行写 df.groupby('category')['quantity'].sum()。
    """
    namespace = {"pd": pd, "np": np, "df": _load_orders_df()}

    # 捕获代码里 print 的输出。
    # 不去替换全局 sys.stdout：多个请求并发执行时会互相串台，还可能把服务的 stdout 弄坏。
    # 这里只给「本次执行」注入一个写入内存缓冲的 print。
    buf = io.StringIO()

    def _print(*args, **kwargs):
        kwargs.setdefault("file", buf)
        print(*args, **kwargs)

    namespace["print"] = _print

    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return f"代码执行失败：语法错误：{e}"

    result = None
    try:
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            # 最后一条语句是「表达式」：先执行前面的语句，再求值这一行并把结果返回
            head = ast.Module(body=tree.body[:-1], type_ignores=[])
            exec(compile(head, "<pandas_code>", "exec"), namespace)
            tail = ast.Expression(body=tree.body[-1].value)
            result = eval(compile(tail, "<pandas_code>", "eval"), namespace)
        else:
            exec(compile(tree, "<pandas_code>", "exec"), namespace)
    except Exception as e:
        return f"代码执行失败：{e}"

    # 拼接输出：print 的内容 + 最后表达式的值
    parts = []
    printed = buf.getvalue().strip()
    if printed:
        parts.append("print 输出：\n" + printed)
    if result is not None:
        parts.append("结果：\n" + str(result))
    return _truncate("\n\n".join(parts)) if parts else "代码执行完成（无输出）"


@tool
def create_chart(code: str) -> str:
    """用 Plotly 生成一张交互式图表。

    代码里可以用变量 df（订单表）以及 px（plotly.express）。
    约定：把生成的图表赋值给变量 fig，例如 fig = px.bar(df, x='category')。
    返回图表的 JSON，前端用它渲染。
    """
    import plotly.express as px
    import plotly.graph_objects as go
    from plotly.graph_objects import Figure

    namespace = {"pd": pd, "np": np, "df": _load_orders_df(), "px": px, "go": go}

    try:
        exec(code, namespace)
    except Exception as e:
        return f"图表生成失败：{e}"

    fig = namespace.get("fig")
    if fig is None:
        return "错误：请把生成的图表赋值给变量 fig，例如 fig = px.bar(...)"
    if not isinstance(fig, Figure):
        return "错误：变量 fig 不是 Plotly 图表对象，请用 px 或 go 生成图表。"

    try:
        # 图表里可能有 NaN / Infinity，而浏览器的 JSON.parse 不接受这两个值，
        # 所以先把它们转成 null，再用 allow_nan=False 保证输出是合法 JSON。
        chart = json.loads(fig.to_json(), parse_constant=lambda _name: None)
        chart_json = json.dumps(chart, allow_nan=False, separators=(",", ":"))
    except Exception as e:
        return f"图表生成失败：图表无法序列化为 JSON：{e}"

    return json.dumps({"chart_json": chart_json})
