"""Public feed observations retain the same date, unit and source isolation rules."""
from datetime import date

import pytest

from backend.src.market_data.validation import normalize_quote
from backend.tests.test_market_data_validation import base_row, FETCHED_AT, TODAY


def test_public_feed_preserves_vnd_to_thousand_conversion_and_source():
    row = {**base_row(), 'source': 'vnstock_js_vci'}
    bar = normalize_quote(row, FETCHED_AT, today=TODAY, automatic=True)
    assert bar['close'] == '61'
    assert bar['source'] == 'vnstock_js_vci'
    assert bar['date'] == '2026-10-08'


def test_poll_receipt_cannot_make_yesterday_a_live_trade():
    row = {**base_row(), 'source': 'vnstock_js_vci', 'TD': '07/10/2026'}
    with pytest.raises(ValueError):
        normalize_quote(row, FETCHED_AT, today=TODAY, automatic=True)


def test_public_feed_cannot_replace_existing_same_day_other_source():
    previous = normalize_quote(base_row(), FETCHED_AT, today=TODAY, automatic=False)
    previous['status'] = 'closed'
    with pytest.raises(ValueError):
        normalize_quote({**base_row(), 'source':'vnstock_js_vci'}, FETCHED_AT,
                        today=TODAY, automatic=True, previous=previous)
