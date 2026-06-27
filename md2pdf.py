#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""将 Markdown 文件转换为支持中文的 PDF"""

import re
import sys
from pathlib import Path
from fpdf import FPDF

FONT_PATH = "C:/Windows/Fonts/msyh.ttc"
FONT_BOLD = "C:/Windows/Fonts/msyhbd.ttc"

class ChinesePDF(FPDF):
    def __init__(self):
        super().__init__(orientation='P', unit='mm', format='A4')
        self.add_font('zh', '', FONT_PATH, uni=True)
        self.add_font('zh', 'B', FONT_BOLD, uni=True)
        self.set_auto_page_break(True, 20)
        # 存储当前行内容用于处理 inline code
        self._current_font_size = 10
        self._current_font_style = ''

    def header(self):
        if self.page_no() > 1:
            self.set_font('zh', '', 8)
            self.set_text_color(150, 150, 150)
            self.cell(0, 8, '小红书运营·完整学习笔记', align='C')
            self.ln(5)

    def footer(self):
        self.set_y(-15)
        self.set_font('zh', '', 8)
        self.set_text_color(150, 150, 150)
        self.cell(0, 10, f'- {self.page_no()} -', align='C')


def render_markdown(pdf, md_path):
    with open(md_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    in_code_block = False
    in_table = False
    table_rows = []

    for line in lines:
        # 代码块
        if line.strip().startswith('```'):
            in_code_block = not in_code_block
            if not in_code_block:
                pdf.ln(2)
            continue

        if in_code_block:
            pdf.set_font('zh', '', 8)
            pdf.set_fill_color(245, 245, 245)
            pdf.set_text_color(80, 80, 80)
            pdf.set_x(15)
            pdf.cell(180, 4.5, line.rstrip()[:100], fill=True)
            pdf.ln()
            continue

        # 表格行
        if line.strip().startswith('|') and line.strip().endswith('|'):
            if '---' in line:
                continue
            cells = [c.strip() for c in line.strip().split('|')[1:-1]]
            if not in_table:
                in_table = True
                table_rows = []
                # 表头
                pdf.set_font('zh', 'B', 8)
                pdf.set_fill_color(230, 240, 250)
                col_w = 180 / len(cells)
                for c in cells:
                    pdf.cell(col_w, 6, c[:25], border=1, fill=True)
                pdf.ln()
                pdf.set_font('zh', '', 8)
            else:
                table_rows.append(cells)
            continue
        else:
            # 表格结束，输出
            if in_table and table_rows:
                col_w = 180 / len(table_rows[0]) if table_rows else 45
                pdf.set_fill_color(255, 255, 255)
                for row in table_rows:
                    max_h = 6
                    for c in row:
                        lines_needed = max(1, len(c) // 8 + 1)
                        max_h = max(max_h, lines_needed * 5)
                    for c in row:
                        pdf.cell(col_w, max_h, c[:30], border=1)
                    pdf.ln()
                table_rows = []
                in_table = False
                pdf.ln(2)

        # 标题
        m = re.match(r'^(#{1,6})\s+(.+)$', line)
        if m:
            level = len(m.group(1))
            title = m.group(2).strip()
            sizes = {1: 20, 2: 16, 3: 13, 4: 11, 5: 10, 6: 10}
            pdf.ln(4 if level <= 2 else 2)
            pdf.set_font('zh', 'B', sizes.get(level, 10))
            pdf.set_text_color(30, 30, 30)
            if level == 1:
                pdf.cell(0, 12, title, align='C')
                pdf.ln(14)
                # 分隔线
                pdf.set_draw_color(200, 200, 200)
                pdf.line(15, pdf.get_y(), 195, pdf.get_y())
                pdf.ln(4)
            elif level == 2:
                pdf.set_fill_color(40, 40, 40)
                pdf.set_text_color(255, 255, 255)
                pdf.cell(0, 8, '  ' + title, fill=True)
                pdf.ln(10)
            else:
                pdf.set_text_color(50, 50, 50)
                pdf.cell(0, 7, title)
                pdf.ln(8)
            continue

        # 列表
        m = re.match(r'^(\s*)[-*]\s+(.+)$', line)
        if m:
            text = m.group(2)
            pdf.set_x(20)
            pdf.set_font('zh', '', 9)
            pdf.set_text_color(60, 60, 60)
            pdf.cell(4, 5, '•')
            pdf.multi_cell(170, 5, process_inline(text, pdf))
            pdf.ln(1)
            continue

        # 编号列表
        m = re.match(r'^\s*(\d+)[\.)]\s+(.+)$', line)
        if m:
            num, text = m.group(1), m.group(2)
            pdf.set_x(20)
            pdf.set_font('zh', '', 9)
            pdf.set_text_color(60, 60, 60)
            pdf.cell(7, 5, f'{num}.')
            pdf.multi_cell(167, 5, process_inline(text, pdf))
            pdf.ln(1)
            continue

        # 引用
        if line.strip().startswith('>'):
            text = line.strip()[1:].strip()
            pdf.set_fill_color(240, 245, 250)
            pdf.set_left_margin(20)
            pdf.set_font('zh', '', 9)
            pdf.set_text_color(100, 100, 100)
            pdf.set_x(20)
            pdf.multi_cell(170, 5, text, fill=True)
            pdf.set_left_margin(15)
            pdf.ln(1)
            continue

        # 水平线
        if line.strip() in ('---', '***', '___'):
            pdf.set_draw_color(220, 220, 220)
            pdf.line(15, pdf.get_y(), 195, pdf.get_y())
            pdf.ln(4)
            continue

        # 空行
        if not line.strip():
            pdf.ln(1)
            continue

        # 普通段落
        pdf.set_font('zh', '', 9)
        pdf.set_text_color(50, 50, 50)
        pdf.multi_cell(0, 5, process_inline(line.rstrip(), pdf))
        pdf.ln(1)


def process_inline(text, pdf):
    """处理行内格式：粗体、代码等"""
    # 粗体 **text**
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
    # 行内代码
    text = re.sub(r'`([^`]+)`', r'<code>\1</code>', text)
    # Emoji 直接保留
    return text


def main():
    md_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('output/小红书运营·完整学习笔记.md')
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else md_path.with_suffix('.pdf')

    pdf = ChinesePDF()
    pdf.set_title('小红书运营·完整学习笔记')
    pdf.set_author('WorkBuddy')

    # 封面
    pdf.add_page()
    pdf.ln(60)
    pdf.set_font('zh', 'B', 28)
    pdf.set_text_color(40, 40, 40)
    pdf.cell(0, 15, '小红书运营', align='C')
    pdf.ln(18)
    pdf.set_font('zh', 'B', 20)
    pdf.cell(0, 12, '从0到月入3万实战手册', align='C')
    pdf.ln(20)
    pdf.set_draw_color(40, 40, 40)
    pdf.set_line_width(0.3)
    pdf.line(60, pdf.get_y(), 150, pdf.get_y())
    pdf.ln(15)
    pdf.set_font('zh', '', 11)
    pdf.set_text_color(100, 100, 100)
    pdf.cell(0, 8, '基于两套B站热门课程（86集）精华提炼', align='C')
    pdf.ln(8)
    pdf.cell(0, 8, 'WorkBuddy 独立分析与补充', align='C')
    pdf.ln(8)
    pdf.cell(0, 8, '2026年6月', align='C')
    pdf.ln(8)
    pdf.cell(0, 8, '适用：0基础 · 0粉丝 · 启动资金3000-5000元', align='C')

    # 正文
    pdf.add_page()
    render_markdown(pdf, md_path)

    pdf.output(str(out_path))
    print(f'✅ PDF已生成: {out_path} ({out_path.stat().st_size // 1024}KB)')


if __name__ == '__main__':
    main()
