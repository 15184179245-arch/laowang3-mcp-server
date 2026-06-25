#!/usr/bin/env python3
"""Fallback & health check tests for the 老王3.0 MCP Server"""
import json, time, sys

SERVER_SCRIPT = "/root/.openclaw/workspace/laowang3/src/mcp_server.py"

def call_tool(name, args, timeout=10):
    """Call an MCP tool and return the result"""
    import subprocess
    proc = subprocess.Popen(
        ["python3", SERVER_SCRIPT],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    import time as t
    t.sleep(0.3)
    
    req = json.dumps({
        "jsonrpc": "2.0", "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": args}
    }) + "\n"
    start = t.time()
    proc.stdin.write(req.encode())
    proc.stdin.flush()
    out = proc.stdout.readline()
    elapsed = t.time() - start
    proc.terminate()
    proc.wait()
    
    try:
        resp = json.loads(out.decode().strip())
        return resp.get("result", {}), round(elapsed*1000)
    except:
        return {"error": "parse failed", "raw": out.decode().strip()[:200]}, round(elapsed*1000)

if __name__ == "__main__":
    print("=" * 60)
    print("MCP Server 工具健康检查")
    print("=" * 60)
    
    tools_to_test = [
        ("health_check", {}),
        ("search_products", {"keyword": "螺丝", "limit": 3}),
        ("never_say_no", {"keyword": "螺丝", "limit": 3}),
        ("semantic_search", {"keyword": "需要固定东西到墙上", "limit": 3}),
        ("search_by_image", {"image_description": "一个白色的圆形的挂在墙上的灯", "limit": 3}),
        ("get_product_location", {"keyword": "膨胀螺栓"}),
        ("check_stock", {"name": "膨胀螺栓", "spec": "M10*80", "qty": 5}),
        ("classify_category", {"keyword": "水管漏水"}),
    ]
    
    all_ok = True
    for tool_name, args in tools_to_test:
        try:
            result, elapsed = call_tool(tool_name, args)
            success = "error" not in result or result.get("error") is None
            status = "✅" if success else "❌"
            print(f"  {status} {tool_name} ({elapsed}ms)")
            if not success:
                all_ok = False
                print(f"     ERROR: {result.get('error', str(result))[:200]}")
        except Exception as e:
            print(f"  ❌ {tool_name} — CRASHED: {e}")
            all_ok = False
    
    print(f"\n{'全部通过!' if all_ok else '有失败!'}")
    sys.exit(0 if all_ok else 1)
