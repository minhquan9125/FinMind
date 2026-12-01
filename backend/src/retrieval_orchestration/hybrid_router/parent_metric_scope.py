"""Identify a parent-company metric in a coordinated relationship question."""
import re


def parent_metric_requested(normalized, companies, metric_code):
    if not metric_code or len(companies) != 1:
        return False
    company = re.escape(companies[0].lower())
    metric = r'(?:doanh thu|loi nhuan|tong tai san|von chu so huu|dong tien|no phai tra)'
    clauses = re.split(r'\b(?:va|dong thoi)\b', normalized)
    for clause in clauses[1:]:
        clause = clause.strip()
        if not re.match(metric + r'\b', clause):
            continue
        if re.search(r'\b(?:cong ty con|cong ty lien ket|don vi thanh vien|cua chung|cua ho|tung cong ty)\b', clause):
            continue
        if re.search(r'\bcua\s+(?:cong ty\s+)?' + company + r'\b', clause):
            return True
        if re.match(company + r'\s+co\b', clauses[0].strip()):
            return True
    return False
