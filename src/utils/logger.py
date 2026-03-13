"""
Bot Logger — Phase 6
Persists all AI decisions and trade events to a local SQLite database.
Wraps loguru for console/file output and SQLAlchemy for structured storage.

Database: data/trades.db (SQLite, auto-created on first run)
Tables:
  decision_log — every evaluate() call including HOLDs
  trade_log    — every order open/close with P&L on close
"""

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from loguru import logger
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    String,
    create_engine,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Session


# ────────────────────────────────────────────────────────────────────────────
#  Schema
# ────────────────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


class DecisionLog(Base):
    """One row per AIDecisionEngine.evaluate() call (including HOLDs)."""
    __tablename__ = "decision_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, nullable=False)
    symbol = Column(String(10), nullable=False)
    direction = Column(String(4), nullable=False)   # BUY | SELL | HOLD
    confidence = Column(Float, nullable=False)
    rationale = Column(String(2000), nullable=False)
    used_claude = Column(Boolean, nullable=False, default=False)
    executed = Column(Boolean, nullable=False, default=False)  # updated after execution


class TradeLog(Base):
    """One row per trade (updated at close with exit_price and pnl)."""
    __tablename__ = "trade_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    opened_at = Column(DateTime, nullable=False)
    closed_at = Column(DateTime, nullable=True)
    symbol = Column(String(10), nullable=False)
    direction = Column(String(4), nullable=False)   # BUY | SELL
    confidence = Column(Float, nullable=False)
    qty = Column(Integer, nullable=False)
    entry_price = Column(Float, nullable=True)
    exit_price = Column(Float, nullable=True)
    stop_price = Column(Float, nullable=True)
    pnl = Column(Float, nullable=True)              # realised P&L in dollars
    rationale = Column(String(2000), nullable=False)
    order_id = Column(String(64), nullable=True)


# ────────────────────────────────────────────────────────────────────────────
#  Logger class
# ────────────────────────────────────────────────────────────────────────────

class BotLogger:
    """
    Central logging hub.

    Usage:
        bot_logger = BotLogger()
        bot_logger.log_decision(result, executed=True)
        trade_id = bot_logger.log_trade_open(symbol, direction, confidence, qty,
                                              entry_price, stop_price, rationale, order_id)
        bot_logger.log_trade_close(trade_id, exit_price, pnl)
    """

    def __init__(self, db_path: str = "data/trades.db"):
        # Ensure the data directory exists
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        self.engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)

        logger.info(f"BotLogger: database ready at {db_path}")

    # ── Decision logging ─────────────────────────────────────────────────────

    def log_decision(self, result, executed: bool = False) -> int:
        """
        Persist an AIDecisionEngine DecisionResult.
        Returns the new row id.

        Args:
            result    — DecisionResult dataclass from ai_engine.py
            executed  — True if the trade was actually submitted
        """
        row = DecisionLog(
            timestamp=datetime.now(timezone.utc),
            symbol=result.symbol,
            direction=result.direction,
            confidence=result.confidence,
            rationale=result.rationale,
            used_claude=result.used_claude,
            executed=executed,
        )
        with Session(self.engine) as session:
            session.add(row)
            session.commit()
            row_id = row.id

        logger.debug(f"DecisionLog #{row_id}: {result.symbol} {result.direction} {result.confidence:.1f}%")
        return row_id

    def mark_decision_executed(self, decision_id: int) -> None:
        """Flip executed=True after a successful order placement."""
        with Session(self.engine) as session:
            row = session.get(DecisionLog, decision_id)
            if row:
                row.executed = True
                session.commit()

    # ── Trade logging ────────────────────────────────────────────────────────

    def log_trade_open(
        self,
        symbol: str,
        direction: str,
        confidence: float,
        qty: int,
        entry_price: Optional[float],
        stop_price: Optional[float],
        rationale: str,
        order_id: Optional[str] = None,
    ) -> int:
        """
        Record a new trade at open. Returns the trade_log row id
        (used later to record the close).
        """
        row = TradeLog(
            opened_at=datetime.now(timezone.utc),
            symbol=symbol,
            direction=direction,
            confidence=confidence,
            qty=qty,
            entry_price=entry_price,
            stop_price=stop_price,
            rationale=rationale,
            order_id=order_id,
        )
        with Session(self.engine) as session:
            session.add(row)
            session.commit()
            row_id = row.id

        logger.info(
            f"TradeLog #{row_id} OPEN: {direction} {qty}x {symbol} "
            f"@ ${entry_price or '?':.2f}"
        )
        return row_id

    def log_trade_close(
        self,
        trade_id: int,
        exit_price: float,
        pnl: float,
    ) -> None:
        """Update an existing trade row with close price and realised P&L."""
        with Session(self.engine) as session:
            row = session.get(TradeLog, trade_id)
            if not row:
                logger.warning(f"TradeLog #{trade_id} not found — cannot record close")
                return
            row.closed_at = datetime.now(timezone.utc)
            row.exit_price = exit_price
            row.pnl = pnl
            session.commit()

        logger.info(
            f"TradeLog #{trade_id} CLOSE: exit=${exit_price:.2f} | P&L=${pnl:+.2f}"
        )

    # ── Query helpers (used by dashboard) ────────────────────────────────────

    def recent_decisions(self, limit: int = 20) -> List[dict]:
        """Return the most recent AI decisions as plain dicts."""
        with Session(self.engine) as session:
            rows = (
                session.query(DecisionLog)
                .order_by(DecisionLog.timestamp.desc())
                .limit(limit)
                .all()
            )
            return [_decision_to_dict(r) for r in rows]

    def recent_trades(self, limit: int = 50) -> List[dict]:
        """Return the most recent trades as plain dicts."""
        with Session(self.engine) as session:
            rows = (
                session.query(TradeLog)
                .order_by(TradeLog.opened_at.desc())
                .limit(limit)
                .all()
            )
            return [_trade_to_dict(r) for r in rows]

    def open_trades(self) -> List[dict]:
        """Return trades that have not been closed yet."""
        with Session(self.engine) as session:
            rows = (
                session.query(TradeLog)
                .filter(TradeLog.closed_at.is_(None))
                .all()
            )
            return [_trade_to_dict(r) for r in rows]

    def trade_stats(self) -> dict:
        """High-level win/loss stats for the dashboard."""
        with Session(self.engine) as session:
            closed = (
                session.query(TradeLog)
                .filter(TradeLog.pnl.isnot(None))
                .all()
            )
        if not closed:
            return {"total_trades": 0, "wins": 0, "losses": 0, "win_rate": 0.0, "total_pnl": 0.0}

        wins = [t for t in closed if t.pnl > 0]
        losses = [t for t in closed if t.pnl <= 0]
        total_pnl = sum(t.pnl for t in closed)
        return {
            "total_trades": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / len(closed) * 100, 1),
            "total_pnl": round(total_pnl, 2),
        }


# ────────────────────────────────────────────────────────────────────────────
#  Serialisation helpers
# ────────────────────────────────────────────────────────────────────────────

def _decision_to_dict(row: DecisionLog) -> dict:
    return {
        "id": row.id,
        "timestamp": row.timestamp.isoformat() if row.timestamp else None,
        "symbol": row.symbol,
        "direction": row.direction,
        "confidence": row.confidence,
        "rationale": row.rationale,
        "used_claude": row.used_claude,
        "executed": row.executed,
    }


def _trade_to_dict(row: TradeLog) -> dict:
    return {
        "id": row.id,
        "opened_at": row.opened_at.isoformat() if row.opened_at else None,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        "symbol": row.symbol,
        "direction": row.direction,
        "confidence": row.confidence,
        "qty": row.qty,
        "entry_price": row.entry_price,
        "exit_price": row.exit_price,
        "stop_price": row.stop_price,
        "pnl": row.pnl,
        "rationale": row.rationale,
        "order_id": row.order_id,
    }
