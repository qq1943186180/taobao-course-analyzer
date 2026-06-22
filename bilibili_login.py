#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
B站登录工具 - 打开浏览器让用户登录B站，然后导出cookie给yt-dlp使用。

用法: python bilibili_login.py
"""

import json
import os
import sys
import time
from http.cookiejar import MozillaCookieJar
from pathlib import Path

COOKIES_PATH = Path(__file__).parent / "cookies.txt"
CONFIG_PATH = Path(__file__).parent / "config.json"


def login_with_browser():
    """打开浏览器让用户登录B站，然后保存cookie。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("需要安装playwright: pip install playwright && playwright install chromium")
        print("或者手动导出cookie（见下方说明）")
        return False

    print("🌐 正在打开B站登录页面...")
    print("   请在弹出的浏览器中登录你的B站账号")
    print("   登录成功后会自动保存cookie\n")

    with sync_playwright() as p:
        # 用持久化上下文（保存登录状态）
        user_data = str(Path(__file__).parent / ".browser_data")
        context = p.chromium.launch_persistent_context(
            user_data,
            headless=False,
            viewport={"width": 1280, "height": 800},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            locale="zh-CN",
        )

        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://www.bilibili.com", wait_until="domcontentloaded")

        # 等待用户登录
        print("⏳ 等待登录... (检测到登录状态后自动继续)")
        max_wait = 300  # 最多等5分钟
        start = time.time()
        logged_in = False

        while time.time() - start < max_wait:
            try:
                # 检查是否已登录（页面上有用户头像或用户名）
                cookies = context.cookies("https://www.bilibili.com")
                sessdata = [c for c in cookies if c["name"] == "SESSDATA"]
                if sessdata and sessdata[0]["value"]:
                    logged_in = True
                    print("✅ 检测到登录状态！")
                    break
            except Exception:
                pass
            time.sleep(2)

        if not logged_in:
            print("❌ 登录超时，请重试")
            context.close()
            return False

        # 导出cookie
        cookies = context.cookies("https://www.bilibili.com")
        context.close()

        # 转为Netscape cookies.txt格式
        lines = ["# Netscape HTTP Cookie File"]
        for c in cookies:
            domain = c.get("domain", "")
            http_flag = "TRUE" if domain.startswith(".") else "FALSE"
            path = c.get("path", "/")
            secure = "TRUE" if c.get("secure", False) else "FALSE"
            expires = int(c.get("expires", 0))
            name = c.get("name", "")
            value = c.get("value", "")
            lines.append(f"{domain}\t{http_flag}\t{path}\t{secure}\t{expires}\t{name}\t{value}")

        COOKIES_PATH.write_text("\n".join(lines), encoding="utf-8")
        print(f"✅ Cookie已保存到: {COOKIES_PATH}")
        print(f"   共 {len(cookies)} 条cookie")

        # 验证关键cookie
        key_names = ["SESSDATA", "bili_jct", "DedeUserID"]
        for c in cookies:
            if c["name"] in key_names:
                print(f"   ✅ {c['name']}: {c['value'][:20]}...")

        return True


def manual_cookies_info():
    """打印手动导出cookie的说明。"""
    print("""
📋 手动导出B站Cookie的方法：

方法1：使用浏览器扩展
  1. 安装 "Get cookies.txt LOCALLY" 扩展（Chrome/Edge商店搜索）
  2. 登录B站 https://www.bilibili.com
  3. 点击扩展图标 → 导出当前网站cookie
  4. 将导出的 cookies.txt 放到本目录

方法2：使用F12开发者工具
  1. 登录B站 https://www.bilibili.com
  2. 按F12打开开发者工具
  3. 切到 Application → Cookies → bilibili.com
  4. 找到 SESSDATA、bili_jct、DedeUserID 三个值
  5. 创建 cookies.txt 文件，格式如下：
     .bilibili.com\tTRUE\t/\tFALSE\t0\tSESSDATA\t你的值
     .bilibili.com\tTRUE\t/\tFALSE\t0\tbili_jct\t你的值
     .bilibili.com\tTRUE\t/\tFALSE\t0\tDedeUserID\t你的值

方法3：直接在config.json里配置cookie（最简单）
  在 config.json 的 asr 部分加：
    "cookies_file": "cookies.txt"
""")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--manual":
        manual_cookies_info()
    else:
        success = login_with_browser()
        if not success:
            print("\n💡 也可以手动导出cookie，运行: python bilibili_login.py --manual")
