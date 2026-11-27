"""The v6 SDK adapter must preserve the API's price units and source identity."""

import unittest
from datetime import date

from backend.src.market_data.vnstock_v6 import quote_rows, history_rows
from backend.src.market_data.validation import normalize_quote
from backend.src.market_data.history import normalize_history
from backend.src.market_data.activity_store import source_from_envelope


class VnstockV6AdapterTests(unittest.TestCase):
    def test_quote_keeps_vnd_prices_and_records_fhsc_source(self):
        rows = quote_rows([{
            "symbol": "FPT", "exchange": "HOSE", "time": "2026-11-27T02:30:00Z",
            "open_price": 92000, "high_price": 93000, "low_price": 91000,
            "close_price": 92500, "total_volume": 12345,
        }], source="fhsc")
        self.assertEqual(rows, [{
            "symbol": "FPT", "exchange": "HOSE", "TD": "27/11/2026",
            "open_price": "92000", "high_price": "93000", "low_price": "91000",
            "close_price": "92500", "volume_accumulated": 12345,
            "source": "vnstock_fhsc",
        }])

    def test_history_keeps_thousand_vnd_and_source(self):
        rows = history_rows([{
            "time": "2026-11-26T00:00:00Z", "open": 90.5, "high": 92,
            "low": 90, "close": 91.5, "volume": 1000,
        }])
        self.assertEqual(rows[0]["close"], "91.5")
        self.assertEqual(rows[0]["volume"], 1000)

    def test_new_quote_is_labelled_fhsc_and_does_not_merge_with_kbs(self):
        row = quote_rows([{
            "symbol": "FPT", "exchange": "HOSE", "time": "2026-11-27T02:30:00Z",
            "open_price": 92000, "high_price": 93000, "low_price": 91000,
            "close_price": 92500, "total_volume": 12345,
        }], source="fhsc")[0]
        bar = normalize_quote(row, "2026-11-27T09:30:00+07:00",
                              today=date(2026, 11, 27), automatic=True)
        self.assertEqual(bar["source"], "vnstock_fhsc")
        with self.assertRaises(ValueError):
            normalize_quote(row, "2026-11-27T09:30:00+07:00",
                            today=date(2026, 11, 27), automatic=True,
                            previous={**bar, "source": "vnstock_kbs"})

    def test_new_history_is_labelled_fhsc(self):
        result = normalize_history("FPT", {
            "fetched_at": "2026-11-27T09:30:00+07:00",
            "source": "vnstock_fhsc", "price_unit": "thousand_vnd",
            "rows": history_rows([{
                "time": "2026-11-26T00:00:00Z", "open": 90.5,
                "high": 92, "low": 90, "close": 91.5, "volume": 1000,
            }]),
        })
        self.assertEqual(result["source"], "vnstock_fhsc")
        self.assertEqual(result["bars"][0]["source"], "vnstock_fhsc")

    def test_activity_archive_does_not_relabel_fhsc_as_kbs(self):
        self.assertEqual(source_from_envelope({"source": "vnstock_fhsc"}), "vnstock_fhsc")
        self.assertEqual(source_from_envelope({}), "vnstock_kbs")
        with self.assertRaises(ValueError):
            source_from_envelope({"source": "unknown"})

    def test_bad_quote_does_not_hide_another_valid_symbol(self):
        valid = {
            "symbol": "FPT", "exchange": "HOSE", "time": "2026-11-27T02:30:00Z",
            "open_price": 92000, "high_price": 93000, "low_price": 91000,
            "close_price": 92500, "total_volume": 12345,
        }
        rows = quote_rows([{**valid, "symbol": "VCB", "total_volume": None}, valid],
                          source="fhsc")
        self.assertEqual([row["symbol"] for row in rows], ["FPT"])


if __name__ == "__main__":
    unittest.main()
