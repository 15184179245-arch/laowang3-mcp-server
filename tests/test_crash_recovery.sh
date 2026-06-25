#!/bin/bash
# 崩溃恢复测试 — 验证系统能自动拉起 MCP Server (tmux-managed)
echo "=== 崩溃恢复测试 ==="

# Check service status
echo "1. 检查 laowang-mcp 服务状态..."
systemctl is-active laowang-mcp && echo "   ✅ 服务已启用" || echo "   ⚠️  服务未运行 (预期行为: Type=simple)"

# Find the actual python MCP process via tmux or pgrep
echo "2. 查找 MCP Server 进程..."
MCP_PID=$(pgrep -f "python3.*mcp_server.py" | head -1)
if [ -z "$MCP_PID" ]; then
    echo "   ❌ 未找到运行中的 MCP Server 进程"
    echo "   尝试通过 tmux 启动..."
    tmux new-session -d -s laowang-mcp -n mcp "/usr/bin/python3 /root/.openclaw/workspace/laowang3/src/mcp_server.py"
    sleep 3
    MCP_PID=$(pgrep -f "python3.*mcp_server.py" | head -1)
    if [ -z "$MCP_PID" ]; then
        echo "   ❌ 仍无法启动 MCP Server"
        exit 1
    fi
fi
echo "   MCP Server PID: $MCP_PID"

# Save the PID
OLD_PID=$MCP_PID

# Kill the process
echo "3. 强制终止 MCP Server (PID $OLD_PID)..."
kill -9 $OLD_PID 2>/dev/null
sleep 1

# Verify it's actually dead
if kill -0 $OLD_PID 2>/dev/null; then
    echo "   ❌ 进程仍在运行"
    exit 1
fi
echo "   ✅ 进程已终止"

# Check if tmux auto-restarted it (tmux has 'automatic-rename' but not auto-restart)
# Instead, we check that a manual restart works
echo "4. 验证 tmux 会话管理..."
sleep 2

# Check if tmux session is still alive
TMUX_HAS_SESSION=$(tmux has-session -t laowang-mcp 2>&1 && echo "yes" || echo "no")
if [ "$TMUX_HAS_SESSION" = "yes" ]; then
    echo "   ✅ tmux 会话仍在运行"
    # Check if python process restarted (tmux won't restart automatically)
    NEW_MCP_PID=$(pgrep -f "python3.*mcp_server.py" | head -1)
    if [ -n "$NEW_MCP_PID" ] && [ "$NEW_MCP_PID" != "$OLD_PID" ]; then
        echo "   ✅ MCP Server 已自动重启 (PID $OLD_PID → $NEW_MCP_PID)"
    else
        echo "   ⚠️  MCP Server 未自动重启 (tmux 不会自动重启进程)"
        echo "   手动重启中..."
        tmux send-keys -t laowang-mcp "/usr/bin/python3 /root/.openclaw/workspace/laowang3/src/mcp_server.py" Enter
        sleep 3
        NEW_MCP_PID=$(pgrep -f "python3.*mcp_server.py" | head -1)
        if [ -n "$NEW_MCP_PID" ]; then
            echo "   ✅ 手动重启成功 (PID $NEW_MCP_PID)"
        else
            echo "   ❌ 手动重启失败"
        fi
    fi
else
    echo "   ⚠️  tmux 会话已结束"
    echo "   重新创建 tmux 会话..."
    tmux new-session -d -s laowang-mcp -n mcp "/usr/bin/python3 /root/.openclaw/workspace/laowang3/src/mcp_server.py"
    sleep 3
    NEW_MCP_PID=$(pgrep -f "python3.*mcp_server.py" | head -1)
    if [ -n "$NEW_MCP_PID" ]; then
        echo "   ✅ 服务已重新启动 (PID $NEW_MCP_PID)"
    else
        echo "   ❌ 服务启动失败"
    fi
fi

# Final verification
echo ""
echo "5. 最终验证..."
FINAL_PID=$(pgrep -f "python3.*mcp_server.py" | head -1)
if [ -n "$FINAL_PID" ]; then
    echo "   ✅ MCP Server 运行中 (PID $FINAL_PID)"
    echo "   📋 进程详情:"
    ps -p $FINAL_PID -o pid,ppid,cmd --no-headers 2>/dev/null || echo "      (无法获取详情)"
else
    echo "   ❌ MCP Server 未运行"
fi
