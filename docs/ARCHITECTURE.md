# Architecture — 老王3.0 五金店AI店员助手

## Overview

老王3.0 is a **hardware store AI assistant** built on the OpenClaw Agent framework.
The system uses the **Model Context Protocol (MCP)** to connect an AI agent to a Python
backend that queries a local SQLite database.

## Architecture Diagram

```
┌─────────────────────────────────────────────────────┐
│                  终端 (QQ/微信)                       │
└──────────────────┬──────────────────────────────────┘
                   │  User sends: "有没有不锈钢弯头?"
                   ▼
┌─────────────────────────────────────────────────────┐
│              OpenClaw Agent (AI Engine)              │
│  ┌────────────────────────────────────────────────┐  │
│  │           Skill: laowang3-hardware              │  │
│  │  SKILL.md defines:                             │  │
│  │  - When to trigger (product queries)           │  │
│  │  - How to chain tool calls                     │  │
│  │  - Response formatting                         │  │
│  └────────────┬───────────────────────────────────┘  │
└───────────────┼─────────────────────────────────────┘
                │  MCP Protocol (JSON-RPC over stdio)
                ▼
┌─────────────────────────────────────────────────────┐
│          MCP Client (in OpenClaw runtime)            │
│  - Sends tool call: search_products("不锈钢弯头")     │
│  - Forwards response back to agent                   │
└──────────────┬──────────────────────────────────────┘
               │  stdin/stdout pipe
               ▼
┌─────────────────────────────────────────────────────┐
│           MCP Server (FastMCP + Python)              │
│  src/mcp_server.py                                   │
│                                                      │
│  20 Tools:                                           │
│  ├── search_products   泛化搜索 + 7层降级链           │
│  ├── query_product     条码精确查询                   │
│  ├── check_stock       库存检查 + 替代推荐            │
│  ├── calculate_price   报价计算                       │
│  ├── batch_price       批量报价                       │
│  ├── get_cross_sell    连带销售推荐                   │
│  ├── get_alternative   同品类替代推荐                │
│  ├── low_stock_alert   低库存告警                    │
│  ├── classify_category 分类判断                      │
│  ├── get_spec_synonyms 规格别名查询                  │
│  ├── explain_spec      规格含义解释                  │
│  ├── get_installation_tips 安装指导                  │
│  ├── get_category_products 按分类浏览               │
│  ├── get_brand_products 按品牌浏览                   │
│  ├── get_product_by_name 按名称搜索                 │
│  ├── get_price_range   按价格区间搜索                │
│  ├── get_stock_summary 库存统计汇总                  │
│  ├── get_nearby_products 同分类相似商品              │
│  ├── format_quote      格式化报价单                  │
│  └── health_check      服务健康检查                  │
└──────────────┬──────────────────────────────────────┘
               │  sqlite3
               ▼
┌─────────────────────────────────────────────────────┐
│           Database: SQLite (data/wujin.db)           │
│                                                      │
│  Tables:                                             │
│  ├── products         商品主表 (15条初始数据)        │
│  ├── products_fts     FTS5全文索引                   │
│  └── (triggers)       同步FTS索引                    │
│                                                      │
│  Knowledge (in code / knowledge/):                   │
│  ├── SPEC_ALIASES     规格别名映射                   │
│  ├── CROSS_SELL       连带销售规则                   │
│  ├── INTENT_MAP       意图扩展映射                   │
│  └── INSTALL_TIPS     安装技巧知识库                 │
└─────────────────────────────────────────────────────┘
```

## Data Flow

```
User: "有没有不锈钢弯头?"
  │
  ▼
OpenClaw Agent receives message
  │
  ▼
Skill laowang3-hardware triggers (matches product query)
  │
  ▼
MCP Client sends JSON-RPC:
  {"method":"tools/call","params":{"name":"search_products",
   "arguments":{"keyword":"不锈钢弯头"}}}
  │
  ▼
MCP Server receives call:
  1. Runs intent expansion (if applicable)
  2. Runs 7-layer search degradation chain:
     L1: Exact match (barcode/name)
     L2: LIKE fuzzy
     L3: FTS5 full-text search
     L4: Pinyin full
     L5: Pinyin initials
     L6: Category fallback
     L7: jieba token search
  3. Returns JSON response
  │
  ▼
MCP Client receives response → Agent formats reply
  │
  ▼
Return to user: "找到 2 个商品:
   1. 不锈钢弯头 DN15(4分) ¥5.0 (库存:200)
   2. 不锈钢弯头 DN20(6分) ¥7.0 (库存:150)"
```

## File Structure

```
laowang3/
├── PRD.md                   # Product Requirements Document
├── README.md                # Project overview
├── requirements.txt         # Python dependencies
├── Makefile                 # Common task runner
├── .gitignore               # Git ignores
│
├── src/                     # Python backend
│   ├── __init__.py
│   └── mcp_server.py        # Main MCP server (20 tools)
│
├── data/
│   └── wujin.db             # SQLite database
│
├── tests/
│   ├── __init__.py
│   └── test_mcp_server.py   # Pytest test suite
│
├── scripts/                 # Shell scripts
│   ├── run_mcp_server.sh    # Launch MCP server via stdio
│   └── test_query.sh        # Quick query test
│
├── docs/
│   ├── ARCHITECTURE.md      # This file
│   └── DEV-WORKFLOW.md      # Development workflow guide
│
├── knowledge/               # Hardware knowledge base (from 老王2.0)
│   ├── 五金店知识库大全.md
│   ├── 五金店知识库.md
│   ├── 五金店AI项目规划.md
│   └── 五金店AI完整技术文档.md
│
└── plugins/
    └── laowang3-hardware/   # OpenClaw plugin/Skill
        ├── meta.json
        ├── SKILL.md         # Skill definition
        ├── scripts/query.sh
        └── references/spec-aliases.md
```

## Key Design Decisions

### 1. All-in-One File
The entire MCP server is in **`src/mcp_server.py`** (~676 lines). For a project of this
scope (20 tools, ~15 products), a single file keeps things simple. If the product catalog
grows beyond 500+ products, the tools can be split into `src/tools/` submodules.

### 2. stdio Transport Only
The MCP server uses **stdio transport** (stdin/stdout pipes), not HTTP. This is the
simplest transport and works directly with OpenClaw's MCP client without needing
network configuration, port management, or authentication.

### 3. Lazy DB Connection
The database is connected lazily on first use (`get_db()`). The `db_warmup()` function
runs on module import to:
- Add computed columns (pinyin, initials) if missing
- Pre-load jieba dictionary
- Verify database integrity

### 4. Search Degradation Chain
The 7-layer search chain ensures that even with typos, pinyin input, or vague descriptions,
the user gets useful results. Each layer tries a different approach and returns results
as soon as one succeeds.

### 5. In-Memory Knowledge
SPEC_ALIASES, CROSS_SELL, INTENT_MAP, and INSTALL_TIPS are hardcoded Python dicts.
This avoids the need for additional database tables and keeps lookup fast.
For larger knowledge bases, these could be moved to JSON files or DB tables.

### 6. Symbolic Data Reference
Product data references (names, barcodes) live only in the database, not in the code.
The test file reads from the real database, so tests always run against current data.

## How to Add New Tools

1. **Define the tool in `src/mcp_server.py`**:
   ```python
   @mcp.tool(description="Your tool description")
   def your_new_tool(param1: str, param2: int = 10) -> dict:
       \"\"\"中文描述\"\"\"
       try:
           # Your logic here
           return {"success": True, "data": result, "error": None}
       except Exception as e:
           return {"success": False, "data": None, "error": str(e)}
   ```

2. **Update PRD.md** — Add the new tool to the MCP Tools table.

3. **Update SKILL.md** — Add instructions for the AI agent on how to use this tool.

4. **Add tests** in `tests/test_mcp_server.py`.

## How to Extend the Knowledge Base

### Spec Aliases (SPEC_ALIASES)
Add entries to the `SPEC_ALIASES` dict in `mcp_server.py`:
```python
"新口语": "新标准",
```

### Cross-Sell Rules (CROSS_SELL)
Add entries to the `CROSS_SELL` dict:
```python
"新商品": ["关联商品1", "关联商品2"],
```

### Intent Expansion (INTENT_MAP)
Add intent patterns for natural language understanding:
```python
"新场景": ["关键词1", "关键词2"],
```

### Installation Tips (INSTALL_TIPS)
Add installation guidance:
```python
"新商品": "安装提示文字",
```

## Development Workflow

See **[DEV-WORKFLOW.md](DEV-WORKFLOW.md)** for:
- Setup & installation
- Running the server
- Testing
- Debugging
- Adding products to the database
- Git conventions
