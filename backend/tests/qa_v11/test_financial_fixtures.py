"""Verify workbook values through the existing cleaner and price analytics."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path
import sys

import pytest

from src.retrieval_orchestration.price_analytics import PriceAnalytics

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "data_pipeline" / "FinancialCleaner"))
from cleaner import clean_financial_data, codec
from cleaner.core import SECTIONS


PERIOD_FIELDS = {"year", "period_type", "period_label", "quarter"}
METRICS = {"revenue": "NET_REVENUE", "profit": "PROFIT_AFTER_TAX"}


def annual(**values):
    return {"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "quarter": 5, **values}


def quarter(number, **values):
    return {"year": 2024, "period_type": "QUARTER", "period_label": f"2024-Q{number}", "quarter": number, **values}


def cleaner(rows):
    payload = {"symbol": "FPT", "financial_data": {"income_statement": rows}}
    result = clean_financial_data(payload, section_maps={"income_statement": METRICS},
                                  labels_vi={"NET_REVENUE": "Doanh thu", "PROFIT_AFTER_TAX": "Lợi nhuận"},
                                  meta_keys=PERIOD_FIELDS)
    return result


def metrics(result):
    return result["báo_cáo_tài_chính"][SECTIONS["income_statement"]]


def test_zero_null_and_invalid_raw_stays_unchanged():
    zero, missing, invalid = annual(revenue=0), annual(revenue=None), annual(revenue="abc")
    valid, absent = metrics(cleaner([zero]))[0]["chỉ_tiêu"], metrics(cleaner([missing]))[0]["chỉ_tiêu"]
    assert valid == [{"mã_chuẩn": "NET_REVENUE", "tên_chỉ_tiêu": "Doanh thu", "trường_gốc": "revenue", "giá_trị": 0}]
    assert type(valid[0]["giá_trị"]) is int
    assert absent == []
    with pytest.raises(ValueError, match="chuỗi số"):
        cleaner([invalid])
    assert [row["revenue"] for row in (zero, missing, invalid)] == [0, None, "abc"]


def test_negative_zero_and_ambiguous_grouping():
    for value in (-15, 0, "1234567"):
        source = annual(revenue=value)
        assert metrics(cleaner([source]))[0]["chỉ_tiêu"][0]["giá_trị"] == value
        assert source["revenue"] == value
    for value in ("1.234.567", "1,234.56"):
        source = annual(revenue=value)
        with pytest.raises(ValueError, match="dấu phân cách"):
            cleaner([source])
        assert source["revenue"] == value


def test_normalized_fpt_fy_and_q1_remain_separate():
    rows = [annual(revenue=100), quarter(1, revenue=20)]
    original = deepcopy(rows)
    result = metrics(cleaner(rows))
    assert [row["kỳ_báo_cáo"] for row in result] == ["2024-YEAR", "2024-Q1"]
    assert [row["quý"] for row in result] == [None, 1]
    assert [row["chỉ_tiêu"][0]["giá_trị"] for row in result] == [100, 20]
    assert [row["chỉ_tiêu"][0]["mã_chuẩn"] for row in result] == ["NET_REVENUE", "NET_REVENUE"]
    assert rows == original


def test_nan_is_rejected_and_zero_is_serialized_as_number():
    invalid = annual(revenue=0, profit=float("nan"))
    with pytest.raises(ValueError, match="NaN"):
        cleaner([invalid])
    assert invalid["revenue"] == 0 and invalid["profit"] != invalid["profit"]
    valid = annual(revenue=0, profit=None, extra_key="abc")
    original = deepcopy(valid)
    normalized = cleaner([valid])
    serialized = codec.dumps(normalized)
    parsed = codec.loads(serialized)
    assert type(metrics(parsed)[0]["chỉ_tiêu"][0]["giá_trị"]) is int
    assert metrics(parsed)[0]["chỉ_tiêu"][0]["giá_trị"] == 0
    assert "NaN" not in serialized and valid == original
    audit = parsed["thống_kê_lọc"]["chi_tiết_phần"][SECTIONS["income_statement"]]
    assert audit["trường_đã_loại"] == {"extra_key": 1, "profit": 1}


class PriceFixture:
    def __init__(self, bars):
        self.data = [{"date": day, "close": price} for day, price in bars]
        self.calls = []

    async def symbols(self):
        return {"FPT", "VCB"}

    async def bars(self, symbol, start, end):
        self.calls.append((symbol, start, end))
        return [item for item in self.data if start <= item["date"] < end]


TODAY = date(2026, 11, 13)
START = date(2024, 1, 2)
END = date(2024, 1, 3)
MOVEMENT = "Giá đóng cửa FPT tăng hay giảm bao nhiêu % từ 02/01/2024 đến 03/01/2024?"


@pytest.mark.asyncio
async def test_two_price_dates_produce_ten_percent_and_sources():
    store = PriceFixture([(START, Decimal(100)), (END, Decimal(110))])
    result = await PriceAnalytics(store).answer(MOVEMENT, TODAY)
    summary = result["answering"]["draft"]
    assert "+10%" in summary and "100" in summary and "110" in summary
    assert "02/01/2024" in summary and "03/01/2024" in summary
    assert store.calls and all(symbol == "FPT" for symbol, *_ in store.calls)
    assert "Nguồn: dữ liệu giá giao dịch hằng ngày" in summary


@pytest.mark.asyncio
async def test_reversed_price_range_does_not_silently_swap_dates():
    december = date(2024, 12, 31)
    january = date(2024, 1, 1)
    store = PriceFixture([(january, Decimal(100)), (december, Decimal(110))])
    result = await PriceAnalytics(store).answer(
        "Giá đóng cửa FPT tăng hay giảm bao nhiêu % từ 31/12/2024 đến 01/01/2024?", TODAY
    )
    assert result is not None and result["status"] == "NO_DATA"
    assert result["reason_code"] == "PRICE_REQUEST_INVALID"
    assert not store.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("first", [Decimal(0), None])
async def test_zero_or_missing_base_price_does_not_create_percent(first):
    store = PriceFixture([(START, first), (END, Decimal(110))])
    result = await PriceAnalytics(store).answer(MOVEMENT, TODAY)
    text = (result.get("answering") or {}).get("draft", result.get("message", ""))
    assert not any(char.isdigit() and following == "%" for char, following in zip(text, text[1:]))
    assert text, "A zero or missing base price must have an explanatory outcome"


@pytest.mark.asyncio
async def test_one_session_cannot_create_movement():
    store = PriceFixture([(START, Decimal(100))])
    result = await PriceAnalytics(store).answer(MOVEMENT, TODAY)
    text = (result.get("answering") or {}).get("draft", result.get("message", ""))
    assert text and ("không đủ" in text.lower() or "không thể" in text.lower() or result["status"] == "NO_DATA")
    assert all(start == START and end <= date(2024, 1, 4) for _, start, end in store.calls)

