"""FastAPI read-only dashboard for the rebalance monitor."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from loguru import logger

from rebalance import __version__
from rebalance.logging_setup import setup_logging
from rebalance.web.service import load_snapshot, refresh_snapshot

STOCKHOLM = ZoneInfo("Europe/Stockholm")
_BASE_DIR = Path(__file__).parent
_TEMPLATES_DIR = _BASE_DIR / "templates"
_STATIC_DIR = _BASE_DIR / "static"

templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))


def _fmt_num(value: Any, digits: int = 0) -> str:
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _fmt_pct(value: Any, digits: int = 2) -> str:
    try:
        return f"{float(value):.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def _band_position_pct(
    current: float, target: float, lower: float, upper: float
) -> float:
    if current >= target:
        span = upper - target
        if span <= 1e-9:
            return 0.0
        return (current - target) / span * 100.0
    span = target - lower
    if span <= 1e-9:
        return 0.0
    return (current - target) / span * 100.0


def _band_width_pct(current: float, target: float, lower: float, upper: float) -> float:
    position = _band_position_pct(current, target, lower, upper)
    return max(0.0, min(50.0, abs(position) * 0.5))


templates.env.filters["num"] = _fmt_num
templates.env.filters["pct"] = _fmt_pct
globals_map = cast(Any, templates.env.globals)
globals_map["band_position_pct"] = _band_position_pct
globals_map["band_width_pct"] = _band_width_pct


def _portfolio_path() -> str:
    return (os.environ.get("REBALANCE_PORTFOLIO") or "/config/portfolio.json").strip()


def _refresh_minutes() -> int:
    raw = (os.environ.get("REBALANCE_REFRESH_MINUTES") or "15").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 15


def _market_open(now: datetime) -> bool:
    return now.weekday() < 5 and 9 <= now.hour < 17


async def _refresh_loop(app: FastAPI) -> None:
    lock: asyncio.Lock = app.state.refresh_lock
    portfolio_path = _portfolio_path()
    interval = _refresh_minutes() * 60
    first = True
    while True:
        try:
            now = datetime.now(STOCKHOLM)
            snapshot = load_snapshot()
            should_refresh = _market_open(now)
            if first and snapshot is None:
                should_refresh = True
            if snapshot is not None and snapshot.get("version") != __version__:
                should_refresh = True
            if should_refresh:
                async with lock:
                    await asyncio.to_thread(
                        refresh_snapshot,
                        portfolio_path,
                        send_notifications=True,
                        include_timing=os.environ.get("REBALANCE_TIMING_ENABLED", "1")
                        not in {"0", "false", "False", ""},
                    )
                logger.info("Web snapshot refreshed")
            first = False
        except Exception as exc:  # noqa: BLE001
            logger.warning("Web refresh loop failed: {}", exc)
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.refresh_lock = asyncio.Lock()
    refresh_disabled = os.environ.get("REBALANCE_WEB_DISABLE_REFRESH", "0") not in {
        "0",
        "false",
        "False",
        "",
    }
    task = None
    if not refresh_disabled:
        task = asyncio.create_task(_refresh_loop(app))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Rebalance", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


def _context(request: Request, page: str) -> dict[str, Any]:
    snapshot = load_snapshot()
    generated = None
    if snapshot and snapshot.get("generated_at"):
        try:
            generated = datetime.fromisoformat(snapshot["generated_at"]).astimezone(
                STOCKHOLM
            )
        except ValueError:
            generated = None
    return {
        "request": request,
        "page": page,
        "snapshot": snapshot,
        "generated_at": generated,
        "refresh_minutes": _refresh_minutes(),
    }


def _render(request: Request, template: str, page: str) -> HTMLResponse:
    return templates.TemplateResponse(request, template, _context(request, page))


@app.get("/", response_class=HTMLResponse)
async def overview(request: Request):
    return _render(request, "overview.html", "overview")


@app.get("/holdings", response_class=HTMLResponse)
async def holdings(request: Request):
    return _render(request, "holdings.html", "holdings")


@app.get("/leverage", response_class=HTMLResponse)
async def leverage(request: Request):
    return _render(request, "leverage.html", "leverage")


@app.get("/timing", response_class=HTMLResponse)
async def timing(request: Request):
    return _render(request, "timing.html", "timing")


@app.get("/rebalance", response_class=HTMLResponse)
async def rebalance(request: Request):
    return _render(request, "rebalance.html", "rebalance")


@app.get("/diagnostics", response_class=HTMLResponse)
async def diagnostics(request: Request):
    return _render(request, "diagnostics.html", "diagnostics")


@app.get("/api/snapshot")
async def api_snapshot():
    snapshot = load_snapshot()
    if snapshot is None:
        return JSONResponse({"error": "snapshot not ready"}, status_code=503)
    return JSONResponse(snapshot)


@app.post("/api/refresh")
async def api_refresh():
    async with app.state.refresh_lock:
        snapshot = await asyncio.to_thread(
            refresh_snapshot,
            _portfolio_path(),
            send_notifications=True,
            include_timing=os.environ.get("REBALANCE_TIMING_ENABLED", "1")
            not in {"0", "false", "False", ""},
        )
    return JSONResponse(snapshot)


@app.get("/healthz", response_class=PlainTextResponse)
async def healthz():
    return "ok"


def main() -> None:
    setup_logging()
    host = (os.environ.get("REBALANCE_WEB_HOST") or "0.0.0.0").strip()
    port = int((os.environ.get("REBALANCE_WEB_PORT") or "8080").strip())
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
