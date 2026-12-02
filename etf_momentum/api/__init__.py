"""Web API 层。

入口在 api.app（需要 `pip install -e ".[web]"`）。
这里刻意不导入 FastAPI，保证纯业务测试不需要 Web 依赖。
"""
