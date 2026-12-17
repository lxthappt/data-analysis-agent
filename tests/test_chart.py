"""create_chart 工具测试：正常生成、JSON 合法性、异常处理。"""
import json

from agent.tools import create_chart


def parse_chart(tool_output: str) -> dict:
    """模拟前端：先取 chart_json，再用浏览器语义（不接受 NaN/Infinity）解析。"""
    payload = json.loads(tool_output)
    return json.loads(
        payload["chart_json"],
        parse_constant=lambda name: (_ for _ in ()).throw(ValueError(f"非法 JSON 常量 {name}")),
    )


def test_generate_bar_chart():
    out = create_chart.invoke("fig = px.bar(df, x='category', y='quantity')")
    fig = parse_chart(out)
    assert fig["data"][0]["type"] == "bar"
    assert set(fig["data"][0]["x"]) == {"电子产品", "服饰", "家居", "食品", "美妆"}


def test_chart_json_is_valid_for_browser():
    out = create_chart.invoke("fig = px.line(df, x='order_date', y='price')")
    fig = parse_chart(out)   # 解析失败会抛异常
    assert "data" in fig and "layout" in fig


def test_nan_and_infinity_are_converted():
    """含 NaN / Infinity 的数据必须转成 null，否则前端 JSON.parse 会失败。"""
    code = (
        "d = pd.DataFrame({'a': [1, 2, None], 'b': [float('inf'), 1, 2]})\n"
        "fig = px.bar(d, x='a', y='b')"
    )
    out = create_chart.invoke(code)
    assert "NaN" not in out and "Infinity" not in out
    parse_chart(out)   # 不抛异常即说明是合法 JSON


def test_empty_data():
    code = "d = df[df.quantity > 999]\nfig = px.bar(d, x='category', y='quantity')"
    out = create_chart.invoke(code)
    fig = parse_chart(out)
    assert fig["data"][0]["x"] == []


def test_invalid_chart_config():
    r = create_chart.invoke("fig = px.bar(df, x='not_a_column')")
    assert r.startswith("图表生成失败")


def test_code_error():
    assert create_chart.invoke("1/0").startswith("图表生成失败")


def test_missing_fig_variable():
    r = create_chart.invoke("x = 1")
    assert "变量 fig" in r


def test_fig_is_not_a_chart():
    r = create_chart.invoke("fig = 123")
    assert "不是 Plotly 图表对象" in r


def test_print_in_chart_does_not_leak_to_server_stdout(capsys):
    """create_chart 里的 print 由子进程捕获，不会打到服务端控制台。"""
    create_chart.invoke("print('hello-from-chart')\nfig = px.bar(df, x='category')")
    captured = capsys.readouterr()
    assert "hello-from-chart" not in captured.out


def test_chart_code_timeout(monkeypatch):
    import agent.sandbox as sandbox
    monkeypatch.setattr(sandbox, "CODE_TIMEOUT_SECONDS", 2)

    r = create_chart.invoke("while True: pass\nfig = px.bar(df, x='category')")
    assert "代码执行超时" in r


def test_original_database_is_untouched(db_state):
    before = db_state()
    create_chart.invoke("fig = px.bar(df, x='category', y='quantity')")
    assert db_state() == before
