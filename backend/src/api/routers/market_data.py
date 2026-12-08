"""Saved market data with a shared, bounded live-price overlay."""

import hashlib
import json
import logging
import re
from datetime import date
from typing import Any
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ...auth.authorization import Principal, READ_ROLES, WRITE_ROLES, current_principal, require_roles
from ...core.db import get_pool
from ...market_data.analysis_queries import get_price_analysis, get_price_trend, get_stored_bars
from ...market_data.repository import FileMarketDataRepository
from ...market_data.live import BusyError, stock_symbol

router = APIRouter(prefix="/api/market-data", tags=["market-data"], dependencies=[Depends(require_roles(*READ_ROLES))])


def get_market_data_repository() -> FileMarketDataRepository:
    # Swap this dependency for a Supabase reader later. The API contract stays the same.
    return FileMarketDataRepository()


def normalize_symbol(symbol: str) -> str:
    normalized = symbol.upper()
    if not re.fullmatch(r"[A-Z0-9]{1,10}", normalized):
        raise HTTPException(status_code=400, detail="Mã chứng khoán không hợp lệ.")
    return normalized


async def get_stored_ohlcv(symbol: str) -> dict | None:
    """Stored bars the analysis also reads. None (no bars, no database) keeps the crawler file."""
    try:
        return await get_stored_bars(get_pool(), symbol.upper())
    except (RuntimeError, OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError):
        return None


class _StoredBars:
    """Lets the live overlay read stored bars through the repository interface."""
    def __init__(self, data):
        self.data = data

    def get_ohlcv(self, symbol, limit):
        return {**self.data, "bars": self.data["bars"][-limit:]}


@router.get("/stocks/{symbol}/ohlcv")
def get_ohlcv(
    symbol: str,
    request: Request,
    response: Response,
    limit: int = Query(60, ge=1, le=250),
    if_none_match: str | None = Header(default=None),
    repository: FileMarketDataRepository = Depends(get_market_data_repository),
    stored: dict | None = Depends(get_stored_ohlcv),
) -> Any:
    try:
        normalized = normalize_symbol(symbol)
        base_repo = _StoredBars(stored) if stored else repository
        service = getattr(request.app.state, "live", None)
        result = (service.read(normalized, limit, repository=base_repo) if service is not None
                  else base_repo.get_ohlcv(normalized, limit))
        if getattr(request.app.state, "entrade_supplement", False):
            from ...market_data.entrade_daily import supplement_ohlcv
            result = supplement_ohlcv(
                normalized,
                result,
                limit=limit,
                has_db_bars=bool(stored),
                root=getattr(repository, "root", None),
            )
        # Both live quotes and requested limit participate in the HTTP validator.
        version = '"' + hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode()).hexdigest() + '"'
        if if_none_match == version:
            return Response(status_code=304, headers={"ETag": version, "Cache-Control": "no-cache"})
        response.headers["ETag"] = version
        response.headers["Cache-Control"] = "no-cache"
        return result
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=503, detail="Không đọc được dữ liệu OHLCV đã lưu.") from exc


def get_price_analysis_pool(request: Request):
    try:
        return get_pool()
    except RuntimeError:
        if getattr(request.app.state, "entrade_supplement", False):
            return None
        raise HTTPException(status_code=503, detail="Chưa kết nối được cơ sở dữ liệu giá.") from None


@router.get("/stocks/{symbol}/analysis")
async def price_analysis(request: Request, symbol: str, as_of: date | None = Query(None),
                         pool=Depends(get_price_analysis_pool)) -> dict:
    """Stored-price analysis, supplemented with verified closed Entrade 1D bars when enabled."""
    import asyncio
    use_supplement = bool(getattr(request.app.state, "entrade_supplement", False))
    extra = {"supplement": True} if use_supplement else {}
    if pool is None and use_supplement:
        from ...market_data.entrade_daily import fallback_price_analysis
        try:
            fallback = await asyncio.to_thread(fallback_price_analysis, symbol.upper(), as_of=as_of)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if fallback is not None:
            return fallback
        raise HTTPException(status_code=503, detail="Chưa kết nối được cơ sở dữ liệu giá.")
    try:
        result = await get_price_analysis(pool, symbol.upper(), as_of, **extra)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except LookupError:
        if use_supplement:
            from ...market_data.entrade_daily import fallback_price_analysis
            fallback = await asyncio.to_thread(fallback_price_analysis, symbol.upper(), as_of=as_of)
            if fallback is not None:
                return fallback
        raise HTTPException(status_code=404, detail="Chưa có dữ liệu giá đã lưu cho mã này.") from None
    except (RuntimeError, OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError):
        if use_supplement:
            from ...market_data.entrade_daily import fallback_price_analysis
            fallback = await asyncio.to_thread(fallback_price_analysis, symbol.upper(), as_of=as_of)
            if fallback is not None:
                return fallback
        raise HTTPException(status_code=503, detail="Chưa đọc được dữ liệu phân tích giá; vui lòng thử lại sau.") from None
    try:
        result["trend"] = await get_price_trend(pool, symbol.upper(), as_of, **extra)
    except Exception:  # the trend is additive; the analysis above stands without it
        result["trend"] = None
        result["warnings"].append("trend_unavailable")
    return result


class ViewerRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=10)


class ViewerResponse(BaseModel):
    symbol: str | None = None
    watching: bool
    poll_seconds: float | None = None


def get_live_service(request: Request):
    service = getattr(request.app.state, "live", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Tự cập nhật giá đang tắt; API vẫn đọc dữ liệu đã lưu.")
    return service


@router.put("/live/viewers/{viewer_id}", response_model=ViewerResponse)
def watch_price(
    viewer_id: UUID,
    body: ViewerRequest,
    principal: Principal = Depends(current_principal),
    service=Depends(get_live_service),
):
    scoped_id = f"{principal.user_id}:{viewer_id}"
    try:
        symbol = stock_symbol(body.symbol.upper())
        service.watch(scoped_id, symbol)
        return {"symbol": symbol, "watching": True, "poll_seconds": service.poll_seconds}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except OverflowError:
        raise HTTPException(status_code=429, detail="Đã đạt giới hạn mã hoặc người xem.", headers={"Retry-After": "20"}) from None


@router.delete("/live/viewers/{viewer_id}", response_model=ViewerResponse)
def unwatch_price(
    viewer_id: UUID,
    principal: Principal = Depends(current_principal),
    service=Depends(get_live_service),
):
    service.unwatch(f"{principal.user_id}:{viewer_id}", fallback_unowned_id=str(viewer_id))
    return {"watching": False}


@router.post("/stocks/{symbol}/refresh", dependencies=[Depends(require_roles(*WRITE_ROLES))])
def refresh_price(symbol: str, service=Depends(get_live_service)) -> dict:
    try:
        return service.refresh(stock_symbol(symbol.upper()))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except BusyError as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": str(exc.wait_seconds)}) from None
    except (RuntimeError, OSError):
        raise HTTPException(status_code=503, detail="Nguồn chưa trả giá hợp lệ; giữ biểu đồ gần nhất và thử lại sau.") from None


@router.get("/live/status")
def live_status(request: Request, service=Depends(get_live_service)) -> dict:
    # Daily-activity persistence health sits beside collector health; messages carry no credentials.
    return {**service.status(), "activity_persistence": getattr(request.app.state, "activity_persistence", None),
            "daily_refresh": getattr(request.app.state, "daily_refresh", None),
            "financial_refresh": getattr(request.app.state, "financial_refresh", None)}


@router.get("/stocks/{symbol}/history")
@router.post("/stocks/{symbol}/history", dependencies=[Depends(require_roles(*WRITE_ROLES))])
def load_stock_history(symbol: str, service=Depends(get_live_service)) -> dict:
    try:
        return service.stock_history(stock_symbol(symbol.upper()))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except BusyError as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": str(exc.wait_seconds)}) from None
    except (RuntimeError, OSError):
        raise HTTPException(status_code=503, detail="Chưa tải được lịch sử cổ phiếu; giữ biểu đồ đã có.") from None


@router.post("/companies/{symbol}/news/refresh", dependencies=[Depends(require_roles(*WRITE_ROLES))])
def refresh_company_news(symbol: str, request: Request) -> dict:
    service = getattr(request.app.state, "news", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Bộ lấy tin chưa chạy.")
    try:
        return service.refresh(stock_symbol(symbol.upper()))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except BusyError as exc:
        raise HTTPException(status_code=429, detail="Đang chờ lấy tin; vui lòng thử lại sau.", headers={"Retry-After": str(exc.wait_seconds)}) from None


@router.get("/indices/{symbol}/ohlcv")
def get_index_history(symbol: str, request: Request, cached: bool=False,
                      repository: FileMarketDataRepository=Depends(get_market_data_repository)) -> dict:
    try:
        service=getattr(request.app.state,'live',None)
        if cached:
            if service is not None:return service.saved_index_history(symbol.upper())
            return {**repository.read_index_history(symbol.upper()),'refresh':{'needed':True,'stale':True}}
        if service is None:raise HTTPException(503,detail='Tự cập nhật giá đang tắt; vẫn có thể xem bản đã lưu.')
        try:
            return service.index_history(symbol.upper())
        except (RuntimeError, OSError):
            if getattr(request.app.state, "entrade_supplement", False):
                from ...market_data.entrade_daily import fetch_index_daily_bars
                fallback_idx = fetch_index_daily_bars(symbol.upper(), root=getattr(repository, "root", None))
                if fallback_idx is not None:
                    return fallback_idx
            raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except BusyError as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": str(exc.wait_seconds)}) from None
    except (RuntimeError, OSError):
        raise HTTPException(status_code=503, detail="Chưa lấy được dữ liệu chỉ số; vui lòng thử lại sau.") from None


def get_db_news():
    from ...market_data.db_news import recent_db_news
    return lambda limit: recent_db_news(get_pool(), limit)


@router.get("/news")
async def get_market_news(request: Request, limit: int = Query(10, ge=1, le=50),
                          repository: FileMarketDataRepository = Depends(get_market_data_repository),
                          db_news=Depends(get_db_news)) -> dict:
    from starlette.concurrency import run_in_threadpool
    from ...market_data.admin_news import merge_by_date, published_admin_news
    try:
        result=await run_in_threadpool(repository.get_news, None, limit)
        root=getattr(request.app.state,'admin_news_queue_root',None)
        if not result.get('articles') and root:
            result={**result,'articles':await run_in_threadpool(published_admin_news, root, limit)}
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=503, detail="Không đọc được tin thị trường đã lưu.") from exc
    if not result.get('articles'):
        # A machine without a local news feed still shows the news already ingested into the database.
        try:
            result={**result,'articles':await db_news(limit)}
        except (RuntimeError, OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError):
            pass  # no database: keep the honest empty list rather than failing the whole panel
    return result


@router.get("/companies/{symbol}/news")
async def get_news(
    symbol: str,
    request: Request,
    limit: int = Query(10, ge=1, le=50),
    repository: FileMarketDataRepository = Depends(get_market_data_repository),
) -> dict:
    from starlette.concurrency import run_in_threadpool
    from ...market_data.admin_news import merge_by_date, published_admin_news
    from ...market_data.db_news import company_db_news
    code = normalize_symbol(symbol)
    try:
        result = await run_in_threadpool(repository.get_news, code, limit)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=503, detail="Không đọc được tin FireAnt đã lưu.") from exc
    articles = result.get('articles', [])
    root = getattr(request.app.state, 'admin_news_queue_root', None)
    if root:
        try:
            indexed = await run_in_threadpool(published_admin_news, root, limit, code)
            articles = merge_by_date(articles, indexed)
        except Exception:  # the locally saved news stays available without the admin store
            logging.getLogger('uvicorn.error').warning('company_admin_news_unavailable')
    try:
        db_items = await company_db_news(get_pool(), code, limit)
        if db_items:
            articles = merge_by_date(articles, db_items)
    except (RuntimeError, OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError):
        pass
    return {**result, 'articles': articles[:limit]}
