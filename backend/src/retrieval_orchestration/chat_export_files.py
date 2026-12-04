"""Render the public chat export data as a PDF document or an Excel workbook."""
import os
import re
from functools import cache
from io import BytesIO
from itertools import zip_longest
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

from .chat_export import _source_lines


_INVALID_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
_EXCEL_CELL_LENGTH = 32_767
_PDF_LOCK = Lock()


def _text(value):
    return _INVALID_XML.sub('\ufffd', value or '').replace('\r\n', '\n').replace('\r', '\n')


@cache
def _register_pdf_fonts():
    candidates = (
        (Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts', 'arial.ttf', 'arialbd.ttf'),
        (Path('/usr/share/fonts/truetype/dejavu'), 'DejaVuSans.ttf', 'DejaVuSans-Bold.ttf'),
        (Path('/System/Library/Fonts/Supplemental'), 'Arial.ttf', 'Arial Bold.ttf'),
    )
    for directory, regular, bold in candidates:
        if (directory / regular).is_file() and (directory / bold).is_file():
            pdfmetrics.registerFont(TTFont('FinMindChat', str(directory / regular)))
            pdfmetrics.registerFont(TTFont('FinMindChat-Bold', str(directory / bold)))
            return
    raise FileNotFoundError('Vietnamese PDF fonts are not installed')


def render_pdf(data):
    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=A4, title=data['title'], author='FinMind',
                                 leftMargin=48, rightMargin=48, topMargin=42, bottomMargin=42)
    body = ParagraphStyle('Body', fontName='FinMindChat', fontSize=10.5, leading=15, spaceAfter=7)
    heading = ParagraphStyle('Heading', parent=body, fontName='FinMindChat-Bold', fontSize=13,
                             leading=17, spaceBefore=10, keepWithNext=True, textColor=colors.HexColor('#16365A'))
    title = ParagraphStyle('Title', parent=heading, fontSize=21, leading=26, spaceBefore=0)
    note = ParagraphStyle('Note', parent=body, fontSize=9, leading=13, textColor=colors.HexColor('#475569'))
    story = []

    def add(value, style=body):
        text = _text(value)
        if text:
            story.append(Paragraph(escape(text).replace('\n', '<br/>'), style))

    def footer(canvas, document):
        canvas.setFont('FinMindChat', 9)
        canvas.setFillColor(colors.HexColor('#475569'))
        canvas.drawRightString(A4[0] - document.rightMargin, 22, f'Trang {document.page}')

    # TrueType subset registration and document builds share ReportLab's font registry.
    with _PDF_LOCK:
        _register_pdf_fonts()
        add(data['title'], title)
        add(f'Xuất lúc {data["exported_at"]} (GMT+7) · {data["turn_count"]} lượt hỏi đáp', note)
        if data['companies']:
            add('Doanh nghiệp · ' + ', '.join(data['companies']), note)
        if data.get('periods'):
            add('Kỳ báo cáo · ' + ', '.join(data['periods']), note)
        if data.get('units'):
            add('Đơn vị · ' + ', '.join(data['units']), note)
        add('Tóm tắt', heading)
        add(data['summary']['text'])
        if data.get('missing_data_notices'):
            for notice in data['missing_data_notices']:
                add('Lưu ý thiếu dữ liệu · ' + notice, note)
        for source in _source_lines(data['summary']['sources']):
            add(source, note)
        add('Chi tiết hỏi đáp', heading)
        for number, turn in enumerate(data['turns'], 1):
            timestamp = f' · {turn["asked_at"]}' if turn['asked_at'] else ''
            add(f'Lượt {number}{timestamp}', heading)
            meta_parts = []
            if turn.get('period'):
                meta_parts.append(f'Kỳ: {turn["period"]}')
            if turn.get('unit'):
                meta_parts.append(f'Đơn vị: {turn["unit"]}')
            if meta_parts:
                add(' · '.join(meta_parts), note)
            add('Hỏi · ' + turn['question'])
            add(f'Trả lời · {turn["answer"] or ""}')
            if turn.get('missing_data_notice'):
                add('Lưu ý thiếu dữ liệu · ' + turn['missing_data_notice'], note)
            for source in _source_lines(turn['sources']):
                add(source, note)
        add(data['disclaimer'], note)
        document.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()


def _cell_parts(value):
    text = _text(value)
    return [text[start:start + _EXCEL_CELL_LENGTH] for start in range(0, len(text), _EXCEL_CELL_LENGTH)] or ['']


def _append(sheet, values):
    cells = []
    alignment = Alignment(vertical='top', wrap_text=True)
    for value in values:
        cell = WriteOnlyCell(sheet, value=value)
        if isinstance(value, str):
            cell.data_type = 's'  # User text can start with '=' and must remain a literal.
        cell.alignment = alignment
        cells.append(cell)
    sheet.append(cells)


def render_xlsx(data):
    workbook = Workbook()
    workbook.properties.title = data['title']
    workbook.properties.creator = 'FinMind'
    summary = workbook.active
    summary.title = 'Tóm tắt'
    turns = workbook.create_sheet('Hỏi đáp')
    sources = workbook.create_sheet('Nguồn')

    _append(summary, ['Thông tin', 'Nội dung'])
    summary_rows = [
        ('Tiêu đề', data['title']), ('Xuất lúc (GMT+7)', data['exported_at']),
        ('Số lượt hỏi đáp', data['turn_count']), ('Doanh nghiệp', ', '.join(data['companies'])),
        ('Tóm tắt', data['summary']['text']), ('Lưu ý', data['disclaimer']),
    ]
    if data.get('periods'):
        summary_rows.append(('Kỳ báo cáo', ', '.join(data['periods'])))
    if data.get('units'):
        summary_rows.append(('Đơn vị', ', '.join(data['units'])))
    if data.get('missing_data_notices'):
        summary_rows.append(('Lưu ý thiếu dữ liệu', '\n'.join(data['missing_data_notices'])))
    for label, value in summary_rows:
        if isinstance(value, int):
            _append(summary, [label, value])
        else:
            for part in _cell_parts(value):
                _append(summary, [label, part])

    all_sources = list(data['summary']['sources']) + [
        s for t in data['turns'] for s in (t.get('sources') or [])
    ]
    has_source_meta = any(s.get('period') or s.get('unit') or s.get('locator') for s in all_sources)

    _append(turns, ['Lượt', 'Thời gian (GMT+7)', 'Câu hỏi', 'Trả lời', 'Kỳ báo cáo', 'Đơn vị', 'Lưu ý thiếu dữ liệu'])
    source_headers = ['Phần', 'Lượt', 'Số trích dẫn', 'Tên nguồn', 'URL']
    if has_source_meta:
        source_headers += ['Kỳ báo cáo', 'Đơn vị', 'Vị trí trích dẫn']
    _append(sources, source_headers)

    def append_sources(section, turn_number, rows):
        for source in rows:
            for idx, (title_part, url_part) in enumerate(zip_longest(_cell_parts(source['title']), _cell_parts(source['url']))):
                row = [section, turn_number, source['number'], title_part, url_part]
                if has_source_meta:
                    row += [
                        source.get('period') if idx == 0 else None,
                        source.get('unit') if idx == 0 else None,
                        source.get('locator') if idx == 0 else None,
                    ]
                _append(sources, row)

    append_sources('Tóm tắt', None, data['summary']['sources'])
    for number, turn in enumerate(data['turns'], 1):
        for idx, (question, answer) in enumerate(zip_longest(_cell_parts(turn['question']), _cell_parts(turn['answer']))):
            _append(turns, [
                number,
                turn['asked_at'],
                question,
                answer,
                turn.get('period') if idx == 0 else None,
                turn.get('unit') if idx == 0 else None,
                turn.get('missing_data_notice') if idx == 0 else None,
            ])
        append_sources('Hỏi đáp', number, turn['sources'])

    source_widths = [16, 9, 16, 48, 72] + ([18, 16, 40] if has_source_meta else [])
    for sheet, widths in ((summary, [24, 100]), (turns, [9, 23, 48, 80, 18, 16, 44]), (sources, source_widths)):
        for cell, width in zip(sheet[1], widths):
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='16365A')
            sheet.column_dimensions[cell.column_letter].width = width
        sheet.freeze_panes = 'A2'
        if sheet is not summary:
            sheet.auto_filter.ref = sheet.dimensions

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
