#!/usr/bin/env bash
# =============================================================================
# 老王3.0 - 五金店AI店员助手 | 一键部署/迁移脚本
# =============================================================================
# 用法:
#   ./deploy.sh                    # 打包当前项目为 tarball
#   ./deploy.sh restore <tarball>  # 从 tarball 恢复到当前服务器
#   ./deploy.sh docker             # 构建 Docker 镜像并启动
#
# 打包内容:
#   - 项目全部源码 (src/ data/ requirements.txt 等)
#   - OpenClaw 配置 (openclaw-config.json)
#   - QQ Bot 知识库文件
#   - Docker 构建文件 (Dockerfile, compose, .dockerignore)
# =============================================================================

set -euo pipefail

# ─── 颜色输出 ─────────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

info()  { echo -e "${BLUE}[INFO]${NC}  $*"; }
ok()    { echo -e "${GREEN}[OK]${NC}    $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*"; }
fatal() { error "$*"; exit 1; }

# ─── 项目路径 ─────────────────────────────────────────────────────────────────
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

# 路径常量
SRC_DIR="$PROJECT_DIR/src"
DATA_DIR="$PROJECT_DIR/data"
OPENCLAW_CONFIG_SRC="${HOME}/.openclaw/openclaw.json"
OPENCLAW_CONFIG_DST="$PROJECT_DIR/openclaw-config.json"
QQBOT_KB_SRC="${HOME}/.openclaw/agents/qqbot/workspace/knowledge"
QQBOT_KB_DST="$PROJECT_DIR/knowledge"
TARBALL_NAME="laowang3-full.tar.gz"

# ─── 辅助函数 ─────────────────────────────────────────────────────────────────

# 检查依赖是否存在
check_prereqs() {
    local mode="${1:-all}"
    local missing=0

    info "检查运行环境..."

    if [[ "$mode" == "all" || "$mode" == "native" ]]; then
        command -v python3 >/dev/null 2>&1 || { warn "python3 未安装"; missing=1; }
        command -v sqlite3 >/dev/null 2>&1 || { warn "sqlite3 未安装 (可选)"; }
    fi

    if [[ "$mode" == "all" || "$mode" == "docker" ]]; then
        command -v docker >/dev/null 2>&1 || { warn "docker 未安装"; missing=1; }
        command -v docker compose >/dev/null 2>&1 || command -v docker-compose >/dev/null 2>&1 || { warn "docker compose 未安装"; missing=1; }
    fi

    if [[ "$missing" -eq 1 ]]; then
        fatal "缺少必要依赖，请先安装后重试"
    fi

    ok "运行环境检查通过"
}

# ─── 打包模式 ─────────────────────────────────────────────────────────────────
do_package() {
    echo ""
    echo "═══════════════════════════════════════════════════════════════"
    echo "   老王3.0 打包工具"
    echo "═══════════════════════════════════════════════════════════════"
    echo ""

    # 1. 检查项目文件完整性
    info "检查项目文件..."
    [[ -d "$SRC_DIR" ]]     || fatal "源码目录不存在: $SRC_DIR"
    [[ -f "$SRC_DIR/mcp_server.py" ]] || fatal "MCP Server 不存在: $SRC_DIR/mcp_server.py"
    [[ -f "$PROJECT_DIR/requirements.txt" ]] || fatal "requirements.txt 不存在"
    ok "项目文件完整"

    # 2. 备份 OpenClaw 配置
    info "备份 OpenClaw 配置..."
    if [[ -f "$OPENCLAW_CONFIG_SRC" ]]; then
        cp "$OPENCLAW_CONFIG_SRC" "$OPENCLAW_CONFIG_DST"
        ok "配置文件已备份: openclaw-config.json"
    else
        warn "OpenClaw 配置文件不存在: $OPENCLAW_CONFIG_SRC (跳过)"
    fi

    # 3. 备份 QQ Bot 知识库
    info "备份 QQ Bot 知识库..."
    if [[ -d "$QQBOT_KB_SRC" ]]; then
        mkdir -p "$QQBOT_KB_DST"
        cp -r "$QQBOT_KB_SRC"/* "$QQBOT_KB_DST/" 2>/dev/null || true
        local kb_count
        kb_count=$(ls -1 "$QQBOT_KB_DST" 2>/dev/null | wc -l)
        ok "知识库已备份: $kb_count 个文件"
    else
        warn "QQ Bot 知识库不存在: $QQBOT_KB_SRC (跳过)"
    fi

    # 4. 打包
    echo ""
    info "打包项目中..."

    local tar_path="/tmp/${TARBALL_NAME}"
    # 清理上次打包
    [[ -f "$tar_path" ]] && rm "$tar_path"
    [[ -f "$PROJECT_DIR/$TARBALL_NAME" ]] && rm "$PROJECT_DIR/$TARBALL_NAME"

    # 创建 tarball (exclude 不需要的文件)
    tar -czf "$tar_path" \
        --exclude="__pycache__" \
        --exclude="*.pyc" \
        --exclude=".pytest_cache" \
        --exclude=".git" \
        --exclude=".omo" \
        --exclude="*.tar.gz" \
        --exclude="deploy.sh" \
        \
        src/ \
        data/ \
        knowledge/ \
        plugins/ \
        scripts/ \
        tests/ \
        docs/ \
        Makefile \
        PRD.md \
        README.md \
        requirements.txt \
        Dockerfile \
        docker-compose.yml \
        .dockerignore \
        openclaw-config.json 2>/dev/null || true

    # 检查打包结果大小
    if [[ -f "$tar_path" ]]; then
        local size
        size=$(du -h "$tar_path" | cut -f1)
        mv "$tar_path" "$PROJECT_DIR/$TARBALL_NAME"
        echo ""
        ok "═══════════════════════════════════════════════════════"
        ok "  打包完成!"
        ok "  文件: $PROJECT_DIR/$TARBALL_NAME"
        ok "  大小: $size"
        ok "═══════════════════════════════════════════════════════"
        echo ""
        echo "  迁移到新服务器:"
        echo "    scp $PROJECT_DIR/$TARBALL_NAME user@new-server:~/"
        echo "    ssh user@new-server"
        echo "    ./deploy.sh restore ~/$TARBALL_NAME"
        echo ""
    else
        fatal "打包失败: tarball 未生成"
    fi
}

# ─── 还原模式 ─────────────────────────────────────────────────────────────────
do_restore() {
    local tarball="$1"

    echo ""
    echo "═══════════════════════════════════════════════════════════════"
    echo "   老王3.0 还原工具"
    echo "═══════════════════════════════════════════════════════════════"
    echo ""

    # 1. 验证 tarball
    info "验证安装包..."
    [[ -f "$tarball" ]] || fatal "文件不存在: $tarball"
    file "$tarball" | grep -q "gzip compressed" || fatal "文件不是有效的 gzip 压缩包"
    ok "安装包验证通过"

    # 2. 检查目标目录
    local install_dir
    install_dir="$(dirname "$tarball")/laowang3"
    if [[ -d "$install_dir" ]]; then
        warn "目标目录已存在: $install_dir"
        read -rp "是否覆盖? [y/N] " confirm
        [[ "$confirm" =~ ^[Yy]$ ]] || fatal "已取消"
        rm -rf "$install_dir"
    fi

    # 3. 解压
    info "解压到: $install_dir"
    mkdir -p "$install_dir"
    tar -xzf "$tarball" -C "$install_dir"
    ok "解压完成"

    cd "$install_dir"

    # 4. 检查 Python 环境
    echo ""
    info "配置 Python 环境..."
    check_prereqs "native"

    # 安装 Python 依赖
    if [[ -f "requirements.txt" ]]; then
        info "安装 Python 依赖..."
        pip install --no-cache-dir -r requirements.txt fastembed 2>&1 | tail -5
        ok "Python 依赖安装完成"
    fi

    # 5. 还原 OpenClaw 配置
    echo ""
    if [[ -f "openclaw-config.json" ]]; then
        info "还原 OpenClaw 配置..."
        local config_dir="${HOME}/.openclaw"
        mkdir -p "$config_dir"

        # 备份旧配置
        if [[ -f "$config_dir/openclaw.json" ]]; then
            local bak="${config_dir}/openclaw.json.bak.$(date +%Y%m%d_%H%M%S)"
            cp "$config_dir/openclaw.json" "$bak"
            ok "旧配置已备份: $bak"
        fi

        cp "openclaw-config.json" "$config_dir/openclaw.json"
        ok "OpenClaw 配置已还原"
    fi

    # 6. 还原 QQ Bot 知识库
    echo ""
    if [[ -d "knowledge" && "$(ls -A knowledge/ 2>/dev/null)" ]]; then
        info "还原 QQ Bot 知识库..."
        local kb_dir="${HOME}/.openclaw/agents/qqbot/workspace/knowledge"
        mkdir -p "$kb_dir"
        cp -r knowledge/* "$kb_dir/"
        ok "知识库已还原"
    else
        info "知识库目录为空，跳过"
    fi

    # 7. 验证数据库
    echo ""
    info "验证数据库..."
    if [[ -f "data/wujin.db" ]]; then
        local db_size
        db_size=$(du -h "data/wujin.db" | cut -f1)
        local db_tables
        db_tables=$(python3 -c "import sqlite3; c=sqlite3.connect('data/wujin.db'); print(c.execute('SELECT COUNT(*) FROM products').fetchone()[0])" 2>/dev/null || echo "0")
        ok "数据库: $db_size, $db_tables 条商品记录"
    else
        warn "数据库文件不存在: data/wujin.db"
        warn "请将 wujin.db 放到 $install_dir/data/ 目录"
    fi

    # 8. 测试 MCP Server 启动
    echo ""
    info "测试 MCP Server 启动..."
    if python3 -c "from src.mcp_server import mcp; print('MCP Server 模块加载成功')" 2>&1; then
        ok "MCP Server 模块加载成功"
    else
        warn "MCP Server 模块加载失败 (可查日志排查)"
    fi

    # 9. 总结
    echo ""
    echo "═══════════════════════════════════════════════════════════════"
    ok "  还原完成!"
    echo ""
    echo "  项目目录: $install_dir"
    echo ""
    echo "  启动 MCP Server (stdio):"
    echo "    cd $install_dir && python3 src/mcp_server.py"
    echo ""
    echo "  构建 Docker 镜像:"
    echo "    cd $install_dir && docker compose build"
    echo ""
    echo "  启动 Docker:"
    echo "    cd $install_dir && docker compose up -d"
    echo ""
    echo "  验证运行状态:"
    echo "    echo '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"health_check\",\"arguments\":{}}}' | docker exec -i laowang3-mcp python3 src/mcp_server.py"
    echo ""
    echo "═══════════════════════════════════════════════════════════════"
}

# ─── Docker 模式 ──────────────────────────────────────────────────────────────
do_docker() {
    echo ""
    echo "═══════════════════════════════════════════════════════════════"
    echo "   老王3.0 Docker 构建与启动"
    echo "═══════════════════════════════════════════════════════════════"
    echo ""

    check_prereqs "docker"

    # 1. 检查数据库
    if [[ ! -f "data/wujin.db" ]]; then
        warn "数据库文件不存在: data/wujin.db"
        warn "Docker 容器将使用空数据库启动"
    else
        ok "数据库就绪: $(du -h data/wujin.db | cut -f1)"
    fi

    # 2. 构建镜像
    echo ""
    info "构建 Docker 镜像..."
    docker compose build 2>&1 | tail -5
    ok "Docker 镜像构建完成"

    # 3. 检查是否已有同名容器运行
    if docker ps --format '{{.Names}}' | grep -q '^laowang3-mcp$'; then
        warn "容器 'laowang3-mcp' 已在运行，正在重新启动..."
        docker compose down
    fi

    # 4. 启动容器
    info "启动 MCP Server 容器..."
    docker compose up -d 2>&1
    ok "容器已启动"

    # 5. 等待健康检查
    info "等待健康检查通过..."
    local attempt=0
    local max_attempts=12
    while [[ $attempt -lt $max_attempts ]]; do
        if docker ps --filter "name=laowang3-mcp" --filter "health=healthy" --format "healthy" | grep -q "healthy"; then
            ok "健康检查通过!"
            break
        fi
        if docker ps --filter "name=laowang3-mcp" --filter "status=running" --format "running" | grep -q "running"; then
            # Container is running but health may not have started yet
            sleep 2
        else
            # Check if container exited
            if ! docker ps -a --filter "name=laowang3-mcp" --format "exists" | grep -q "exists"; then
                fatal "容器启动失败"
            fi
            local status
            status=$(docker ps -a --filter "name=laowang3-mcp" --format "{{.Status}}")
            if echo "$status" | grep -q "Exited"; then
                error "容器已退出! 查看日志:"
                docker logs laowang3-mcp
                fatal "容器异常退出"
            fi
        fi
        sleep 5
        attempt=$((attempt + 1))
    done

    if [[ $attempt -ge $max_attempts ]]; then
        warn "健康检查超时, 但容器可能仍在运行"
    fi

    # 6. 验证
    echo ""
    info "验证 MCP Server 运行..."
    if docker exec -i laowang3-mcp python3 -c "from src.mcp_server import mcp; print('OK')" 2>/dev/null; then
        ok "MCP Server 运行正常"
    else
        warn "MCP Server 验证失败, 查看日志:"
        docker logs laowang3-mcp --tail 20
    fi

    # 7. 总结
    echo ""
    echo "═══════════════════════════════════════════════════════════════"
    ok "  Docker 部署完成!"
    echo ""
    echo "  容器名称: laowang3-mcp"
    echo ""
    echo "  连接到 MCP Server:"
    echo "    docker exec -i laowang3-mcp python3 src/mcp_server.py"
    echo ""
    echo "  查看日志:"
    echo "    docker compose logs -f"
    echo ""
    echo "  停止服务器:"
    echo "    docker compose down"
    echo ""
    echo "  在 OpenClaw 中使用 (openclaw.json):"
    echo '    "mcp": {'
    echo '      "servers": {'
    echo '        "wujin": {'
    echo '          "command": "docker",'
    echo '          "args": ["exec", "-i", "laowang3-mcp", "python3", "src/mcp_server.py"],'
    echo '          "env": { "DB_PATH": "/app/data/wujin.db" }'
    echo '        }'
    echo '      }'
    echo '    }'
    echo ""
    echo "═══════════════════════════════════════════════════════════════"
}

# ─── 主命令分发 ───────────────────────────────────────────────────────────────
main() {
    local cmd="${1:-package}"
    shift 2>/dev/null || true

    case "$cmd" in
        package|-p|--package)
            do_package
            ;;
        restore|-r|--restore)
            [[ $# -ge 1 ]] || fatal "用法: $0 restore <tarball-path>"
            do_restore "$1"
            ;;
        docker|-d|--docker)
            do_docker
            ;;
        help|-h|--help)
            echo "用法: $0 <command> [options]"
            echo ""
            echo "命令:"
            echo "  package        打包当前项目为 tarball (默认)"
            echo "  restore <file> 从 tarball 还原项目"
            echo "  docker         构建 Docker 镜像并启动"
            echo "  help           显示帮助"
            echo ""
            echo "示例:"
            echo "  $0 package                        # 打包"
            echo "  $0 restore laowang3-full.tar.gz   # 还原"
            echo "  $0 docker                         # Docker 部署"
            echo ""
            exit 0
            ;;
        *)
            fatal "未知命令: $cmd  用法: $0 [package|restore|docker|help]"
            ;;
    esac
}

main "$@"
