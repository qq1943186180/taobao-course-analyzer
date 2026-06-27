#!/usr/bin/env python3
"""
逐个将 MD 转 PDF，再合并成一个完整 PDF
避免一次性加载全部内容导致内存溢出
"""

import os
from pathlib import Path
import sqlite3
import tempfile, subprocess, json

BASE_DIR   = Path("C:/Users/Admin/taobao-course-analyzer")
OUTPUT_DIR = BASE_DIR / "output"
FINAL_PDF  = BASE_DIR / "courses_complete.pdf"
DB_PATH    = BASE_DIR / "tasks.db"
TEMP_DIR   = BASE_DIR / "_pdf_temp"
TEMP_DIR.mkdir(exist_ok=True)

# ── 获取已完成课程的 MD 文件（按数据库顺序）────
def get_md_files():
    conn = sqlite3.connect(str(DB_PATH))
    rows = conn.execute(
        "SELECT title, md_path FROM tasks "
        "WHERE stage='completed' AND md_path IS NOT NULL AND md_path != '' "
        "ORDER BY rowid"
    ).fetchall()
    conn.close()
    files = []
    for title, md_path in rows:
        full = BASE_DIR / md_path
        if full.exists():
            files.append((title or full.stem, full))
    return files

# ── 单个 MD 转 PDF（用 Chromium 单页打印）───────
def md_to_single_pdf(md_path: Path, pdf_path: Path):
    """用 playwright + chromium 将单个 MD 渲染为 PDF"""
    from playwright.sync_api import sync_playwright
    from markdown import markdown

    md_text = md_path.read_text(encoding="utf-8", errors="replace")
    html_body = markdown(md_text, extensions=["extra", "nl2br"])

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<style>
  @page {{ size: A4; margin: 18mm 16mm; }}
  body {{ font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
         font-size: 11pt; line-height: 1.7; color: #222; margin: 0; }}
  h1 {{ font-size: 15pt; border-bottom: 2px solid #7c6cf0;
        padding-bottom: 6px; margin-top: 0; }}
  h2 {{ font-size: 13pt; color: #444; }}
  h3 {{ font-size: 12pt; color: #666; }}
  p  {{ margin: 5px 0; text-align: justify; }}
  pre {{ background: #f5f5f5; padding: 8px 12px; border-radius: 4px;
         font-size: 9pt; white-space: pre-wrap; word-break: break-all; }}
  code {{ background: #f0f0f0; padding: 1px 4px; border-radius: 3px;
         font-size: 9pt; }}
  ul, ol {{ padding-left: 20px; }}
  li {{ margin: 3px 0; }}
  hr {{ border: none; border-top: 1px dashed #ccc; margin: 16px 0; }}
</style>
</head>
<body>
{html_body}
</body>
</html>"""

    tmp = TEMP_DIR / f"_{pdf_path.stem}.html"
    tmp.write_text(html, encoding="utf-8")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(f"file:///{str(tmp).replace(chr(92), '/')}")
        page.pdf(
            path=str(pdf_path),
            format="A4",
            print_background=True,
            margin={"top": "18mm", "bottom": "16mm",
                    "left": "16mm", "right": "16mm"}
        )
        browser.close()
    tmp.unlink(missing_ok=True)

# ── 合并所有 PDF ──────────────────────────────────
def merge_pdfs(pdf_paths, output_path):
    try:
        from pypdf import PdfMerger
    except ImportError:
        from PyPDF2 import PdfMerger
    merger = PdfMerger()
    for p in pdf_paths:
        merger.append(str(p))
    merger.write(str(output_path))
    merger.close()

# ── 主流程 ─────────────────────────────────────────
def main():
    from datetime import datetime
    print(f"[{datetime.now():%H:%M:%S}] 开始生成完整 PDF...")

    files = get_md_files()
    print(f"  找到 {len(files)} 个课程文件，开始逐个转换...")

    # 清理旧临时文件
    for f in TEMP_DIR.glob("*.pdf"):
        f.unlink(missing_ok=True)

    pdf_paths = []
    for i, (title, md_path) in enumerate(files, 1):
        out = TEMP_DIR / f"{i:04d}_{md_path.stem[:60]}.pdf"
        print(f"  [{i}/{len(files)}] {title[:30]} ...", end=" ")
        try:
            md_to_single_pdf(md_path, out)
            pdf_paths.append(out)
            print("✅")
        except Exception as e:
            print(f"❌ {e}")

    print(f"\n  共生成 {len(pdf_paths)} 个 PDF，开始合并...")
    merge_pdfs(pdf_paths, FINAL_PDF)
    size_mb = FINAL_PDF.stat().st_size / 1024 / 1024
    print(f"  ✅ 合并完成: {FINAL_PDF.name}")
    print(f"  📊 文件大小: {size_mb:.1f} MB")
    print(f"  📁 路径: {FINAL_PDF}")

if __name__ == "__main__":
    main()
