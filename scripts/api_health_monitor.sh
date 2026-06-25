#!/bin/bash
# API Health Monitor - checks MiMo, Zhipu, and OpenCode Go APIs
LOG_FILE="/root/.openclaw/logs/api_alerts.log"
mkdir -p "$(dirname "$LOG_FILE")"
timestamp=$(date '+%Y-%m-%d %H:%M:%S')

check_api() {
    local name=$1 url=$2
    local http_code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 10 "$url" 2>/dev/null)
    if [ "$http_code" = "000" ]; then
        echo "[$timestamp] API: $name | Status: FAIL | HTTP 000 | Connection timeout/refused" >> "$LOG_FILE"
        return 1
    elif [ "$http_code" -ge 200 ] && [ "$http_code" -lt 500 ]; then
        echo "[$timestamp] API: $name | Status: OK | HTTP $http_code" >> "$LOG_FILE"
        return 0
    else
        echo "[$timestamp] API: $name | Status: FAIL | HTTP $http_code" >> "$LOG_FILE"
        return 1
    fi
}

check_api "MiMo" "https://token-plan-sgp.xiaomimimo.com/v1/models"
check_api "Zhipu" "https://open.bigmodel.cn/api/paas/v4/models"
check_api "OpenCode-Go" "https://opencode.ai/zen/go/v1/models"

# Check for 3 consecutive failures of any API
for api in MiMo Zhipu OpenCode-Go; do
    fails=$(grep "API: $api" "$LOG_FILE" | tail -3 | grep -c "FAIL")
    if [ "$fails" -ge 3 ]; then
        echo "[$timestamp] 🔴 CRITICAL: $api failed 3 consecutive checks" >> "$LOG_FILE"
    fi
done
