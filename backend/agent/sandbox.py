"""在独立子进程里执行模型生成的 Python 代码（Pandas 分析 / Plotly 图表）。

为什么用子进程，而不是在服务线程里直接 exec：
- 超时后能真正终止执行。线程的 timeout 做不到，代码会一直占着线程。
- 每次执行都是全新进程，代码对 pd / np 的全局修改不会污染后续请求。
- 子进程不继承 DEEPSEEK_API_KEY 等敏感环境变量。
- 用的是数据库副本，代码即使以写模式打开数据库也改不到原始 ecommerce.db。
- 子进程的 stdout 统一捕获，print 和 df.info() 这类直接写 sys.stdout 的输出都能拿到。

仍然不是安全沙箱：代码以同一个系统用户身份运行，可以读写本机文件、访问网络、
再启动进程。内存上限只在支持 setrlimit 的平台（Linux）生效，macOS 上不生效。
"""
import contextlib
import io
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile

# 单次代码执行的最长时间（秒）。超时后整个进程组会被强制终止。
CODE_TIMEOUT_SECONDS = 30
# 子进程内存上限（字节），仅在平台支持时生效。
MEMORY_LIMIT_BYTES = 1 << 30
# 子进程回传给父进程的文本上限，避免一次执行产生超大 IPC 数据。
IPC_TEXT_LIMIT = 20000

_CHILD_ENV_KEYS = ("PATH", "HOME", "LANG")   # 只保留这几个环境变量，不传 API Key


def run_code(mode: str, code: str) -> dict:
    """在子进程里执行代码，返回结果字典。

    mode: "pandas"（分析）或 "chart"（画图）
    返回 {"ok": bool, "error": str} 或
        {"ok": True, "printed": str, "result": str | None, "chart_json": str | None}
    """
    tmp_dir = tempfile.mkdtemp(prefix="agent-sandbox-")
    try:
        db_copy = os.path.join(tmp_dir, "orders.db")
        shutil.copyfile(_original_db_path(), db_copy)

        payload = json.dumps({"mode": mode, "code": code, "db_path": db_copy})
        proc = subprocess.Popen(
            [sys.executable, "-I", os.path.abspath(__file__)],   # -I：隔离模式，忽略外部环境变量
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={k: os.environ[k] for k in _CHILD_ENV_KEYS if k in os.environ},
            start_new_session=True,   # 独立进程组，超时时可以连同子孙进程一起杀掉
        )
        try:
            out, err = proc.communicate(input=payload, timeout=CODE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.communicate()   # 回收子进程，避免僵尸进程
            return {"ok": False, "error": f"代码执行超时（超过 {CODE_TIMEOUT_SECONDS} 秒），已终止。"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if proc.returncode != 0:
        # 子进程崩溃（例如代码里调用了 os._exit）
        detail = (err or "").strip().splitlines()[-1:] or [""]
        return {"ok": False, "error": f"代码执行失败：子进程异常退出（退出码 {proc.returncode}）{detail[0][:200]}"}

    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {"ok": False, "error": "代码执行失败：子进程返回的结果无法解析。"}


def _original_db_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "ecommerce.db")


def _kill_group(proc: subprocess.Popen) -> None:
    """杀掉子进程所在的整个进程组。"""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass   # 子进程已经自己退出了


# ---------------------------------------------------------------- 子进程入口
# 下面这些函数只在子进程里运行（由本文件底部的 main() 调用）。

def _limit_memory() -> None:
    """尽力而为地限制内存：平台不支持时静默跳过。"""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))
    except Exception:
        pass


def _clip(text: str) -> str:
    return text if len(text) <= IPC_TEXT_LIMIT else text[:IPC_TEXT_LIMIT]


def _load_df(db_path: str):
    import pandas as pd
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return pd.read_sql_query("SELECT * FROM orders", conn)
    finally:
        conn.close()


def _exec_pandas(code: str, namespace):
    """执行分析代码，返回最后一行表达式的值（没有表达式则返回 None）。"""
    import ast

    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise SandboxError(f"代码执行失败：语法错误：{e}")

    result = None
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        # 最后一条语句是「表达式」：先执行前面的语句，再求值这一行并把结果返回
        head = ast.Module(body=tree.body[:-1], type_ignores=[])
        exec(compile(head, "<pandas_code>", "exec"), namespace)
        tail = ast.Expression(body=tree.body[-1].value)
        result = eval(compile(tail, "<pandas_code>", "eval"), namespace)
    else:
        exec(compile(tree, "<pandas_code>", "exec"), namespace)
    return result


def _exec_chart(code: str, namespace) -> str:
    """执行绘图代码，返回图表 JSON 字符串。"""
    from plotly.graph_objects import Figure

    exec(code, namespace)

    fig = namespace.get("fig")
    if fig is None:
        raise SandboxError("错误：请把生成的图表赋值给变量 fig，例如 fig = px.bar(...)")
    if not isinstance(fig, Figure):
        raise SandboxError("错误：变量 fig 不是 Plotly 图表对象，请用 px 或 go 生成图表。")

    try:
        # 图表里可能有 NaN / Infinity，而浏览器的 JSON.parse 不接受这两个值，
        # 所以先把它们转成 null，再用 allow_nan=False 保证输出是合法 JSON。
        chart = json.loads(fig.to_json(), parse_constant=lambda _name: None)
        return json.dumps(chart, allow_nan=False, separators=(",", ":"))
    except Exception as e:
        raise SandboxError(f"图表生成失败：图表无法序列化为 JSON：{e}")


class SandboxError(Exception):
    """工具层面的明确错误（提示信息已经写好，直接回传给 LLM）。"""


def main() -> None:
    payload = json.loads(sys.stdin.read())
    mode, code, db_path = payload["mode"], payload["code"], payload["db_path"]

    buf = io.StringIO()
    outcome = {"ok": False, "error": "代码执行失败：未知错误"}

    try:
        _limit_memory()
        import numpy as np
        import pandas as pd

        namespace = {"pd": pd, "np": np, "df": _load_df(db_path)}
        if mode == "chart":
            import plotly.express as px
            import plotly.graph_objects as go
            namespace.update(px=px, go=go)

        # 子进程是单线程的，这里可以放心地把 stdout 整体换掉，df.info() 也能被捕获
        with contextlib.redirect_stdout(buf):
            if mode == "chart":
                chart_json = _exec_chart(code, namespace)
                outcome = {"ok": True, "printed": _clip(buf.getvalue().strip()),
                           "result": None, "chart_json": chart_json}
            else:
                result = _exec_pandas(code, namespace)
                outcome = {"ok": True, "printed": _clip(buf.getvalue().strip()),
                           "result": None if result is None else _clip(str(result)),
                           "chart_json": None}
    except SandboxError as e:
        outcome = {"ok": False, "error": str(e)}
    except MemoryError:
        outcome = {"ok": False, "error": f"代码执行失败：内存不足（上限 {MEMORY_LIMIT_BYTES // (1 << 20)} MB）。"}
    except Exception as e:
        prefix = "图表生成失败" if mode == "chart" else "代码执行失败"
        outcome = {"ok": False, "error": f"{prefix}：{e}"}

    # 结果必须写到真正的 stdout（此时已经退出了 redirect_stdout）
    sys.__stdout__.write(json.dumps(outcome))


if __name__ == "__main__":
    main()
