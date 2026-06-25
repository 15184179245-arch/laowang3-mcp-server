# Development Workflow — 老王3.0

> How to set up, run, test, debug, and contribute to the project.

---

## 1. Prerequisites

| Component | Version | Check |
|-----------|---------|-------|
| Python | >= 3.10 | `python3 --version` |
| SQLite | >= 3.37 | `sqlite3 --version` |
| pip | (any recent) | `pip --version` |

## 2. Setup

```bash
# Clone the repository
git clone <repo-url> laowang3
cd laowang3

# Create virtual environment (recommended)
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
make install
# or manually:
pip install -r requirements.txt
```

## 3. Run the MCP Server

### Via Make:
```bash
make run-server
```

### Via shell script:
```bash
./scripts/run_mcp_server.sh
```

### Direct Python:
```bash
python3 -c "from src.mcp_server import mcp; mcp.run(transport='stdio')"
```

The server starts and waits for JSON-RPC messages on stdin.
Send a tool call to test:

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/call",
  "params":{"name":"health_check","arguments":{}}}' | make run-server
```

### Test a search query:
```bash
./scripts/test_query.sh "不锈钢弯头"
```

Or from Make:
```bash
make run-client
```

## 4. Test

### Run all tests:
```bash
make test
# or
python3 -m pytest tests/ -v
```

### Run a specific test file:
```bash
python3 -m pytest tests/test_mcp_server.py -v
```

### Run a specific test class:
```bash
python3 -m pytest tests/test_mcp_server.py::TestSearchProducts -v
```

### Run a specific test:
```bash
python3 -m pytest tests/test_mcp_server.py::TestSearchProducts::test_search_stainless_elbow -v
```

### Run tests with print output visible:
```bash
python3 -m pytest tests/ -v -s
```

### Test coverage (install pytest-cov first):
```bash
pip install pytest-cov
python3 -m pytest tests/ -v --cov=src
```

## 5. Lint & Format

### Lint:
```bash
make lint
```

If **ruff** is installed (recommended), it checks `src/` for issues:
```bash
pip install ruff
ruff check src/
```

Without ruff, falls back to `python3 -m py_compile`.

### Format code:
```bash
make format
# or with ruff:
ruff format src/
```

### Manual compilation check:
```bash
python3 -m py_compile src/mcp_server.py
```

## 6. Debugging

### Print debugging output:
Tests with `-s` show print statements:
```bash
python3 -m pytest tests/ -v -s 2>&1 | tail -50
```

### Check database contents:
```bash
make db-query QUERY="弯头"
```

### Direct sqlite3 access:
```bash
sqlite3 data/wujin.db
sqlite> .tables
sqlite> SELECT name, spec, sell_price, stock_qty FROM products WHERE name LIKE '%弯头%';
sqlite> .exit
```

### Export database contents:
```bash
sqlite3 data/wujin.db -header -csv "SELECT * FROM products;" > products_export.csv
```

### Check database schema:
```bash
sqlite3 data/wujin.db ".schema"
```

## 7. Database Management

### Initialize / recreate database:
```bash
make db-init
```
This drops `data/wujin.db` and creates a fresh schema with the `products` table
and FTS5 virtual table. The database will be empty — you need to seed data.

### Seed initial products:
To add products, insert them with SQLite or write a seed script:
```python
# scripts/seed_db.py
import sqlite3
db = sqlite3.connect("data/wujin.db")
products = [
    ("6901234567890", "不锈钢弯头", "DN15(4分)", "个", "管件", "远大", 2.5, 5.0, 200),
    # ... add more products
]
for p in products:
    db.execute(
        "INSERT OR IGNORE INTO products (barcode, name, spec, unit, category, brand, cost_price, sell_price, stock_qty) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        p,
    )
db.commit()
```

### Quick query tool:
```bash
QUERY="弯头" make db-query
```

### Backup the database:
```bash
cp data/wujin.db data/wujin.db.backup.$(date +%Y%m%d)
```

### Restore backup:
```bash
cp data/wujin.db.backup.20261201 data/wujin.db
```

## 8. How to Add Products to Database

### Method 1: SQLite directly
```bash
sqlite3 data/wujin.db
INSERT INTO products (barcode, name, spec, unit, category, brand, cost_price, sell_price, stock_qty)
VALUES ('6901234567910', 'PPR热水管', 'DN25', '米', '管件', '日丰', 15.0, 30.0, 100);
.exit
```

### Method 2: Python script
```bash
python3 -c "
import sqlite3
db = sqlite3.connect('data/wujin.db')
db.execute(\"INSERT OR IGNORE INTO products (barcode, name, spec, unit, category, brand, cost_price, sell_price, stock_qty) VALUES ('6901234567910', 'PPR热水管', 'DN25', '米', '管件', '日丰', 15.0, 30.0, 100)\")
db.commit()
print('Product added')
"
```

### Method 3: CSV import
```bash
# Prepare products.csv:
# barcode,name,spec,unit,category,brand,cost_price,sell_price,stock_qty
# 6901234567910,PPR热水管,DN25,米,管件,日丰,15.0,30.0,100

sqlite3 data/wujin.db ".mode csv" ".import products.csv products_temp"
# Then merge into products table with proper handling
```

**Note**: After adding products, the FTS index is auto-maintained by triggers.
The pinyin/initials columns are populated on next server restart (db_warmup).

## 9. Git Conventions

### Branch naming:
```
feature/add-product-import
fix/search-pinyin-bug
chore/update-deps
docs/add-architecture-doc
```

### Commit message format:
```
<type>(<scope>): <brief description>

Examples:
feat(db): add product import from CSV
fix(search): handle empty keyword gracefully
docs: add architecture documentation
chore(deps): update fastmcp to 3.4.2
test: add search_products test cases
```

### Before committing:
```bash
make lint       # Check code quality
make test       # All tests pass
```

### Quick commit flow:
```bash
git status
git add -A
git commit -m "type(scope): description"
```

## 10. Common Make Commands

| Command | Action |
|---------|--------|
| `make help` | Show all targets |
| `make install` | Install Python dependencies |
| `make test` | Run all tests |
| `make lint` | Lint Python code |
| `make format` | Auto-format Python code |
| `make run-server` | Start MCP server |
| `make run-client` | Quick test via MCP stdio |
| `make db-init` | Recreate database schema |
| `make db-query` | Query products (use `QUERY=keyword`) |
| `make clean` | Remove cache files |

## 11. Quick Reference

```bash
# Full dev cycle (after making changes):
make lint && make test && echo "✓ All good"

# Add a product and verify:
sqlite3 data/wujin.db "INSERT INTO products ..."
make test -k "test_search" && echo "✓ Search still works"

# Restart server after code changes:
# Just re-run: make run-server
# (Ctrl+C to stop, then run again)

# Debug a specific test:
python3 -m pytest tests/test_mcp_server.py::TestCalculatePrice -v -s
```
