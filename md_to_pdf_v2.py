#!/usr/bin/env python3
"""
方案：将课程按 chunk 拆分 → 每个 chunk 单独用 Playwright 转 PDF → 合并
避免一次性加载大文件导致内存溢出
"""

import sqlite3, re, html, tempfile
from pathlib import Path
from datetime import datetime

BASE_DIR  = Path("C:/Users/Admin/taobao-course-analyzer")
DB_PATH   = BASE_DIR / "tasks.db"
FINAL_PDF = BASE_DIR / "courses_complete.pdf"
CHUNK     = 15   # 每个分片包含的课程数（调小更安全）

# ── 1. 从数据库获取已完成课程列表 ─────────────────────
def get_files():
    conn = sqlite3.connect(str(DB_PATH))
    rows = conn.execute(
        "SELECT title, md_path, duration, completed_at FROM tasks "
        "WHERE stage='completed' AND md_path IS NOT NULL AND md_path != '' "
        "ORDER BY rowid"
    ).fetchall()
    conn.close()
    result = []
    for title, md_path, duration, completed_at in rows:
        full = BASE_DIR / md_path
        if full.exists():
            result.append((title or full.stem, full, duration, completed_at))
    return result

# ── 2. MD 转 HTML 片段（纯标准库，无外部依赖）─────────
def md_to_html(md_text: str) -> str:
    lines    = md_text.splitlines()
    out      = []
    in_code  = False
    buf      = []

    def _flush_code():
        nonlocal buf
        escaped = "\n".join(buf).replace("&", "&amp;") \
                                       .replace("<", "&lt;")  \
                                       .replace(">", "&gt;")
        out.append(f"<pre><code>{escaped}</code></pre>")
        buf = []

    def _inline(s: str) -> str:
        s = html.escape(s)
        s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
        s = re.sub(r'\*(.+?)\*',       r'<em>\1</em>',       s)
        s = re.sub(r'`(.+?)`',       r'<code>\1</code>',    s)
        s = re.sub(r'\[(.+?)\]\((.+?)\)', r'<a href="\2">\1</a>', s)
        return s

    for raw in lines:
        stripped = raw.strip()
        if stripped.startswith("```"):
            if in_code:
                _flush_code()
                in_code = False
            else:
                _flush_code()
                in_code = True
            continue
        if in_code:
            buf.append(raw)
            continue
        if not stripped:
            _flush_code()
            out.append("<br>")
            continue
        m = re.match(r'^(#{1,4})\s+(.+)$', raw)
        if m:
            _flush_code()
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{html.escape(m.group(2).strip())}</h{lvl}>")
            continue
        m = re.match(r'^\s*[-*+]\s+(.+)$', raw)
        if m:
            _flush_code()
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue
        m = re.match(r'^\s*\d+\.\s+(.+)$', raw)
        if m:
            _flush_code()
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue
        _flush_code()
        out.append(f"<p>{_inline(raw)}</p>")

    _flush_code()
    return "\n".join(out)

# ── 3. 将单个 chunk 转成 PDF ────────────────────────────
def chunk_to_pdf(chunk, idx, tmp_dir) -> Path:
    from playwright.sync_api import sync_playwright

    # 拼 HTML 正文
    parts = []
    for title, md_path, duration, completed_at in chunk:
        body = md_to_html(md_path.read_text(encoding="utf-8", errors="replace"))
        meta_parts = []
        if completed_at:
            meta_parts.append(f'<span style="color:#888;font-size:9pt">✅ {html.escape(completed_at[:10])}</span>')
        if duration:
            mins = int(duration) // 60
            meta_parts.append(f'<span style="color:#888;font-size:9pt">⏱️ 约{mins}分钟</span>')
        meta_html = f'<div style="margin:4px 0">{" ".join(meta_parts)}</div>' if meta_parts else ""
        parts.append(f"""
<section style="page-break-before:always">
  <h1 style="font-size:14pt;color:#fff;background:#7c6cf0;padding:8px 14px;border-radius:5px">{html.escape(title)}</h1>
  {meta_html}
  <div style="font-size:10.5pt;line-height:1.7">{body}</div>
</section>
""".strip())

    css = """
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;font-size:10.5pt;line-height:1.7;color:#222;padding:10px 16px}
code{background:#f0eeff;color:#5b4fcf;padding:1px 4px;border-radius:3px;font-size:9.5pt}
pre{background:#f5f4ff;border:1px solid #e8e6f8;padding:8px 12px;border-radius:4px;font-size:9pt;white-space:pre-wrap;word-break:break-all;margin:6px 0}
li{margin:2px 0}p{margin:4px 0}
h2{font-size:13pt;color:#333;margin:10px 0 4px 0;border-left:3px solid #7c6cf0;padding-left:8px}
h3{font-size:12pt;color:#555;margin:6px 0 3px 0}
""".strip()

    html_content = (
        "<!DOCTYPE html><html><head><meta charset='UTF-8'>"
        f"<style>{css}</style></head><body>"
        + "<hr style='border:none;page-break-after:always;margin:0'>".join(parts)
        + "</body></html>"
    )

    tmp_html = tmp_dir / f"chunk_{idx:03d}.html"
    tmp_pdf  = tmp_dir / f"chunk_{idx:03d}.pdf"
    tmp_html.write_text(html_content, encoding="utf-8")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(f"file:///{str(tmp_html).replace(chr(92),'/')}")
        page.pdf(
            path=str(tmp_pdf),
            format="A4",
            print_background=True,
            margin={"top": "14mm", "bottom": "12mm",
                    "left": "14mm", "right": "14mm"}
        )
        browser.close()

    tmp_html.unlink(missing_ok=True)
    return tmp_pdf

# ── 4. 用 pypdf.PdfWriter 合并 PDF ─────────────────────
def merge_pdfs(pdf_paths, output_path):
    from pypdf import PdfWriter, PdfReader
    writer = PdfWriter()
    for p in pdf_paths:
        reader = PdfReader(str(p))
        for page in reader.pages:
            writer.add_page(page)
    with open(str(output_path), "wb") as f:
        writer.write(f)

# ── 主流程 ────────────────────────────────────────────────
def main():
    print(f"[{datetime.now():%H:%M:%S}] 开始生成 PDF（每 {CHUNK} 课一个分片）...")
    files = get_files()
    total = len(files)
    n_chunks = (total + CHUNK - 1) // CHUNK
    print(f"  共 {total} 个课程，需要 {n_chunks} 个分片")

    tmp_dir = Path(tempfile.mkdtemp(prefix="course_pdf_"))
    print(f"  临时目录: {tmp_dir}")

    pdf_paths = []
    for i in range(0, total, CHUNK):
        chunk    = files[i : i + CHUNK]
        chunk_idx = i // CHUNK + 1
        print(f"  [{chunk_idx}/{n_chunks}] 第 {i+1}~{i+len(chunk)} 课...", end=" ", flush=True)
        try:
            pdf = chunk_to_pdf(chunk, chunk_idx, tmp_dir)
            pdf_paths.append(pdf)
            print("✅")
        except Exception as e:
            print(f"❌ {e}")

    print(f"\n  共生成 {len(pdf_paths)} 个分片 PDF，开始合并...")
    merge_pdfs(pdf_paths, FINAL_PDF)

    size_mb = FINAL_PDF.stat().st_size / 1024 / 1024
    print(f"  ✅ 合并完成: {FINAL_PDF.name}")
    print(f"  📊 文件大小: {size_mb:.1f} MB")
    print(f"  📁 路径: {FINAL_PDF}")

    # 清理临时文件
    for p in pdf_paths:
        p.unlink(missing_ok=True)
    tmp_dir.rmdir()
    print("\n  🎉 全部完成！")

if __name__ == "__main__":
    main()
