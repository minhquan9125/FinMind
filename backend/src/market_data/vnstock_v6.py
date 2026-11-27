"""Adapt Vnstock 6's v5-profile frames to FinMind's validated envelopes."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation


VN = timezone(timedelta(hours=7))


def _volume(value):
    if isinstance(value, bool):
        raise ValueError("Invalid volume")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Invalid volume") from None
    if not number.is_finite() or number < 0 or number != number.to_integral_value():
        raise ValueError("Invalid volume")
    return int(number)


def _price(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Invalid price") from None
    if not number.is_finite() or number <= 0:
        raise ValueError("Invalid price")
    return str(number)


def quote_rows(rows, *, source):
    if source not in {"fhsc", "tcbs"}:
        raise ValueError("Unsupported quote source")
    adapted = []
    for item in rows:
        try:
            stamp = datetime.fromisoformat(item["time"].replace("Z", "+00:00"))
            if stamp.utcoffset() is None:
                raise ValueError("Quote timestamp needs timezone")
            adapted.append({
                "symbol": item["symbol"], "exchange": item["exchange"],
                "TD": stamp.astimezone(VN).strftime("%d/%m/%Y"),
                **{field + "_price": _price(item[field + "_price"])
                   for field in ("open", "high", "low", "close")},
                "volume_accumulated": _volume(item["total_volume"]),
                "source": "vnstock_" + source,
            })
        except (KeyError, TypeError, ValueError):
            continue
    return adapted


def history_rows(rows):
    return [
        {**item, **{field: _price(item[field]) for field in ("open", "high", "low", "close")},
         "volume": _volume(item["volume"])}
        for item in rows
    ]
