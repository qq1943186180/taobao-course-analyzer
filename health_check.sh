#!/bin/bash
# 检查 taobao-course-analyzer 健康状态
# 每 30 分钟执行一次

LOG="/C/Users/Admin/taobao-course-analyzer/health_check.log"
HEALTH_URL="http://127.0.0.1:5001/health"
SERVER_DIR="/C/Users/Admin/taobao-course-analyzer"

echo "=== $(date '+%Y-%m-%d %H:%M:%S') ===" >> "$LOG"

# 1. 检查服务是否在线
HEALTH=$(curl -s --connect-timeout 5 "$HEALTH_URL" 2>/dev/null)
if [ $? -ne 0 ]; then
    echo "❌ 服务离线！尝试重启..." >> "$LOG"
    cd "$SERVER_DIR"
    taskkill //F //PID $(netstat -ano | grep :5001 | grep LISTENING | awk '{print $2}' | head -1) 2>/dev/null
    sleep 2
    python app.py > server.log 2>&1 &
    sleep 5
    HEALTH=$(curl -s --connect-timeout 5 "$HEALTH_URL" 2>/dev/null)
    if [ $? -eq 0 ]; then
        echo "✅ 服务重启成功" >> "$LOG"
    else
        echo "❌ 服务重启失败，请手动检查" >> "$LOG"
    fi
else
    echo "✅ 服务在线" >> "$LOG"
fi

# 2. 输出任务状态
echo "$HEALTH" | python -m json.tool >> "$LOG"

# 3. 检查是否有失败任务
FAILED=$(echo "$HEALTH" | python -c "import sys,json; d=json.load(sys.stdin); print(d.get('failed',0))" 2>/dev/null)
if [ "$FAILED" -gt 0 ]; then
    echo "⚠️  有 $FAILED 个任务失败，请检查" >> "$LOG"
fi

# 4. 检查是否全部完成
TOTAL=$(echo "$HEALTH" | python -c "import sys,json; d=json.load(sys.stdin); print(d.get('total',0))" 2>/dev/null)
COMPLETED=$(echo "$HEALTH" | python -c "import sys,json; d=json.load(sys.stdin); print(d.get('completed',0))" 2>/dev/null)
ACTIVE=$(echo "$HEALTH" | python -c "import sys,json; d=json.load(sys.stdin); print(d.get('active',0))" 2>/dev/null)
QUEUED=$(echo "$HEALTH" | python -c "import sys,json; d=json.load(sys.stdin); print(d.get('queued',0))" 2>/dev/null)

if [ "$ACTIVE" -eq 0 ] && [ "$QUEUED" -eq 0 ] && [ "$COMPLETED" -eq "$TOTAL" ]; then
    echo "🎉 所有任务已完成！" >> "$LOG"
fi

echo "" >> "$LOG"
