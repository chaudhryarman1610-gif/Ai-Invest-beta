"""
Portfolio — Phase 5
Tracks account value, open positions, and daily P&L via Alpaca's paper account.
"""

import os
from typing import Dict, Optional
from loguru import logger

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import GetPortfolioHistoryRequest


class Portfolio:
    """
    Thin wrapper around the Alpaca paper account that gives the rest of the
    bot a simple, consistent view of portfolio state.

    Refreshed by calling refresh() at the start of each cycle.
    """

    def __init__(self):
        api_key = os.getenv("ALPACA_API_KEY")
        secret_key = os.getenv("ALPACA_SECRET_KEY")

        if not api_key or not secret_key:
            raise ValueError("ALPACA_API_KEY and ALPACA_SECRET_KEY must be set in .env")

        self.client = TradingClient(
            api_key=api_key,
            secret_key=secret_key,
            paper=True,
        )

        # Cached state — populated by refresh()
        self.portfolio_value: float = 0.0
        self.cash: float = 0.0
        self.day_open_value: float = 0.0     # Portfolio value at start of trading day
        self.positions: Dict[str, Dict] = {}  # symbol → position dict

    # ── Refresh ─────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        """Pull latest account + positions from Alpaca and update cached state."""
        try:
            account = self.client.get_account()
            self.portfolio_value = float(account.portfolio_value)
            self.cash = float(account.cash)

            # last_equity is the equity at the prior close (used as day-open baseline)
            self.day_open_value = float(account.last_equity)

        except Exception as e:
            logger.error(f"Portfolio: failed to fetch account — {e}")
            return

        try:
            raw_positions = self.client.get_all_positions()
            self.positions = {}
            for p in raw_positions:
                self.positions[p.symbol] = {
                    "symbol": p.symbol,
                    "qty": float(p.qty),
                    "side": p.side.value if hasattr(p.side, "value") else str(p.side),
                    "avg_entry_price": float(p.avg_entry_price),
                    "current_price": float(p.current_price),
                    "market_value": float(p.market_value),
                    "unrealized_pl": float(p.unrealized_pl),
                    "unrealized_plpc": float(p.unrealized_plpc),
                }
        except Exception as e:
            logger.error(f"Portfolio: failed to fetch positions — {e}")

        logger.info(
            f"Portfolio refreshed — value: ${self.portfolio_value:,.2f} | "
            f"cash: ${self.cash:,.2f} | "
            f"positions: {list(self.positions.keys()) or 'none'}"
        )

    # ── State helpers ────────────────────────────────────────────────────────

    def is_daily_loss_cap_breached(self, max_loss_pct: float) -> bool:
        """
        Returns True if today's intraday drawdown exceeds max_loss_pct.
        E.g. max_loss_pct=5.0 → halt if portfolio dropped ≥5% from open value.
        """
        if self.day_open_value <= 0:
            return False
        daily_pnl_pct = (self.portfolio_value - self.day_open_value) / self.day_open_value * 100
        if daily_pnl_pct <= -max_loss_pct:
            logger.warning(
                f"Daily loss cap breached: {daily_pnl_pct:.2f}% "
                f"(limit: -{max_loss_pct:.1f}%)"
            )
            return True
        return False

    def has_position(self, symbol: str) -> bool:
        return symbol in self.positions

    def get_position(self, symbol: str) -> Optional[Dict]:
        return self.positions.get(symbol)

    def daily_pnl(self) -> float:
        """Intraday P&L in dollars."""
        return self.portfolio_value - self.day_open_value

    def daily_pnl_pct(self) -> float:
        """Intraday P&L as a percentage."""
        if self.day_open_value <= 0:
            return 0.0
        return (self.portfolio_value - self.day_open_value) / self.day_open_value * 100

    def to_dict(self) -> Dict:
        """Serialisable snapshot — passed to AIDecisionEngine as portfolio_state."""
        return {
            "portfolio_value": self.portfolio_value,
            "cash": self.cash,
            "day_open_value": self.day_open_value,
            "daily_pnl": self.daily_pnl(),
            "daily_pnl_pct": self.daily_pnl_pct(),
            "positions": self.positions,
        }
