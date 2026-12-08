"""Tests for post-dividend corporate-action detection and Entrade 1D closing-price supplement."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import unittest
from unittest.mock import patch

from backend.scripts.refresh_market_prices import detect_corporate_action_adjustment
from backend.src.market_data.entrade_daily import (
    fallback_price_analysis,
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


if __name__ == "__main__":
    unittest.main()
