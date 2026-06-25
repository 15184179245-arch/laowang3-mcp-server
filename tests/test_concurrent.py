#!/usr/bin/env python3
"""并发压力测试 — 测试MCP Server在高并发下的稳定性"""
import subprocess, time, threading, json, sys

SERVER_SCRIPT = "/root/.openclaw/workspace/laowang3/src/mcp_server.py"
QUERIES = ["螺丝", "水管", "电线", "开关", "膨胀螺栓", "水龙头", "灯泡", "灭火器", "油漆", "胶带"]

def send_request(proc, req_id, query, results):
    """Send one MCP request and measure response time"""
    req = json.dumps({
        "jsonrpc": "2.0", "id": req_id,
        "method": "tools/call",
        "params": {"name": "search_products", "arguments": {"keyword": query}}
    }) + "\n"
    start = time.time()
    proc.stdin.write(req.encode())
    proc.stdin.flush()
    out = proc.stdout.readline()
    elapsed = time.time() - start
    results.append({"req_id": req_id, "query": query, "elapsed_ms": round(elapsed*1000), "response": out.decode().strip()[:100]})

def run_concurrent_test(num_requests):
    """Launch num_requests concurrent requests to the MCP server"""
    proc = subprocess.Popen(
        ["python3", SERVER_SCRIPT],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    # Wait for server to start
    time.sleep(0.5)
    
    results = []
    threads = []
    for i in range(num_requests):
        t = threading.Thread(target=send_request, args=(proc, i+1, QUERIES[i % len(QUERIES)], results))
        threads.append(t)
    
    start = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    total_time = time.time() - start
    
    proc.terminate()
    proc.wait()
    
    # Stats
    times = [r["elapsed_ms"] for r in results]
    return {
        "num_requests": num_requests,
        "total_time_ms": round(total_time * 1000),
        "avg_ms": round(sum(times)/len(times)),
        "min_ms": min(times),
        "max_ms": max(times),
        "success": len(results),
        "results": results
    }

if __name__ == "__main__":
    print("=" * 60)
    print("MCP Server 并发压力测试")
    print("=" * 60)
    
    for n in [1, 3, 5, 10]:
        print(f"\n--- 并发请求数: {n} ---")
        try:
            stats = run_concurrent_test(n)
            print(f"  总耗时: {stats['total_time_ms']}ms")
            print(f"  平均: {stats['avg_ms']}ms | 最小: {stats['min_ms']}ms | 最大: {stats['max_ms']}ms")
            print(f"  成功率: {stats['success']}/{n}")
        except Exception as e:
            print(f"  测试失败: {e}")
    
    print("\n测试完成!")
