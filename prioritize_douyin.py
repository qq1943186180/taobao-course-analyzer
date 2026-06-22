import sqlite3, os, time

db = os.path.expanduser('~/workspace/taobao-course-analyzer/tasks.db')
conn = sqlite3.connect(db, timeout=10)
c = conn.cursor()

# 统计
c.execute("SELECT COUNT(*) FROM tasks WHERE stage='queued' AND (source LIKE '%douyin%' OR source LIKE '%抖音%')")
douyin_queued = c.fetchone()[0]

c.execute("SELECT COUNT(*) FROM tasks WHERE stage='queued'")
total_queued = c.fetchone()[0]

c.execute("SELECT COUNT(*) FROM tasks WHERE stage='downloading' OR stage='transcribing' OR stage='summarizing'")
in_progress = c.fetchone()[0]

print(f'抖音queued: {douyin_queued}')
print(f'总queued: {total_queued}')
print(f'进行中: {in_progress}')

# 把抖音任务updated_at设为最早(0)，worker按updated_at ASC取
earliest = time.time() - 86400 * 365  # 一年前
c.execute(
    "UPDATE tasks SET updated_at=? WHERE stage='queued' AND (source LIKE '%douyin%' OR source LIKE '%抖音%')",
    (earliest,)
)
conn.commit()
print(f'已将{douyin_queued}个抖音任务提到最前 ✓')

conn.close()
