"""Answer "so sánh lợi nhuận với năm ngoái", "so với 2025", "so sánh xem" from the stored financial reports.

A named metric is compared alone; a bare comparison covers the representative ones. The latest reported period is
compared with the same period one year earlier. Numbers and percentages are computed here, never by a model.
Other periods, prices and other profit types keep their own paths.
"""
import re
from decimal import Decimal

from .retrieval_flow.intent import _fold
from .trend_question import _companies

_COMPARE = re.compile(r'\b(?:so sanh|so voi|doi chieu|tang hay giam|tang giam|tang truong|chenh lech)\b')
_LAST_YEAR = re.compile(r'\b(?:nam ngoai|nam truoc|nam roi|cung ky)\b')
_YEAR = re.compile(r'\b(?:19|20)\d{2}\b')
# A named quarter/date, a price topic, another document or a metric with its own row is another question.
_OTHER = re.compile(r'\b(?:quy|q) ?[1-4]\b|\b(?:gia|xu huong|sma|khoi luong|bctn|thuong nien|tin|bai|truoc thue|'
                    r'cong ty me|co dong|luy ke|no xau|no vay|ngan han|dai han|von dieu le|von hoa|dong tien|'
                    r'roe|roa|eps|bien|chi phi|nhan su)\b|\d{1,2}/\d{1,4}')
NAMES = {'revenue': 'Doanh thu thuần', 'profit': 'Lợi nhuận sau thuế', 'assets': 'Tổng tài sản',
         'liabilities': 'Nợ phải trả', 'equity': 'Vốn chủ sở hữu'}
_WORDS = {'revenue': r'doanh thu(?: thuan)?', 'profit': r'loi nhuan(?: sau thue)?|lnst', 'assets': r'(?:tong )?tai san',
          'liabilities': r'(?:tong )?no(?: phai tra)?', 'equity': r'(?:tong )?von(?: chu so huu)?'}
_FILLER = set('so sanh xem di thu giup cho toi minh em nhe voi va cua cong ty ma doanh nghiep tinh hinh kinh tai chinh '
              'ket qua hoat dong cac chi tieu tieu bieu chinh nay no'.split())


def yoy_request(text, context, symbols):
    """{'symbol', 'metrics', 'year'} for a same-period-last-year question about one company, else None."""
    norm = _fold(text).strip(' .?!')
    years = set(_YEAR.findall(norm))
    if not _COMPARE.search(norm) or _OTHER.search(norm) or len(years) > 1:
        return None
    named = _companies(norm, symbols)
    companies = named or [c for c in (context or {}).get('companies') or [] if c in symbols]
    if len(companies) != 1:
        return None
    metrics = [key for key, words in _WORDS.items() if re.search(rf'\b(?:{words})\b', norm)]
    if not years and not _LAST_YEAR.search(norm):
        # "so sánh đi", "so sánh lợi nhuận FPT": nothing else may be left for another kind of comparison.
        rest = norm
        for words in _WORDS.values():
            rest = re.sub(rf'\b(?:{words})\b', ' ', rest)
        left = set(re.findall(r'[a-z0-9]+', rest)) - _FILLER - {s.lower() for s in companies}
        if 'so sanh' not in norm or left:
            return None
    return {'symbol': companies[0], 'metrics': metrics or list(NAMES),
            'year': int(next(iter(years))) if years else None}


def _number(value):
    return f'{value:,.1f}'.replace(',', ' ').replace('.', ',').replace(' ', '.')


def _period(code):
    year, _, quarter = code.partition('-Q')
    return f'quý {quarter}/{year}' if quarter else f'năm {year}'


def corpus_question(request, comparison):
    """No verified pair in the DB: the full-year comparison the report-text path can answer from its sources."""
    period = comparison['period']
    if any(item['current'] is not None and item['prior'] is not None for item in comparison['metrics'].values()):
        return None
    last = int(period[:4]) - ('-Q' in period)
    metric = request['metrics'][0] if len(request['metrics']) == 1 else 'profit'
    if metric == 'revenue' and comparison.get('industry') == 'BANK':
        metric = 'profit'
    return f"{NAMES[metric]} {request['symbol']} năm {last} so với năm {last - 1}"


def render_yoy(symbol, comparison, metrics, year=None):
    """Text, or None when the question names a year other than the one before the latest period."""
    if not comparison:
        return None
    current = comparison['period']
    newest = comparison.get('newest') or current
    if year is not None and year != int(newest[:4]) - 1:
        return None
    prior = f'{int(current[:4]) - 1}{current[4:]}'
    lines, sources = [f'{symbol} — {_period(current)} so với cùng kỳ năm trước ({_period(prior)}):'], []
    if newest != current:
        lines.insert(0, f'Số liệu {_period(newest)} của {symbol} chưa xác nhận đủ để so với cùng kỳ; '
                        f'kỳ gần nhất so được là {_period(current)}.')
    for metric in metrics:
        item = comparison['metrics'].get(metric) or {}
        name = 'Tổng thu nhập hoạt động' if metric == 'revenue' and comparison.get('industry') == 'BANK' else NAMES[metric]
        now, before, change = item.get('current'), item.get('prior'), item.get('change_percent')
        if now is None or before is None:
            lines.append(f'• {name}: chưa có đủ số liệu đã xác nhận đơn vị của hai kỳ.')
            continue
        text = f'• {name}: {_number(Decimal(now) / 10**9)} tỷ đồng, cùng kỳ {_number(Decimal(before) / 10**9)} tỷ đồng'
        if change is None:
            text += '; chưa tính tăng/giảm vì chưa xác nhận được hai số cùng cơ sở so sánh'
        else:
            value = Decimal(change)
            text += f' (tăng {_number(value)}%)' if value > 0 else f' (giảm {_number(-value)}%)' if value < 0 else ' (không đổi)'
        lines.append(text + '.')
        if item.get('title'):
            source = f'{item["title"]}, trang {item["page"]}'
            if source not in sources:
                sources.append(source)
    if '-Q' in current:
        if any((comparison['metrics'].get(m) or {}).get('change_percent') is not None for m in metrics
               if m in ('revenue', 'profit')):
            lines.append('Doanh thu và lợi nhuận là số của riêng quý.')
        if set(metrics) & {'assets', 'liabilities', 'equity'}:
            lines.append('Tài sản, nợ và vốn là số cuối quý.')
    lines.append('Nguồn: ' + ('; '.join(sources) if sources else 'báo cáo tài chính trong cơ sở dữ liệu FinMind')
                 + '. Phần trăm do hệ thống tính.')
    return '\n'.join(lines)
