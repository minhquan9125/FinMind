import json
from io import BytesIO

from openpyxl import load_workbook
from pypdf import PdfReader
from src.retrieval_orchestration.chat_export import DISCLAIMER, build_export, render_txt
from src.retrieval_orchestration.chat_export_files import render_pdf, render_xlsx


def doc():
    cite = {'citation_number': 1, 'title': 'Tin FPT', 'locator': {'url': 'https://fireant.vn/bai-viet/x/1'},
            'evidence_id': '00000000-0000-0000-0000-000000000001', 'content_sha256': 'a' * 64}
    return {'session_id': 's1', 'messages': [
        {'role': 'user', 'content': 'phân tích fpt', 'timestamp': '2026-11-20T03:21:00+00:00'},
        {'role': 'assistant', 'content': 'Giá: 45.450 VND. [1]', 'timestamp': '2026-11-20T03:21:10+00:00',
         'result': {'scope': {'companies': ['FPT']}, 'evidence_pack': {'items': []},
                    'answering': {'status': 'DRAFT_READY', 'citations': [cite]}}},
        {'role': 'user', 'content': '/new', 'timestamp': '2026-11-20T03:22:00+00:00'},
        {'role': 'assistant', 'content': 'Đã bắt đầu phiên mới.', 'result': {'scope': {}}},
        {'role': 'user', 'content': 'Giá VCB?', 'timestamp': '2026-11-20T03:23:00+00:00'},
        {'role': 'assistant', 'content': 'VCB: 52,1 nghìn đồng.', 'result': {'scope': {'companies': ['VCB']}}},
    ]}


def test_export_lists_every_turn_with_its_sources_and_companies():
    data = build_export(doc())
    assert [t['question'] for t in data['turns']] == ['phân tích fpt', 'Giá VCB?']
    assert data['turns'][0]['sources'] == [{'number': 1, 'title': 'Tin FPT', 'url': 'https://fireant.vn/bai-viet/x/1'}]
    assert data['turns'][0]['asked_at'] == '20/11/2026 10:21'
    assert data['companies'] == ['FPT', 'VCB'] and data['turn_count'] == 2
    assert data['summary']['text'] and data['disclaimer'] == DISCLAIMER


def test_export_never_leaks_internal_ids_or_hashes():
    text = json.dumps(build_export(doc()), ensure_ascii=False)
    assert 'evidence_id' not in text and 'a' * 64 not in text and 'evidence_pack' not in text


def test_txt_has_summary_details_and_disclaimer_in_order():
    text = render_txt(build_export(doc()))
    assert text.index('I. TÓM TẮT') < text.index('II. CHI TIẾT HỎI ĐÁP') < text.index(DISCLAIMER)
    assert '1. [20/11/2026 10:21] Hỏi: phân tích fpt' in text
    assert '[1] Tin FPT — https://fireant.vn/bai-viet/x/1' in text


# ---- download endpoint ----
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import research_chat as api
from src.retrieval_orchestration.chat_types import ChatError


class Store:
    async def export_doc(self, owner, session_id):
        if owner != 'me':
            raise ChatError(404, 'Không tìm thấy phiên.')
        return doc()


def client(owner='me'):
    app = FastAPI(); app.include_router(api.router)
    app.dependency_overrides[api.get_owner] = lambda: owner
    app.dependency_overrides[api.get_store] = lambda: Store()
    return TestClient(app)


def test_download_txt_and_json():
    txt = client().get('/api/research/chat/sessions/s1/export')
    assert txt.status_code == 200 and txt.headers['content-type'].startswith('text/plain')
    assert 'attachment; filename="finmind-chat-' in txt.headers['content-disposition'] and '.txt"' in txt.headers['content-disposition']
    assert 'I. TÓM TẮT' in txt.content.decode('utf-8')
    js = client().get('/api/research/chat/sessions/s1/export?format=json')
    assert js.status_code == 200 and js.json()['turn_count'] == 2


def test_download_pdf_and_xlsx():
    http = client()
    pdf = http.get('/api/research/chat/sessions/s1/export?format=pdf')
    assert pdf.status_code == 200
    assert pdf.headers['content-type'] == 'application/pdf'
    assert pdf.headers['content-disposition'].endswith('.pdf"')
    assert 'no-store' in pdf.headers['cache-control']
    text = ' '.join(' '.join(page.extract_text().split()) for page in PdfReader(BytesIO(pdf.content)).pages)
    for phrase in ('Tóm tắt', 'Chi tiết hỏi đáp', 'phân tích fpt', 'Giá: 45.450 VND.', 'Giá VCB?',
                   'https://fireant.vn/bai-viet/x/1', 'Không phải khuyến nghị đầu tư'):
        assert phrase in text

    xlsx = http.get('/api/research/chat/sessions/s1/export?format=xlsx')
    assert xlsx.status_code == 200
    assert xlsx.headers['content-type'] == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    assert xlsx.headers['content-disposition'].endswith('.xlsx"')
    workbook = load_workbook(BytesIO(xlsx.content))
    assert workbook.sheetnames == ['Tóm tắt', 'Hỏi đáp', 'Nguồn']
    assert workbook['Tóm tắt']['B4'].value == 2
    assert workbook['Tóm tắt']['B7'].value == DISCLAIMER
    assert workbook['Hỏi đáp']['B2'].value == '20/11/2026 10:21'
    assert workbook['Hỏi đáp']['C2'].value == 'phân tích fpt'
    assert workbook['Hỏi đáp']['D3'].value == 'VCB: 52,1 nghìn đồng.'
    assert ('Hỏi đáp', 1, 1, 'Tin FPT', 'https://fireant.vn/bai-viet/x/1') in list(workbook['Nguồn'].values)


def test_pdf_paginates_and_treats_chat_text_as_plain():
    data = build_export(doc())
    data['turns'][0]['answer'] = '<b>Ví dụ & dữ liệu</b>\n' + ('Dòng trả lời có dấu\n' * 160) + 'Cuối câu trả lời.'
    pages = PdfReader(BytesIO(render_pdf(data))).pages
    assert len(pages) > 1
    text = ' '.join(page.extract_text() for page in pages)
    assert '<b>Ví dụ & dữ liệu</b>' in text
    assert 'Cuối câu trả lời.' in text
    assert 'VCB: 52,1 nghìn đồng.' in text


def test_xlsx_preserves_long_turns_as_literal_text():
    data = build_export(doc())
    question = '=SUM(1,2)'
    answer = ('Dữ liệu ' * 5000) + 'kết thúc'
    data['turns'][0].update(question=question, answer=answer)
    sheet = load_workbook(BytesIO(render_xlsx(data)))['Hỏi đáp']
    assert sheet['C2'].value == question and sheet['C2'].data_type == 's'
    parts = [row[3] for row in list(sheet.values)[1:] if row[0] == 1]
    assert len(parts) > 1 and ''.join(parts) == answer


def test_download_is_owner_only_and_format_is_checked():
    assert client('other').get('/api/research/chat/sessions/s1/export').status_code == 404
    for format in ('pdf', 'xlsx'):
        assert client('other').get(f'/api/research/chat/sessions/s1/export?format={format}').status_code == 404
    assert client().get('/api/research/chat/sessions/s1/export?format=csv').status_code == 422


def test_summary_heading_shows_latest_period_in_words():
    from src.retrieval_orchestration.conversation_summary import period_text
    assert period_text(['LATEST_AVAILABLE_PERIOD']) == 'kỳ gần nhất'
    assert period_text(['2025', '2026-Q3']) == '2025, 2026-Q3'



def test_fr20_pdf_and_xlsx_render_period_unit_locator_and_missing_data_notice():
    rich = {
        'session_id': 's-fr20-files',
        'messages': [
            {'role': 'user', 'content': 'Doanh thu FPT 2024?', 'timestamp': '2026-11-20T03:00:00+00:00'},
            {'role': 'assistant', 'content': 'Doanh thu thuần 62.849 tỷ đồng. [1]',
             'timestamp': '2026-11-20T03:00:05+00:00',
             'result': {'status': 'EVIDENCE_READY',
                        'scope': {'companies': ['FPT'], 'periods': ['FY2024'], 'unit': 'tỷ đồng'},
                        'answering': {'status': 'DRAFT_READY', 'citations': [{
                            'citation_number': 1, 'title': 'BCTC FPT 2024', 'source_type': 'BCTC',
                            'period': 'FY2024', 'unit': 'tỷ đồng',
                            'locator': {'page_number': 12, 'section': 'KQKD', 'table_id': 'IS-01',
                                        'url': 'https://example.vn/fpt-2024.pdf'},
                        }]}}},
            {'role': 'user', 'content': 'Doanh thu FPT 2030?', 'timestamp': '2026-11-20T03:01:00+00:00'},
            {'role': 'assistant', 'content': 'Chưa có dữ liệu năm 2030.',
             'result': {'status': 'INSUFFICIENT_EVIDENCE',
                        'scope': {'companies': ['FPT'], 'periods': ['2030']},
                        'answering': {'status': 'INSUFFICIENT_EVIDENCE',
                                      'reason_code': 'REQUESTED_PERIOD_NOT_IN_SOURCE',
                                      'message': 'Chưa có báo cáo năm 2030.', 'citations': []}}},
        ],
    }
    data = build_export(rich)
    pdf_text = ' '.join(' '.join(p.extract_text().split()) for p in PdfReader(BytesIO(render_pdf(data))).pages)
    for phrase in ('FY2024', 'tỷ đồng', 'Trang 12', 'KQKD', 'Bảng IS-01', 'Lưu ý thiếu dữ liệu', '2030'):
        assert phrase in pdf_text

    wb = load_workbook(BytesIO(render_xlsx(data)))
    assert wb.sheetnames == ['Tóm tắt', 'Hỏi đáp', 'Nguồn']
    assert wb['Tóm tắt']['B4'].value == 2
    assert wb['Tóm tắt']['B7'].value == DISCLAIMER
    summary_labels = {row[0]: row[1] for row in wb['Tóm tắt'].values}
    assert 'FY2024' in summary_labels['Kỳ báo cáo']
    assert 'tỷ đồng' in summary_labels['Đơn vị']
    assert '2030' in summary_labels['Lưu ý thiếu dữ liệu']
    turns_rows = list(wb['Hỏi đáp'].values)
    assert turns_rows[0] == ('Lượt', 'Thời gian (GMT+7)', 'Câu hỏi', 'Trả lời', 'Kỳ báo cáo', 'Đơn vị', 'Lưu ý thiếu dữ liệu')
    assert turns_rows[1][4] == 'FY2024' and turns_rows[1][5] == 'tỷ đồng'
    assert '2030' in (turns_rows[2][6] or '')
    sources_rows = list(wb['Nguồn'].values)
    assert sources_rows[0] == ('Phần', 'Lượt', 'Số trích dẫn', 'Tên nguồn', 'URL', 'Kỳ báo cáo', 'Đơn vị', 'Vị trí trích dẫn')
    assert any(r[5] == 'FY2024' and r[6] == 'tỷ đồng' and 'Trang 12' in (r[7] or '') for r in sources_rows[1:])
