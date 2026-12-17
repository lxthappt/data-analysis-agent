"""run_pandas_code 工具测试：正常分析、异常处理、输出限制、并发安全。"""
import sys
import threading

from agent.tools import run_pandas_code


def test_basic_statistics():
    r = run_pandas_code.invoke("df['quantity'].describe()")
    assert "结果：" in r
    assert "mean" in r


def test_dataframe_operation():
    """带比较运算符的表达式必须能被识别为「要返回结果的表达式」。"""
    r = run_pandas_code.invoke("df[df.quantity >= 3].head(2)")
    assert "结果：" in r
    assert "order_id" in r


def test_multiline_expression():
    """最后一行是跨行表达式时也要能正确返回结果。"""
    code = "df.groupby('category').agg(\n  q=('quantity', 'sum')\n)"
    r = run_pandas_code.invoke(code)
    assert "结果：" in r and "category" in r


def test_assignment_then_expression():
    code = "df['amount'] = df.quantity * df.price\ndf.groupby('region')['amount'].mean().round(2)"
    r = run_pandas_code.invoke(code)
    assert "结果：" in r and "region" in r


def test_print_output_is_captured():
    r = run_pandas_code.invoke("print(df.shape)")
    assert "print 输出：" in r
    assert "(1000, 7)" in r


def test_loop_with_print():
    """结尾是 for 循环（不是表达式）时，整体执行并返回 print 内容。"""
    code = "for c in df.category.unique():\n    print(c)"
    r = run_pandas_code.invoke(code)
    assert "print 输出：" in r
    assert "电子产品" in r


def test_no_output():
    assert run_pandas_code.invoke("x = 1") == "代码执行完成（无输出）"


def test_exception_is_reported():
    assert run_pandas_code.invoke("1/0").startswith("代码执行失败")
    assert "division by zero" in run_pandas_code.invoke("1/0")


def test_undefined_variable():
    r = run_pandas_code.invoke("undefined_variable + 1")
    assert r.startswith("代码执行失败")
    assert "undefined_variable" in r


def test_syntax_error():
    assert "语法错误" in run_pandas_code.invoke("df[")


def test_large_output_is_truncated():
    r = run_pandas_code.invoke("print(df.to_string())")
    assert len(r) < 5000
    assert "输出过长已截断" in r


def test_repeated_execution_is_independent():
    """两次执行互不影响：第一次把 price 改成 0，第二次拿到的仍是原始数据。"""
    first = run_pandas_code.invoke("df['price'] = 0\ndf['price'].sum()")
    second = run_pandas_code.invoke("df['price'].sum()")
    assert float(first.split("结果：")[-1].strip()) == 0.0
    assert float(second.split("结果：")[-1].strip()) > 0


def test_concurrent_execution_does_not_mix_output():
    """并发执行时输出不能互相串台，也不能破坏全局 sys.stdout。"""
    real_stdout = sys.stdout
    results = {}

    def worker(tag):
        code = f"print('{tag}-1')\n__import__('time').sleep(0.3)\nprint('{tag}-2')"
        results[tag] = run_pandas_code.invoke(code)

    tags = [f"T{i}" for i in range(6)]
    threads = [threading.Thread(target=worker, args=(t,)) for t in tags]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    for tag in tags:
        lines = [l for l in results[tag].splitlines() if l.startswith("T")]
        assert lines == [f"{tag}-1", f"{tag}-2"], f"{tag} 的输出被串台：{lines}"
    assert sys.stdout is real_stdout   # 全局 stdout 没被弄坏


def test_df_info_output_is_captured():
    """df.info() 直接写 sys.stdout，现在统一由子进程捕获。"""
    r = run_pandas_code.invoke("df.info()")
    assert "print 输出：" in r
    assert "RangeIndex: 1000 entries" in r
    assert "order_id" in r


def test_multiline_output_keeps_line_breaks():
    r = run_pandas_code.invoke("print('第一行')\nprint('第二行')")
    assert "第一行\n第二行" in r


def test_infinite_loop_is_terminated(monkeypatch):
    """死循环会被真正终止（子进程被杀掉），而不是一直占着线程。"""
    import agent.sandbox as sandbox
    monkeypatch.setattr(sandbox, "CODE_TIMEOUT_SECONDS", 2)

    r = run_pandas_code.invoke("while True: pass")
    assert "代码执行超时" in r

    # 超时后服务照常可用
    assert "结果：" in run_pandas_code.invoke("df.shape")


def test_child_crash_is_reported():
    r = run_pandas_code.invoke("import os\nos._exit(3)")
    assert "子进程异常退出" in r


def test_api_key_is_not_visible_in_child():
    r = run_pandas_code.invoke("print('DEEPSEEK_API_KEY' in __import__('os').environ)")
    assert "False" in r


def test_global_state_is_not_polluted_across_calls():
    """子进程里改 pd 的全局配置，不会影响后续请求。"""
    run_pandas_code.invoke("pd.options.display.max_rows = 1")
    r = run_pandas_code.invoke("df.head(5)")
    assert r.count("\n") >= 5   # 仍然是完整的 5 行，没有被 max_rows=1 截断


def test_original_database_is_untouched(db_state):
    before = db_state()
    run_pandas_code.invoke("df['price'] = 0\ndf['price'].sum()")
    assert db_state() == before
