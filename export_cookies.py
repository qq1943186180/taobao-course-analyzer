#!/usr/bin/env python
"""从BiliSum的Electron应用中提取B站cookie，导出为yt-dlp可用的cookies.txt格式。"""

import sqlite3
import shutil
import os

SRC = os.path.join(os.environ.get("APPDATA", ""), "bilisum-desktop", "Network", "Cookies")
DST = "cookies_tmp.db"
OUTPUT = "cookies.txt"

# 复制cookie数据库（避免锁定）
shutil.copy2(SRC, DST)

conn = sqlite3.connect(DST)
cursor = conn.cursor()

# 查询bilibili相关cookie
cursor.execute("""
    SELECT host_key, name, path, expires_utc, is_secure, is_httponly, value
    FROM cookies
    WHERE host_key LIKE '%bilibili%' OR host_key LIKE '%bili%'
""")
rows = cursor.fetchall()
print(f"找到 {len(rows)} 条B站相关cookie")

# 导出为Netscape cookies.txt格式
# Chromium的expires_utc是微秒级的WebKit时间戳
# WebKit epoch -> Unix epoch: 减去 11644473600秒
output_lines = ["# Netscape HTTP Cookie File"]
for host, name, path, expires, secure, httponly, value in rows:
    if expires > 0:
        unix_expires = int((expires / 1000000) - 11644473600)
    else:
        unix_expires = 0
    secure_flag = "TRUE" if secure else "FALSE"
    http_flag = "TRUE" if host.startswith(".") else "FALSE"
    output_lines.append(f"{host}\t{http_flag}\t{path}\t{secure_flag}\t{unix_expires}\t{name}\t{value}")

conn.close()

with open(OUTPUT, "w", encoding="utf-8") as f:
    f.write("\n".join(output_lines))

os.unlink(DST)

print(f"已导出到: {OUTPUT}")
print(f"共 {len(rows)} 条cookie")

# 检查关键cookie
key_names = ["SESSDATA", "bili_jct", "DedeUserID"]
for line in output_lines[1:]:
    parts = line.split("\t")
    if len(parts) >= 6 and parts[5] in key_names:
        print(f"  ✅ {parts[5]}: {parts[6][:20]}...")
