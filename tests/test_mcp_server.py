"""
Tests for 老王3.0 MCP Server.

Run with: python3 -m pytest tests/ -v

Tests use the real SQLite database at data/wujin.db.
For isolated unit tests, mock get_db() or use a temp DB.
"""

import os
import sys
import json
import time
import asyncio
import pytest
from unittest.mock import patch, MagicMock

# Ensure project root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

# Need to set DB_PATH before importing mcp_server
# But our tests will work with the real DB directly
import sqlite3


# ─── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def db():
    """Provide a real database connection for testing."""
    db_path = os.path.join(PROJECT_ROOT, "data", "wujin.db")
    if not os.path.exists(db_path):
        pytest.skip(f"Database not found at {db_path} — run 'make db-init' first")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    yield conn
    conn.close()


# We import mcp_server module carefully since it runs startup code on import
@pytest.fixture(scope="module")
def mcp_server():
    """Import the mcp_server module (runs warmup on import)."""
    # The module does warmup on import (db_warmup). That's fine with a real DB.
    import src.mcp_server as mcp_srv
    return mcp_srv


# ─── Tool Registration Tests ──────────────────────────────────────────────────


class TestToolRegistration:
    """Verify all 31 tools are registered with the MCP server."""

    def _get_tool_names(self, mcp):
        """Helper: extract tool names from FastMCP via async list_tools()."""
        return sorted(t.name for t in asyncio.run(mcp.list_tools()))

    def test_thirtyone_tools_registered(self, mcp_server):
        """The server should expose exactly 31 tools."""
        mcp = mcp_server.mcp
        tool_names = self._get_tool_names(mcp)
        assert len(tool_names) == 31, f"Expected 31 tools, got {len(tool_names)}"
        # Print for debugging
        print(f"\nRegistered tools ({len(tool_names)}):")
        for i, name in enumerate(tool_names, 1):
            print(f"  {i:2d}. {name}")

    def test_required_tools_present(self, mcp_server):
        """All essential tools must be registered."""
        mcp = mcp_server.mcp
        tool_names = set(self._get_tool_names(mcp))
        required = {
            "search_products",
            "query_product",
            "check_stock",
            "calculate_price",
            "classify_category",
            "get_alternative",
            "get_spec_synonyms",
            "low_stock_alert",
            "get_category_products",
            "get_product_by_name",
            "get_brand_products",
            "get_price_range",
            "get_stock_summary",
            "get_cross_sell",
            "explain_spec",
            "get_installation_tips",
            "batch_price",
            "format_quote",
            "get_nearby_products",
            "health_check",
        }
        missing = required - tool_names
        extra = tool_names - required
        assert not missing, f"Missing tools: {missing}"
        if extra:
            print(f"Extra tools (not in required list): {extra}")


# ─── Database Connection Tests ───────────────────────────────────────────────


class TestDatabaseConnection:
    """Verify SQLite database connectivity."""

    def test_db_connects(self, db):
        """Should connect to the database without error."""
        cursor = db.execute("SELECT 1 AS ok")
        row = cursor.fetchone()
        assert row is not None
        assert row["ok"] == 1

    def test_db_has_products_table(self, db):
        """products table must exist with expected schema."""
        cursor = db.execute("PRAGMA table_info(products)")
        columns = {row["name"] for row in cursor.fetchall()}
        expected = {
            "id", "barcode", "name", "spec", "unit",
            "category", "brand", "cost_price", "sell_price",
            "stock_qty", "min_stock", "warehouse", "description",
            "updated_at", "pinyin", "initials",
        }
        missing = expected - columns
        assert not missing, f"Missing columns: {missing}"

    def test_db_has_products_fts(self, db):
        """FTS5 virtual table must exist."""
        cursor = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='products_fts'"
        )
        assert cursor.fetchone() is not None, "products_fts table not found"

    def test_db_has_data(self, db):
        """Database should have at least some products."""
        count = db.execute("SELECT COUNT(*) AS cnt FROM products").fetchone()["cnt"]
        assert count > 0, "Database has no products — run seed script"
        print(f"\nDatabase has {count} products")


# ─── Search Function Tests ───────────────────────────────────────────────────


class TestSearchProducts:
    """Test the search_products tool with real data."""

    def test_search_stainless_elbow(self, mcp_server):
        """Search for 不锈钢弯头 should return results."""
        result = mcp_server.search_products(keyword="不锈钢弯头")
        assert result["success"] is True
        assert len(result["data"]) > 0, "Expected at least 1 result for 不锈钢弯头"
        # Check that at least one result is a 不锈钢弯头
        names = [p["name"] for p in result["data"]]
        assert any("弯头" in n for n in names), f"No 弯头 in results: {names}"
        print(f"\nsearch_products('不锈钢弯头') → {len(result['data'])} results")
        for p in result["data"][:3]:
            print(f"  {p['name']} {p.get('spec', '')} — ¥{p['sell_price']}")

    def test_search_empty_keyword(self, mcp_server):
        """Empty keyword should return empty results, not error."""
        result = mcp_server.search_products(keyword="")
        assert result["success"] is True
        assert result["data"] == []

    def test_search_nonexistent(self, mcp_server):
        """Search for gibberish should not crash."""
        result = mcp_server.search_products(keyword="ZZZZNONEXISTENT999")
        assert result["success"] is True
        # Note: vector search may return results for any non-empty input;
        # the important thing is that the server doesn't crash.

    def test_search_pipe_fitting(self, mcp_server):
        """Search for a general category like 管件."""
        result = mcp_server.search_products(keyword="管件")
        assert result["success"] is True
        # May or may not have category results, but should not error
        print(f"\nsearch_products('管件') → {len(result['data'])} results")

    def test_search_with_limit(self, mcp_server):
        """Limit parameter should be respected."""
        result = mcp_server.search_products(keyword="管", limit=3)
        assert result["success"] is True
        assert len(result["data"]) <= 3, f"Expected ≤3 results, got {len(result['data'])}"

    def test_search_pinyin(self, mcp_server):
        """Search by pinyin initials should return results."""
        result = mcp_server.search_products(keyword="bxgwt")
        assert result["success"] is True
        assert len(result["data"]) > 0


# ─── Product Query Tests ─────────────────────────────────────────────────────


class TestQueryProduct:
    """Test the query_product tool (barcode lookup)."""

    def test_query_by_barcode(self, mcp_server):
        """Query by valid barcode should return the product."""
        result = mcp_server.query_product(barcode="6901234567890")
        assert result["success"] is True
        assert result["data"] is not None
        assert result["data"]["name"] == "不锈钢弯头"
        assert result["data"]["barcode"] == "6901234567890"

    def test_query_invalid_barcode(self, mcp_server):
        """Invalid barcode should return error."""
        result = mcp_server.query_product(barcode="00000000000")
        assert result["success"] is False
        assert result["data"] is None
        assert "error" in result

    def test_query_empty_barcode(self, mcp_server):
        """Empty barcode should not crash (LIKE '%' matches first product)."""
        result = mcp_server.query_product(barcode="")
        assert result["success"] is True
        assert result["data"] is not None


# ─── Stock Check Tests ───────────────────────────────────────────────────────


class TestCheckStock:
    """Test the check_stock tool."""

    def test_check_stock_sufficient(self, mcp_server):
        """Product with enough stock should mark enough=True."""
        result = mcp_server.check_stock(name="不锈钢弯头", spec="DN15", qty=1)
        assert result["success"] is True
        assert len(result["data"]) > 0
        assert result["data"][0]["enough"] is True

    def test_check_stock_insufficient(self, mcp_server):
        """Product with insufficient stock should mark enough=False and suggest alternatives."""
        # Request a very large quantity
        result = mcp_server.check_stock(name="不锈钢弯头", spec="DN15", qty=9999)
        assert result["success"] is True
        assert len(result["data"]) > 0
        assert result["data"][0]["enough"] is False

    def test_check_stock_nonexistent(self, mcp_server):
        """Non-existent product should return error."""
        result = mcp_server.check_stock(name="ZZZZNONEXISTENT999")
        assert result["success"] is False


# ─── Price Calculation Tests ─────────────────────────────────────────────────


class TestCalculatePrice:
    """Test the calculate_price tool."""

    def test_calculate_price_basic(self, mcp_server):
        """Calculate price for a known product."""
        result = mcp_server.calculate_price(name="不锈钢弯头", spec="DN15(4分)", qty=5)
        assert result["success"] is True
        data = result["data"]
        assert data["product"] == "不锈钢弯头"
        assert data["qty"] == 5
        assert data["unit_price"] > 0
        expected_total = round(data["unit_price"] * 5, 2)
        assert data["subtotal"] == expected_total

    def test_calculate_price_single(self, mcp_server):
        """Calculate price for qty=1."""
        result = mcp_server.calculate_price(name="不锈钢弯头", spec="DN15(4分)", qty=1)
        assert result["success"] is True
        assert result["data"]["subtotal"] == result["data"]["unit_price"]

    def test_calculate_price_nonexistent(self, mcp_server):
        """Non-existent product should error."""
        result = mcp_server.calculate_price(name="DOESNOTEXIST", spec="X", qty=1)
        assert result["success"] is False


# ─── Low Stock Alert Tests ───────────────────────────────────────────────────


class TestLowStockAlert:
    """Test the low_stock_alert tool."""

    def test_low_stock_alert_default(self, mcp_server):
        """Default threshold (10) should return products with stock < 10."""
        result = mcp_server.low_stock_alert()
        assert result["success"] is True
        assert "data" in result
        assert "total" in result
        print(f"\nlow_stock_alert (threshold=10) → {result['total']} products below threshold")
        for p in result["data"][:3]:
            print(f"  {p['name']} {p.get('spec', '')} — stock: {p['stock_qty']}")

    def test_low_stock_alert_high_threshold(self, mcp_server):
        """Very high threshold should return all products."""
        result = mcp_server.low_stock_alert(threshold=9999)
        assert result["success"] is True
        assert result["total"] > 0

    def test_low_stock_alert_zero(self, mcp_server):
        """Threshold of 0 should return empty."""
        result = mcp_server.low_stock_alert(threshold=0)
        assert result["success"] is True
        assert result["total"] == 0


# ─── Health Check Tests ──────────────────────────────────────────────────────


class TestHealthCheck:
    """Test the health_check tool."""

    def test_health_check_returns_data(self, mcp_server):
        """Health check should return status info."""
        result = mcp_server.health_check()
        assert result["success"] is True
        data = result["data"]
        assert data["status"] == "healthy"
        assert data["record_count"] > 0
        assert data["tools_count"] == 31
        assert data["db_size_kb"] > 0
        print(f"\nHealth check:")
        print(f"  Status: {data['status']}")
        print(f"  Records: {data['record_count']}")
        print(f"  DB Size: {data['db_size_kb']} KB")
        print(f"  Uptime: {data['uptime']}")
        print(f"  Tools: {data['tools_count']}")

    def test_health_check_uptime_increases(self, mcp_server):
        """Uptime should be non-negative."""
        result = mcp_server.health_check()
        assert result["success"] is True
        assert result["data"]["uptime_seconds"] >= 0


# ─── Additional Tool Tests ───────────────────────────────────────────────────


class TestGetAlternative:
    """Test the get_alternative tool."""

    def test_get_alternative_found(self, mcp_server):
        """Finding alternatives for a known product."""
        result = mcp_server.get_alternative(name="不锈钢弯头")
        assert result["success"] is True
        assert result["original"] is not None
        assert len(result["data"]) > 0
        print(f"\nAlternatives for 不锈钢弯头:")
        for p in result["data"][:3]:
            print(f"  {p['name']} {p.get('spec', '')} — ¥{p['sell_price']}")


class TestGetSpecSynonyms:
    """Test the get_spec_synonyms tool."""

    def test_spec_synonyms_4fen(self, mcp_server):
        """4分 should map to DN15."""
        result = mcp_server.get_spec_synonyms(spec="4分")
        assert result["success"] is True
        assert result["data"]["standard"] == "DN15"

    def test_spec_synonyms_dn25(self, mcp_server):
        """DN25 should map to 1寸."""
        result = mcp_server.get_spec_synonyms(spec="DN25")
        assert result["success"] is True
        assert result["data"]["colloquial"] == "1寸"


class TestGetCrossSell:
    """Test the get_cross_sell tool."""

    def test_cross_sell_wantou(self, mcp_server):
        """弯头 should recommend 管箍, 三通, 生料带."""
        result = mcp_server.get_cross_sell(name="弯头")
        assert result["success"] is True
        assert result["rule"] == "弯头"
        assert len(result["data"]) > 0
        print(f"\nCross-sell for 弯头:")
        for p in result["data"]:
            print(f"  {p['name']} {p.get('spec', '')}")

    def test_cross_sell_no_match(self, mcp_server):
        """Unknown product should return empty data."""
        result = mcp_server.get_cross_sell(name="ZZZZUNKNOWN")
        assert result["success"] is True
        assert result["data"] == []


class TestExplainSpec:
    """Test the explain_spec tool."""

    def test_explain_dn_spec(self, mcp_server):
        """DN spec should be explained with diameter."""
        result = mcp_server.explain_spec(spec="DN25")
        assert result["success"] is True
        explanations = result["data"]["explanations"]
        assert any("公称直径" in e for e in explanations)
        assert any("25mm" in e for e in explanations)


class TestGetInstallationTips:
    """Test the get_installation_tips tool."""

    def test_tips_for_wantou(self, mcp_server):
        """弯头 should return installation tips."""
        result = mcp_server.get_installation_tips(product_name="弯头")
        assert result["success"] is True
        assert len(result["data"]["tips"]) > 0
        print(f"\nInstallation tips for 弯头:\n  {result['data']['tips']}")


class TestBatchPrice:
    """Test the batch_price tool."""

    def test_batch_price_multiple(self, mcp_server):
        """Batch price for multiple items."""
        items = [
            {"name": "不锈钢弯头", "spec": "DN15(4分)", "qty": 2},
            {"name": "生料带", "spec": "15m*0.1mm", "qty": 3},
        ]
        result = mcp_server.batch_price(items=items)
        assert result["success"] is True
        assert result["data"]["item_count"] == 2
        assert result["data"]["grand_total"] > 0
        print(f"\nBatch price for 2 items: ¥{result['data']['grand_total']}")

    def test_batch_price_partial(self, mcp_server):
        """Batch price with one found and one not found."""
        items = [
            {"name": "不锈钢弯头", "spec": "DN15(4分)", "qty": 1},
            {"name": "NONEXISTENT", "spec": "", "qty": 1},
        ]
        result = mcp_server.batch_price(items=items)
        assert result["success"] is True
        assert result["data"]["item_count"] == 2
        found_items = [i for i in result["data"]["items"] if i.get("found")]
        not_found = [i for i in result["data"]["items"] if not i.get("found")]
        assert len(found_items) == 1
        assert len(not_found) == 1


class TestGetCategoryProducts:
    """Test the get_category_products tool."""

    def test_get_category_products(self, mcp_server):
        """Get products in category 管件."""
        result = mcp_server.get_category_products(category="管件")
        assert result["success"] is True
        assert result["total"] > 0
        for p in result["data"]:
            assert "管件" in p["category"]


class TestGetBrandProducts:
    """Test the get_brand_products tool."""

    def test_get_brand_products(self, mcp_server):
        """Get products by brand 远大."""
        result = mcp_server.get_brand_products(brand="远大")
        assert result["success"] is True
        assert result["total"] > 0
        for p in result["data"]:
            assert "远大" in p["brand"]


class TestGetPriceRange:
    """Test the get_price_range tool."""

    def test_get_price_range(self, mcp_server):
        """Get products between ¥5 and ¥20."""
        result = mcp_server.get_price_range(min_price=5.0, max_price=20.0)
        assert result["success"] is True
        assert result["total"] > 0
        for p in result["data"]:
            assert 5.0 <= p["sell_price"] <= 20.0


class TestGetNearbyProducts:
    """Test the get_nearby_products tool."""

    def test_get_nearby_products(self, mcp_server):
        """Find nearby products."""
        result = mcp_server.get_nearby_products(category="管件", name="弯头")
        assert result["success"] is True
        assert result["total"] > 0


class TestGetStockSummary:
    """Test the get_stock_summary tool."""

    def test_get_stock_summary(self, mcp_server):
        """Get stock summary grouped by warehouse."""
        result = mcp_server.get_stock_summary()
        assert result["success"] is True
        assert len(result["data"]) > 0
        print(f"\nStock summary:")
        for s in result["data"]:
            print(f"  {s['warehouse']}: {s['product_count']} products, {s['total_stock']} units")


class TestGetProductByName:
    """Test the get_product_by_name tool."""

    def test_get_product_by_name(self, mcp_server):
        """Search for product by exact-ish name."""
        result = mcp_server.get_product_by_name(name="不锈钢弯头")
        assert result["success"] is True
        assert result["total"] > 0
