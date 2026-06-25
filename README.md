# 老王3.0 - 五金店AI店员助手 🔧

> 帮店员快速干活、少出错、多卖货

## 概述

老王3.0 是全新重构的五金店AI店员助手。基于 OpenClaw Agent 架构，通过 MCP 协议连接 Python 后端，在 QQ/微信等终端上为店员提供**商品搜索、库存查询、报价计算、连带销售推荐、知识问答**等核心功能。

## 项目原则

- **简单够用** — 不堆砌功能，解决实际痛点
- **本地优先** — 数据本地化，零额外服务费用
- **快速响应** — 搜索 < 300ms，不拖慢店员节奏

## 目录结构

```
laowang3/
├── PRD.md              # 产品需求文档
├── README.md           # 本文件
├── requirements.txt    # Python 依赖
├── data/              # 数据库目录（wujin.db）
├── src/               # Python 源码
│   ├── __init__.py
│   ├── tools/         # MCP 工具实现
│   └── utils/         # 工具函数
├── tests/             # 测试
├── docs/              # 文档
├── knowledge/         # 五金知识库（来自老王2.0）
└── plugins/           # OpenClaw 插件
    └── laowang3-hardware/  # 商品查询/推荐 Skill
```

## 技术栈

| 组件 | 技术 |
|------|------|
| 运行时 | Python >= 3.10 |
| 数据库 | SQLite >= 3.37 |
| 框架 | FastMCP >= 3.4 |
| 协议 | MCP (Model Context Protocol) |
| 终端 | QQ / 微信 Bot |
| 分词 | jieba / pypinyin |

## 快速开始

```bash
# 1. 安装依赖
pip install -r requirements.txt
pip install fastembed       # 可选, 语义搜索

# 2. 启动 MCP Server (stdio 模式)
python src/mcp_server.py

# 3. 测试运行
echo '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"health_check","arguments":{}}}' | python3 src/mcp_server.py
```

## Docker 部署

### 前提条件
- Docker >= 24.0
- Docker Compose >= 2.20

### 快速启动 (Docker Compose)

```bash
# 构建并启动
docker compose up -d

# 查看日志
docker compose logs -f

# 测试连接
echo '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"health_check","arguments":{}}}' | docker exec -i laowang3-mcp python3 src/mcp_server.py

# 停止
docker compose down
```

### 手动构建

```bash
docker build -t laowang3-mcp .
docker run -d --name laowang3-mcp -v ./data:/app/data -e DB_PATH=/app/data/wujin.db laowang3-mcp
```

### 在 OpenClaw 中配置

编辑 `~/.openclaw/openclaw.json`, 添加 MCP 服务器配置:

```json
"mcp": {
  "servers": {
    "wujin": {
      "command": "python3",
      "args": ["/root/.openclaw/workspace/laowang3/src/mcp_server.py"],
      "env": {
        "DB_PATH": "/root/.openclaw/workspace/laowang3/data/wujin.db"
      }
    }
  }
}
```

使用 Docker 模式时:

```json
"mcp": {
  "servers": {
    "wujin": {
      "command": "docker",
      "args": ["exec", "-i", "laowang3-mcp", "python3", "src/mcp_server.py"],
      "env": {
        "DB_PATH": "/app/data/wujin.db"
      }
    }
  }
}
```

## 一键迁移 (服务器迁移)

### 在源服务器上打包

```bash
cd /root/.openclaw/workspace/laowang3
chmod +x deploy.sh

# 打包项目 (包含源码、数据库、OpenClaw 配置、知识库)
./deploy.sh package
# 输出: laowang3-full.tar.gz
```

### 传到目标服务器

```bash
scp laowang3-full.tar.gz user@new-server:~
```

### 在目标服务器上还原

```bash
# 解压并一键还原
./deploy.sh restore ~/laowang3-full.tar.gz
```

`deploy.sh` 自动完成:
1. ✅ 检查运行环境 (python3, sqlite3)
2. ✅ 安装 Python 依赖
3. ✅ 还原 OpenClaw 配置
4. ✅ 还原 QQ Bot 知识库
5. ✅ 验证数据库完整性
6. ✅ 测试 MCP Server 启动

### Docker 模式

```bash
# 构建 Docker 镜像并启动
./deploy.sh docker
```

## 目录结构

```
laowang3/
├── PRD.md              # 产品需求文档
├── README.md           # 本文件
├── requirements.txt    # Python 依赖
├── Dockerfile          # Docker 镜像构建
├── docker-compose.yml  # Docker Compose 编排
├── .dockerignore       # Docker 构建排除
├── deploy.sh           # 一键打包/还原/部署脚本
├── data/              # 数据库目录（wujin.db）
├── src/               # Python 源码
│   ├── __init__.py
│   ├── mcp_server.py  # MCP Server 主入口
│   ├── tools/         # MCP 工具实现
│   └── utils/         # 工具函数
├── tests/             # 测试
├── docs/              # 文档
├── knowledge/         # 五金知识库
├── scripts/           # 辅助脚本
└── plugins/           # OpenClaw 插件
    └── laowang3-hardware/  # 商品查询/推荐 Skill
```

## License

MIT
