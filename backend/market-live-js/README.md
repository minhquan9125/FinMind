# FinMind public price display feed

Pinned `vnstock-js@2.0.0`, repository https://github.com/ttqteo/vnstock-js,
Apache-2.0. This bridge uses its VCI dated daily candles, without a brokerage key.
It does **not** use or claim SSI WebSocket/tick streaming. A successful HTTP read
does not prove a provider latency SLA.

Set `FINMIND_LIVE_ENABLED=1`, `FINMIND_VNSTOCK_SOURCE=js_vci`,
`FINMIND_LIVE_POLL_SECONDS=15`. Node 22 must be available to the API process.
The JSON-lines worker remains under the existing single collector lock, quota,
session calendar, timeout, backoff and visible-chart lease controls. Background
collection covers the ten project stocks every 60 seconds during sessions;
visible symbols are polled no more frequently than every 15 seconds. Requests
inside a batch are spaced by 250 ms and have no automatic HTTP retry.

The source's candle date is retained. Receiving yesterday's candle today never
makes it a current-session observation. Prices enter as full VND and the Python
validator converts to the chart's thousand VND convention. Invalid or missing
candles are rejected, and source errors preserve the last valid display.

This feed is display-only. It cannot replace existing same-day bars from another
source, overwrite closed candles, or write provider observations to PostgreSQL.
The existing host jobs retain daily prices and financial report ingestion.
Historical data requested through the API is a separate runtime file cache;
closed existing file bars remain protected by the repository's merge policy.
No news, corpus, citations or graph records are changed by the feed.

Build from the repository root with `docker build -f
backend/market-live-js/Dockerfile --build-arg REVISION=<git-commit> -t <image> .`.
Deploy only after the same image returns ten valid dated project candles from
the target VPS. Preserve the prior compose and private environment for rollback.
