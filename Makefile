.PHONY: help install test lint run-server run-client clean db-init db-query format

help:           # Show all targets
	@echo "老王3.0 — 开发任务快捷命令"
	@echo "────────────────────────────────"
	@echo "install       pip install -r requirements.txt"
	@echo "test          pytest tests/ -v"
	@echo "lint          ruff check src/  (if ruff available)"
	@echo "format        ruff format src/ (if ruff available)"
	@echo "run-server    启动 MCP Server (stdio)"
	@echo "run-client    简单测试客户端"
	@echo "db-init       重建数据库从 schema"
	@echo "db-query      快捷查询工具"
	@echo "clean         清理缓存文件"
	@echo ""
	@echo "用法: make <target>"

install:        # pip install -r requirements.txt
	pip install -r requirements.txt

test:           # pytest tests/ -v
	python3 -m pytest tests/ -v

lint:           # ruff check src/ (fallback: py_compile)
	@if command -v ruff >/dev/null 2>&1; then \
		ruff check src/; \
	else \
		echo "ruff not found — running py_compile as fallback:"; \
		python3 -m py_compile src/mcp_server.py && echo "src/mcp_server.py OK"; \
	fi

format:         # ruff format src/ (fallback: message)
	@if command -v ruff >/dev/null 2>&1; then \
		ruff format src/; \
	else \
		echo "ruff not found — install with: pip install ruff"; \
	fi

run-server:     # python3 -c "from src.mcp_server import mcp; mcp.run(transport='stdio')"
	python3 -c "from src.mcp_server import mcp; mcp.run(transport='stdio')"

run-client:     # Simple test client via MCP stdio
	@echo '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"health_check","arguments":{}}}' | python3 -c "from src.mcp_server import mcp; mcp.run(transport='stdio')"

db-init:        # Recreate database from schema
	@echo "数据库重建: 删除旧库并创建新表..."
	@rm -f data/wujin.db
	@python3 -c "import sqlite3; db=sqlite3.connect('data/wujin.db'); db.execute('PRAGMA journal_mode=WAL'); db.execute('PRAGMA foreign_keys=ON'); db.execute('CREATE TABLE products (id INTEGER PRIMARY KEY AUTOINCREMENT, barcode TEXT UNIQUE NOT NULL, name TEXT NOT NULL, spec TEXT, unit TEXT NOT NULL DEFAULT \"个\", category TEXT, brand TEXT, cost_price REAL, sell_price REAL, stock_qty INTEGER DEFAULT 0, min_stock INTEGER DEFAULT 10, warehouse TEXT, description TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)'); db.execute('CREATE VIRTUAL TABLE products_fts USING fts5(name, spec, category, brand, description, content=\"products\", content_rowid=\"id\")'); print('数据库已重建: data/wujin.db')"
	@echo "提示: 数据库为空, 需要导入数据。运行 python3 scripts/seed_db.py 导入初始数据。"

db-query:       # Quick query tool
	@QUERY=$${QUERY:-弯头}; echo "查询: $$QUERY" && python3 scripts/query_db.py "$$QUERY"

clean:          # Remove __pycache__, .pyc, .pytest_cache
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name '*.pyc' -delete
	rm -rf .pytest_cache
	@echo "清理完成"
