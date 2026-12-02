"""Company ticker aliases shared by graph consumers."""
import json
import os
from functools import lru_cache
from pathlib import Path


def registry_tickers() -> dict[str, str]:
    """Ticker -> company entity ID; a ticker claimed by two entities is left out."""
    default = Path(__file__).resolve().parents[1] / "sprint4_runtime" / "company.registry.json"
    rows = json.loads(Path(os.environ.get("SPRINT4_COMPANY_REGISTRY", default)).read_text("utf-8"))
    owners: dict[str, set[str]] = {}
    for row in rows:
        for ticker in row.get("ticker_aliases") or []:
            owners.setdefault(ticker.upper(), set()).add(row["entity_id"])
    return {t: ids.pop() for t, ids in owners.items() if len(ids) == 1}


@lru_cache(maxsize=1)
def get_ticker_map() -> dict[str, str]:
    return {entity_id: ticker for ticker, entity_id in registry_tickers().items()}
