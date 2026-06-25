#!/bin/bash
# Launch 老王3.0 MCP Server via stdio
# Usage: ./scripts/run_mcp_server.sh
#
# Connects to FastMCP server using stdio transport.
# The server reads JSON-RPC from stdin and writes responses to stdout.
# Typically invoked by OpenClaw Agent's MCP client.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$PROJECT_ROOT"

# Check if database exists
if [ ! -f "data/wujin.db" ]; then
    echo "ERROR: Database not found at data/wujin.db" >&2
    echo "Run 'make db-init' to create database schema" >&2
    exit 1
fi

# Launch MCP Server (stdio transport)
exec python3 -c "from src.mcp_server import mcp; mcp.run(transport='stdio')"
