"""
Dashboard — Phase 7
FastAPI backend serving live bot data to the React SPA.

Endpoints:
  GET /portfolio   — current Alpaca account snapshot
  GET /trades      — recent trade history with P&L
  GET /decisions   — recent AI decisions feed
  GET /sentiment   — current per-asset sentiment scores
  GET /signals     — current per-asset TA signals per timeframe
  GET /stats       — win/loss statistics
  WS  /ws          — push full snapshot every 30 s

The main bot loop calls update_state() to push fresh sentiment + signal data.
REST endpoints and WebSocket reads come directly from the DB or Alpaca.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

import uvicorn
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger


# ─────────────────────────────────────────────────────────────────────────────
#  Shared live state (updated by the main bot loop via update_state())
# ─────────────────────────────────────────────────────────────────────────────

class _BotState:
    sentiment: Dict[str, Any] = {}
    signals: Dict[str, Any] = {}


_state = _BotState()


def update_state(
    sentiment: Optional[Dict[str, Any]] = None,
    signals: Optional[Dict[str, Any]] = None,
) -> None:
    """Called by the main bot loop to push fresh data into the dashboard."""
    if sentiment is not None:
        _state.sentiment = sentiment
    if signals is not None:
        _state.signals = signals


# ─────────────────────────────────────────────────────────────────────────────
#  WebSocket connection manager
# ─────────────────────────────────────────────────────────────────────────────

class ConnectionManager:
    def __init__(self):
        self._active: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._active.append(ws)
        logger.info(f"Dashboard WS: client connected ({len(self._active)} total)")

    def disconnect(self, ws: WebSocket) -> None:
        self._active = [c for c in self._active if c is not ws]
        logger.info(f"Dashboard WS: client disconnected ({len(self._active)} total)")

    async def broadcast(self, payload: dict) -> None:
        dead = []
        for ws in list(self._active):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    def has_clients(self) -> bool:
        return bool(self._active)


_manager = ConnectionManager()


# ─────────────────────────────────────────────────────────────────────────────
#  Background push loop
# ─────────────────────────────────────────────────────────────────────────────

async def _build_snapshot(app: FastAPI) -> dict:
    """Build a full state snapshot for WebSocket clients."""
    portfolio_dict = {}
    try:
        app.state.portfolio.refresh()
        portfolio_dict = app.state.portfolio.to_dict()
    except Exception as e:
        logger.warning(f"Dashboard: portfolio refresh failed — {e}")

    return {
        "type": "snapshot",
        "portfolio": portfolio_dict,
        "trades": app.state.bot_logger.recent_trades(50),
        "decisions": app.state.bot_logger.recent_decisions(20),
        "sentiment": _state.sentiment,
        "signals": _state.signals,
        "stats": app.state.bot_logger.trade_stats(),
    }


async def _push_loop(app: FastAPI, interval: int) -> None:
    while True:
        await asyncio.sleep(interval)
        if not _manager.has_clients():
            continue
        try:
            snapshot = await _build_snapshot(app)
            await _manager.broadcast(snapshot)
        except Exception as e:
            logger.warning(f"Dashboard push error: {e}")


# ─────────────────────────────────────────────────────────────────────────────
#  App + lifespan
# ─────────────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    from dotenv import load_dotenv
    load_dotenv()

    from src.utils.logger import BotLogger
    from src.trading.portfolio import Portfolio

    app.state.bot_logger = BotLogger()
    app.state.portfolio = Portfolio()

    interval = int(os.getenv("DASH_REFRESH_SECONDS", "30"))
    task = asyncio.create_task(_push_loop(app, interval))
    logger.info(f"Dashboard: started (push interval={interval}s)")
    yield
    task.cancel()
    logger.info("Dashboard: shutdown")


app = FastAPI(title="AI Trade Beta Dashboard", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve static assets (JS, CSS, etc.) from frontend/static if present
_frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
_static_dir = os.path.join(_frontend_dir, "static")
if os.path.isdir(_static_dir):
    app.mount("/static", StaticFiles(directory=_static_dir), name="static")


# ─────────────────────────────────────────────────────────────────────────────
#  REST endpoints
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/portfolio")
def get_portfolio(request: Request):
    try:
        request.app.state.portfolio.refresh()
        return request.app.state.portfolio.to_dict()
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=503)


@app.get("/trades")
def get_trades(request: Request, limit: int = 50):
    bl = request.app.state.bot_logger
    return {
        "trades": bl.recent_trades(limit),
        "open_trades": bl.open_trades(),
        "stats": bl.trade_stats(),
    }


@app.get("/decisions")
def get_decisions(request: Request, limit: int = 20):
    return {"decisions": request.app.state.bot_logger.recent_decisions(limit)}


@app.get("/sentiment")
def get_sentiment():
    return {"sentiment": _state.sentiment}


@app.get("/signals")
def get_signals():
    return {"signals": _state.signals}


@app.get("/stats")
def get_stats(request: Request):
    return request.app.state.bot_logger.trade_stats()


# ─────────────────────────────────────────────────────────────────────────────
#  WebSocket
# ─────────────────────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await _manager.connect(websocket)

    # Send immediate snapshot on connect
    try:
        snapshot = await _build_snapshot(websocket.app)
        await websocket.send_json(snapshot)
    except Exception as e:
        logger.warning(f"Dashboard WS: initial snapshot failed — {e}")

    try:
        while True:
            # Keep alive; updates are pushed by _push_loop
            await websocket.receive_text()
    except WebSocketDisconnect:
        _manager.disconnect(websocket)


# ─────────────────────────────────────────────────────────────────────────────
#  SPA catch-all (must be last)
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/")
@app.get("/{full_path:path}")
def serve_spa(full_path: str = ""):
    if full_path.startswith("api/"):
        return JSONResponse({"error": "not found"}, status_code=404)
    index = os.path.join(_frontend_dir, "index.html")
    if os.path.exists(index):
        return FileResponse(index)
    return JSONResponse(
        {"message": "Dashboard API running. Place index.html in src/dashboard/frontend/"},
        status_code=200,
    )


# ─────────────────────────────────────────────────────────────────────────────
#  Standalone runner
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run(
        "src.dashboard.app:app",
        host="0.0.0.0",
        port=8000,
        reload=False,
        log_level="info",
    )
