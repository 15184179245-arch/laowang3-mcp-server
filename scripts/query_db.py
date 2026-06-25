#!/usr/bin/env python3
"""
Quick database query tool.

Usage:
    python3 scripts/query_db.py 弯头
    python3 scripts/query_db.py 6901234567890
"""

import sqlite3
import sys
import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(PROJECT_ROOT, "data", "wujin.db")

if len(sys.argv) < 2:
    print("Usage: python3 scripts/query_db.py <keyword>")
    print("  e.g. python3 scripts/query_db.py 弯头")
    sys.exit(1)

keyword = sys.argv[1].strip()
if not keyword:
    print("Please provide a search keyword")
    sys.exit(1)

if not os.path.exists(DB_PATH):
    print(f"Database not found at {DB_PATH}")
    print("Run 'make db-init' to create the database")
    sys.exit(1)

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row

rows = db.execute(
    "SELECT * FROM products WHERE name LIKE ? OR barcode = ?",
    (f"%{keyword}%", keyword),
).fetchall()

print(f"Found {len(rows)} result(s) for '{keyword}':")
print()
for r in rows:
    d = dict(r)
    print(f"  [{d['barcode']}] {d['name']} {d['spec'] or ''}")
    print(f"      Price: ¥{d['sell_price']}  |  Cost: ¥{d['cost_price']}")
    print(f"      Stock: {d['stock_qty']}  |  Min: {d['min_stock']}")
    print(f"      Category: {d['category']}  |  Brand: {d['brand']}  |  Unit: {d['unit']}")
    if d.get('warehouse'):
        print(f"      Warehouse: {d['warehouse']}")
    print()

db.close()
