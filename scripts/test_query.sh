#!/bin/bash
# Test: send a JSON-RPC query to the MCP server via stdio
# Usage: ./scripts/test_query.sh "不锈钢弯头"
#
# Sends a search_products tool call to the MCP server and
# pipes the JSON-RPC request through the stdio transport.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Default query
QUERY="${1:-不锈钢弯头}"

echo "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"search_products\",\"arguments\":{\"keyword\":\"$QUERY\"}}}" | bash "$SCRIPT_DIR/run_mcp_server.sh"
