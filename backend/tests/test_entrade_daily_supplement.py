"""Tests for post-dividend corporate-action detection and Entrade 1D closing-price supplement."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import unittest
from unittest.mock import patch

from backend.scripts.refresh_market_prices import detect_corporate_action_adjustment
from backend.src.market_data.entrade_daily import (
    compute_wilder_rsi14,
    fallback_price_analysis,
    supplement_db_activity_rows,
    supplement_db_benchmark_rows,
    supplement_db_price_rows,
    supplement_ohlcv,
)
from backend.src.market_data.repository import FileMarketDataRepository
from backend.src.retrieval_orchestration.market_research import MarketResearch

VN = timezone(__import__("datetime").timedelta(hours=7))


class CorporateActionRefreshTests(unittest.TestCase):
    def test_uniform_dividend_scaling_is_recognized_while_corruption_is_rejected(self):
        # Mirrors FPT's 27/11/2026 cash dividend (~0.977528 factor across OHLC, volumes identical)
        window = [
            {"trade_date": date(2026, 11, 20 + i), "open": "45.0000", "high": "46.0000",
             "low": "44.0000", "close": "44.5000", "volume": 1000000 + i * 100}
            for i in range(6)
        ]
        candidate = [
            {"trade_date": f"2026-11-{20 + i:02d}", "open": "43.9900", "high": "44.9700",
             "low": "43.0100", "close": "43.5000", "volume": 1000000 + i * 100}
            for i in range(6)
        ] + [
            {"trade_date": "2026-12-04", "open": "45.8000", "high": "47.0000",
             "low": "45.6000", "close": "46.8000", "volume": 17678400},
        ]
        factor = detect_corporate_action_adjustment(window, candidate)
        self.assertIsNotNone(factor)
        self.assertAlmostEqual(float(factor), 43.5 / 44.5, places=4)

        # Volume mismatch -> rejected (None)
        bad_vol = [dict(r) for r in candidate]
        bad_vol[2] = {**bad_vol[2], "volume": 999}
        self.assertIsNone(detect_corporate_action_adjustment(window, bad_vol))

        # Single-field spike (open unscaled while close scaled) -> rejected (None)
        bad_ohlc = [dict(r) for r in candidate]
        bad_ohlc[1] = {**bad_ohlc[1], "open": "45.0000"}
        self.assertIsNone(detect_corporate_action_adjustment(window, bad_ohlc))


class EntradeDailySupplementTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 4, 18, 0, tzinfo=VN)
        self.sample_daily = {
            "symbol": "FPT",
            "interval": "1D",
            "source": "ENTRADE",
            "fetched_at": self.now.isoformat(),
            "price_unit": "thousand_vnd",
            "bars": [
                {
                    "date": f"2026-11-{10 + i:02d}",
                    "open": "44.0", "high": "45.0", "low": "43.5", "close": "44.5",
                    "volume": 5000000, "status": "closed", "quality": "complete",
                    "price_basis": "adjusted", "volume_basis": "unknown",
                    "price_unit": "thousand_vnd", "source": "ENTRADE",
                }
                for i in range(20)
            ] + [
                {
                    "date": "2026-12-03",
                    "open": "45.1", "high": "45.8", "low": "45.0", "close": "45.6",
                    "volume": 14287600, "status": "closed", "quality": "complete",
                    "price_basis": "adjusted", "volume_basis": "unknown",
                    "price_unit": "thousand_vnd", "source": "ENTRADE",
                },
                {
                    "date": "2026-12-04",
                    "open": "45.8", "high": "47.0", "low": "45.6", "close": "46.8",
                    "volume": 17678400, "status": "closed", "quality": "complete",
                    "price_basis": "adjusted", "volume_basis": "unknown",
                    "price_unit": "thousand_vnd", "source": "ENTRADE",
                },
            ],
        }

    def test_supplement_ohlcv_preserves_db_history_and_appends_new_closed_days(self):
        db_payload = {
            "symbol": "FPT",
            "interval": "1D",
            "source": "ENTRADE",
            "price_unit": "thousand_vnd",
            "fetched_at": "2026-11-26T16:00:00+07:00",
            "bars": [
                {"date": "2026-11-26", "open": "45.6", "high": "46.45", "low": "44.5", "close": "44.5",
                 "volume": 13993100, "status": "closed", "source": "ENTRADE", "price_basis": "unadjusted"},
            ],
        }
        with patch("backend.src.market_data.entrade_daily.fetch_entrade_daily_bars", return_value=self.sample_daily):
            merged = supplement_ohlcv("FPT", db_payload, limit=250, has_db_bars=True, now=self.now)
        # Historical DB bar on 2026-11-26 keeps its unadjusted 44.5 close
        by_date = {b["date"]: b for b in merged["bars"]}
        self.assertEqual(by_date["2026-11-26"]["close"], "44.5")
        # Latest closed session 2026-12-04 is appended with 46.8 close
        self.assertEqual(merged["bars"][-1]["date"], "2026-12-04")
        self.assertEqual(merged["bars"][-1]["close"], "46.8")

    def test_supplement_db_price_rows_and_offline_fallback_analysis(self):
        db_rows = [
            {
                "price_id": f"p-{i}",
                "trade_date": date(2026, 11, 5 + i),
                "open": Decimal("44.0"), "high": Decimal("45.0"),
                "low": Decimal("43.5"), "close": Decimal("44.5"),
                "volume": 5000000, "price_scale": 1000, "is_adjusted": False,
                "payload_id": "pay-1", "source_id": "src-1",
                "source_name": "ENTRADE", "approval_status": "APPROVED",
            }
            for i in range(20)
        ]
        with patch("backend.src.market_data.entrade_daily.fetch_entrade_daily_bars", return_value=self.sample_daily), \
             patch("backend.src.market_data.entrade_daily.fetch_index_daily_bars", return_value=None):
            rows = supplement_db_price_rows("FPT", db_rows, as_of=date(2026, 12, 4), max_rows=21, now=self.now)
            self.assertEqual(rows[-1]["trade_date"], date(2026, 12, 4))
            self.assertEqual(rows[-1]["close"], Decimal("46.8"))

            offline = fallback_price_analysis("FPT", as_of=date(2026, 12, 4), now=self.now)
            self.assertIsNotNone(offline)
            self.assertEqual(offline["as_of"], "2026-12-04")
            self.assertEqual(offline["metrics"]["close_vnd"], "46800.0000")

    def test_market_research_quote_uses_entrade_supplement_when_live_stale(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, \
             patch("backend.src.market_data.entrade_daily.fetch_entrade_daily_bars", return_value=self.sample_daily):
            repo = FileMarketDataRepository(Path(tmp))
            mr = MarketResearch(repo, services=lambda: (None, None), now=lambda: self.now, supplement_entrade=True)
            res = mr._quote("FPT", {"companies": ["FPT"], "source_type": "PRICE", "_market_request": {"kind": "QUOTE"}}, None)
            self.assertEqual(res["status"], "PRICE_READY")
            self.assertIn("46,800 VND", res["draft"])
            self.assertIn("04/12/2026", res["draft"])

    def test_unadjusted_dividend_cliff_switches_to_uniform_adjusted_entrade_series(self):
        # Mirrors BID's 2026-12-08 ex-dividend cliff (~30.0 -> 24.5) in unadjusted DB rows.
        db_rows = [
            {
                "price_id": f"p-{i}",
                "trade_date": date(2026, 11, 10 + i),
                "open": Decimal("30.0"), "high": Decimal("30.5"),
                "low": Decimal("29.5"), "close": Decimal("30.0"),
                "volume": 5000000, "price_scale": 1000, "is_adjusted": False,
                "payload_id": "pay-1", "source_id": "src-1",
                "source_name": "ENTRADE", "approval_status": "APPROVED",
            }
            for i in range(19)
        ] + [
            {
                "price_id": "p-cliff",
                "trade_date": date(2026, 12, 4),
                "open": Decimal("24.6"), "high": Decimal("25.0"),
                "low": Decimal("24.4"), "close": Decimal("24.5"),
                "volume": 5000000, "price_scale": 1000, "is_adjusted": False,
                "payload_id": "pay-1", "source_id": "src-1",
                "source_name": "ENTRADE", "approval_status": "APPROVED",
            }
        ]
        with patch("backend.src.market_data.entrade_daily.fetch_entrade_daily_bars", return_value=self.sample_daily):
            rows = supplement_db_price_rows("BID", db_rows, as_of=date(2026, 12, 4), max_rows=21, now=self.now)
        self.assertTrue(all(r["is_adjusted"] for r in rows))
        self.assertEqual(rows[-1]["close"], Decimal("46.8"))
        self.assertIsNotNone(compute_wilder_rsi14(rows))

    def test_benchmark_and_activity_supplements_fill_missing_or_mixed_db_windows(self):
        wanted = {date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)}
        # DB only has 1 of 3 dates -> supplement fills all 3 on a single uniform source
        db_bench = [{
            "index_symbol": "VNINDEX", "trade_date": date(2026, 12, 2),
            "close": Decimal("1650"), "payload_id": "old", "source_id": "kbs",
            "source_name": "vnstock_kbs", "approval_status": "APPROVED",
        }]
        idx_payload = {
            "symbol": "VNINDEX",
            "bars": [
                {"date": "2026-12-02", "close": "1650"},
                {"date": "2026-12-03", "close": "1660"},
                {"date": "2026-12-04", "close": "1670"},
            ],
        }
        with patch("backend.src.market_data.entrade_daily.fetch_index_daily_bars", return_value=idx_payload):
            filled = supplement_db_benchmark_rows(db_bench, wanted, index_symbol="VNINDEX", now=self.now)
        self.assertEqual([r["trade_date"] for r in filled], sorted(wanted))
        self.assertEqual({r["source_name"] for r in filled}, {"vnstock_js_vci"})

        stock_rows = [{"trade_date": d} for d in sorted(wanted)]
        fa_rows = [
            {
                "symbol": "BID", "trade_date": d, "volume": 1000, "total_value_vnd": Decimal("25000000.0000"),
                "foreign_buy_volume": 300, "foreign_sell_volume": 100,
                "foreign_buy_value_vnd": Decimal("7500000.0000"), "foreign_sell_value_vnd": Decimal("2500000.0000"),
                "volume_basis": "total", "value_basis": "total",
                "observation_status": "after_close", "quality_status": "validated",
                "source_updated_at": self.now, "fetched_at": self.now,
                "payload_id": f"fa-{d}", "field_payload_ids": {},
                "source_id": "fireant-historical-1d", "source_name": "fireant", "approval_status": "APPROVED",
            }
            for d in sorted(wanted)
        ]
        with patch("backend.src.market_data.entrade_daily.fetch_fireant_daily_activity", return_value=fa_rows):
            act = supplement_db_activity_rows("BID", [], stock_rows, as_of=date(2026, 12, 4), now=self.now)
        self.assertEqual(len(act), 3)
        self.assertEqual(act[-1]["foreign_buy_volume"], 300)


if __name__ == "__main__":
    unittest.main()
