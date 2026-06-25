# =============================================================================
# 老王3.0 - 五金店AI店员助手 | Docker Image
# =============================================================================
# Build:    docker build -t laowang3-mcp .
# Run:      docker run --rm -v ./data:/app/data laowang3-mcp
# Compose:  docker compose up -d
# =============================================================================

FROM python:3.10-slim

LABEL org.opencontainers.image.title="老王3.0 五金店AI店员助手"
LABEL org.opencontainers.image.description="Hardware store AI assistant MCP server"
LABEL org.opencontainers.image.source="https://github.com/laowang3/mcp-server"

# Prevent Python from writing .pyc and buffering stdout
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/app/data/wujin.db \
    FASTEMBED_CACHE_PATH=/app/models

# python:3.10-slim already has sqlite3 3.46.1 with FTS5 support

# Pre-cache the fastembed model (91MB) so pip install doesn't re-download
COPY models/ /app/models/

# Copy and install Python dependencies
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --index-url https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com -r /tmp/requirements.txt fastembed \
    && rm -rf /root/.cache/pip

# Create application directory
WORKDIR /app

# Copy application source code and data
COPY src/ ./src/
COPY data/ ./data/

# MCP stdio transport — no ports to expose.
CMD ["python3", "src/mcp_server.py"]
