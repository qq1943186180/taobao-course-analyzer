#!/usr/bin/env python3
"""
将所有课程 MD 合并成一个完整 HTML 文件
用户在浏览器打开后 Ctrl+P → 另存为 PDF 即可
支持中文、目录导航、打印样式优化
"""

import sqlite3
from pathlib import Path
from datetime import datetime
import re, html

BASE_DIR = Path("C:/Users/Admin/taobao-course-analyzer")
DB_PATH  = BASE_DIR / "tasks.db"
OUTPUT   = BASE_DIR / "courses_complete.html"

# ── 获取已完成课程的 MD 文件（按数据库顺序）───────────
def get_md_files():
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

# ── 极简 MD -> HTML（不依赖外部库）────────────────────
def md_to_html_fragment(md_text: str) -> str:
    lines = md_text.splitlines()
    out        = []
    in_code    = False
    code_buf   = []
    in_ul      = False
    in_ol      = False

    def _close_list():
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    def _inline(s: str) -> str:
        s = html.escape(s)
        s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
        s = re.sub(r'\*(.+?)\*',     r'<em>\1</em>',       s)
        s = re.sub(r'`(.+?)`',       r'<code>\1</code>',    s)
        s = re.sub(r'\[(.+?)\]\((.+?)\)', r'<a href="\2">\1</a>', s)
        return s

    for raw in lines:
        stripped = raw.strip()

        # 代码块
        if stripped.startswith("```"):
            if in_code:
                escaped = "\n".join(code_buf).replace("&", "&amp;") \
                                              .replace("<",  "&lt;")  \
                                              .replace(">",  "&gt;")
                out.append(f"<pre><code>{escaped}</code></pre>")
                code_buf = []
                in_code = False
            else:
                _close_list()
                in_code = True
            continue
        if in_code:
            code_buf.append(raw)
            continue

        # 空行
        if not stripped:
            _close_list()
            out.append("<br>")
            continue

        # 标题
        m = re.match(r'^(#{1,4})\s+(.+)$', raw)
        if m:
            _close_list()
            level = len(m.group(1))
            out.append(f"<h{level}>{html.escape(m.group(2).strip())}</h{level}>")
            continue

        # 无序列表
        m = re.match(r'^\s*[-*+]\s+(.+)$', raw)
        if m:
            if not in_ul:
                _close_list()
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue

        # 有序列表
        m = re.match(r'^\s*\d+\.\s+(.+)$', raw)
        if m:
            if not in_ol:
                _close_list()
                out.append("<ol>")
                in_ol = True
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue

        _close_list()
        out.append(f"<p>{_inline(raw)}</p>")

    _close_list()
    if in_code and code_buf:
        escaped = "\n".join(code_buf).replace("&", "&amp;") \
                                          .replace("<",  "&lt;")  \
                                          .replace(">",  "&gt;")
        out.append(f"<pre><code>{escaped}</code></pre>")

    return "\n".join(out)


# ── 构建完整 HTML ────────────────────────────────────────
def build_html(files):
    now   = datetime.now().strftime("%Y-%m-%d %H:%M")
    total = len(files)

    # ── 目录 ──
    toc = ['<nav class="toc"><h2>📚 课程目录</h2><ol class="toc-list">']
    for i, (title, _, _, _) in enumerate(files, 1):
        toc.append(f'<li><a href="#c{i}">{i}. {html.escape(title)}</a></li>')
    toc.append('</ol></nav><hr class="page-break">')

    # ── 正文 ──
    body = []
    for i, (title, md_path, duration, completed_at) in enumerate(files, 1):
        md_text = md_path.read_text(encoding="utf-8", errors="replace")
        content  = md_to_html_fragment(md_text)

        meta_parts = []
        if completed_at:
            meta_parts.append(f'<span class="meta">✅ {html.escape(completed_at[:10])}</span>')
        if duration:
            mins = int(duration) // 60
            meta_parts.append(f'<span class="meta">⏱️ 约{mins}分钟</span>')
        meta_html = f'<div class="meta-bar">{" ".join(meta_parts)}</div>' if meta_parts else ""

        body.append(f"""
<section class="course" id="c{i}">
  <h1 class="course-title">{i}. {html.escape(title)}</h1>
  {meta_html}
  <div class="course-body">{content}</div>
</section>
<hr class="page-break">
""".strip())

    # ── CSS ──
    css = """
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: "Microsoft YaHei", "PingFang SC", "Hiragino Sans GB",
               "Noto Sans CJK SC", sans-serif;
  font-size: 11pt; line-height: 1.8;
  color: #1a1a1a; background: #fff;
}
a { color: #5b4fcf; text-decoration: none; }
a:hover { text-decoration: underline; }

/* ── 目录 ── */
.toc {
  page-break-after: always;
  padding: 24px 32px;
  background: #f8f7ff;
  border-radius: 8px;
  border: 1px solid #e0dcf8;
}
.toc h2 { font-size: 18pt; margin-bottom: 12px; color: #5b4fcf; }
.toc-list { padding-left: 20px; list-style: none; }
.toc-list li { margin: 5px 0; font-size: 10.5pt; }
.toc-list a:hover { color: #7c6cf0; }

/* ── 课程卡片 ── */
.course { padding: 0 0 12px 0; }
.course-title {
  font-size: 14pt;
  color: #fff;
  background: linear-gradient(135deg, #7c6cf0 0%, #5b4fcf 100%);
  padding: 10px 16px;
  border-radius: 6px;
  margin-bottom: 10px;
  page-break-before: always;
}
.course:first-child .course-title { page-break-before: avoid; }
.meta-bar { font-size: 9pt; color: #888; margin-bottom: 8px; }
.meta-bar .meta { margin-right: 16px; }
.course-body p { margin: 5px 0; text-align: justify; }
.course-body h2 {
  font-size: 13pt; color: #333;
  margin: 12px 0 6px 0;
  border-left: 3px solid #7c6cf0;
  padding-left: 8px;
}
.course-body h3 { font-size: 12pt; color: #555; margin: 8px 0 4px 0; }
.course-body ul, .course-body ol { padding-left: 22px; margin: 4px 0; }
.course-body li { margin: 3px 0; }
.course-body pre {
  background: #f5f4ff; border: 1px solid #e8e6f8;
  border-radius: 5px; padding: 10px 14px;
  font-size: 9.5pt; line-height: 1.6;
  font-family: "Consolas", "Courier New", monospace;
  white-space: pre-wrap; word-break: break-all;
  margin: 8px 0; overflow-x: auto;
}
.course-body code {
  background: #f0eeff; color: #5b4fcf;
  padding: 1px 5px; border-radius: 3px;
  font-size: 9.5pt; font-family: "Consolas", monospace;
}
.course-body strong { color: #5b4fcf; font-weight: 600; }
.course-body hr { border: none; border-top: 1px dashed #ccc; margin: 14px 0; }
.page-break { border: none; page-break-after: always; margin: 0; }

/* ── 打印优化 ── */
@page { size: A4; margin: 16mm 14mm 16mm 14mm; }
@media print {
  .page-break { page-break-after: always; }
  .course-title {
    background: #7c6cf0 !important; color: #fff !important;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
}
"""

    full = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>课程学习笔记（共 {total} 集）</title>
<style>{css}</style>
</head>
<body>
<header style="text-align:center;padding:28px 0 18px 0;
               background:linear-gradient(135deg,#7c6cf0,#5b4fcf);
               color:#fff;border-radius:0 0 8px 8px;margin-bottom:18px">
  <h1 style="font-size:22pt;margin-bottom:6px">📚 课程学习笔记</h1>
  <p style="font-size:11pt;opacity:.85">共 {total} 集 · 生成于 {now}</p>
</header>
{''.join(toc)}
{''.join(body)}
<footer style="text-align:center;padding:18px;color:#aaa;font-size:9pt;
               border-top:1px solid #eee;margin-top:24px">
  由 taobao-course-analyzer 自动生成 · {now}
</footer>
</body>
</html>"""
    return full


# ── 主流程 ────────────────────────────────────────────────
def main():
    print(f"[{datetime.now():%H:%M:%S}] 开始生成完整 HTML...")
    files = get_md_files()
    print(f"  找到 {len(files)} 个课程文件")

    html_content = build_html(files)
    OUTPUT.write_text(html_content, encoding="utf-8")

    size_kb = OUTPUT.stat().st_size // 1024
    print(f"  ✅ HTML 已生成: {OUTPUT.name}")
    print(f"  📊 文件大小: {size_kb:,} KB")
    print(f"  📁 路径: {OUTPUT}")
    print()
    print("  👉 用浏览器打开后，按 Ctrl+P → 另存为 PDF 即可")

if __name__ == "__main__":
    main()
