"""
Risk Manager — Phase 5
Validates trade proposals and computes position sizes before any order is placed.
All sizing rules come from config.yaml — no magic numbers in this file.
"""

from typing import Optional, Tuple
from loguru import logger

from src.trading.portfolio import Portfolio


class RiskManager:
    """
    Gate between the AI decision engine and the trade executor.
    Enforces:
      - Daily loss cap (halt all trading)
      - Max open positions
      - No duplicate position in the same asset
      - Confidence-based position sizing (10% or 25% of portfolio)
      - Stop-loss price computation
    """

    def __init__(self, config: dict, portfolio: Portfolio):
        self.portfolio = portfolio

        risk = config["risk"]
        self.max_daily_loss_pct: float = risk["max_daily_loss_pct"]
        self.stop_loss_pct: float = risk["stop_loss_pct"]
        self.max_open_positions: int = risk["max_open_positions"]

        sizing = risk["position_sizing"]
        self.low_conf_min: int = sizing["low_confidence"]["min_confidence"]
        self.low_conf_max: int = sizing["low_confidence"]["max_confidence"]
        self.low_conf_pct: float = sizing["low_confidence"]["portfolio_pct"]
        self.high_conf_min: int = sizing["high_confidence"]["min_confidence"]
        self.high_conf_pct: float = sizing["high_confidence"]["portfolio_pct"]

    # ── Public interface ─────────────────────────────────────────────────────

    def approve_trade(
        self,
        symbol: str,
        direction: str,
        confidence: float,
        current_price: float,
    ) -> Tuple[bool, Optional[float], Optional[float], str]:
        """
        Validate a proposed trade and return sizing info.

        Returns:
            (approved, qty, stop_price, reason)
            approved   — False means the trade is blocked
            qty        — whole number of shares to trade (None if blocked)
            stop_price — stop-loss trigger price (None if blocked)
            reason     — human-readable explanation
        """
        # 1. Daily loss cap
        if self.portfolio.is_daily_loss_cap_breached(self.max_daily_loss_pct):
            return False, None, None, (
                f"Daily loss cap breached ({self.portfolio.daily_pnl_pct():.2f}% today). "
                "Trading halted for the day."
            )

        # 2. Already have a position in this asset
        if direction == "BUY" and self.portfolio.has_position(symbol):
            return False, None, None, (
                f"Already holding {symbol}. Will not open a duplicate position."
            )

        # 3. Max open positions
        if direction == "BUY" and len(self.portfolio.positions) >= self.max_open_positions:
            return False, None, None, (
                f"Max open positions ({self.max_open_positions}) already reached."
            )

        # 4. SELL — must actually hold the asset
        if direction == "SELL" and not self.portfolio.has_position(symbol):
            return False, None, None, (
                f"No open position in {symbol} to sell."
            )

        # 5. Position sizing
        position_dollars = self._position_size_dollars(confidence)
        if position_dollars <= 0:
            return False, None, None, (
                f"Confidence {confidence:.1f}% is below minimum sizing threshold "
                f"({self.low_conf_min}%). No size allocated."
            )

        if position_dollars > self.portfolio.cash:
            return False, None, None, (
                f"Insufficient cash (${self.portfolio.cash:,.2f}) for "
                f"${position_dollars:,.2f} position."
            )

        if self._is_crypto(symbol):
            qty = round(position_dollars / current_price, 6)
            qty = max(0.0001, qty)   # Alpaca crypto minimum order size
        else:
            qty = max(1, int(position_dollars / current_price))
        stop_price = round(current_price * (1 - self.stop_loss_pct / 100), 2)

        reason = (
            f"Approved: {direction} {qty} shares of {symbol} @ ~${current_price:.2f} "
            f"(${qty * current_price:,.2f} = {self._portfolio_pct(confidence):.0f}% of portfolio). "
            f"Stop-loss: ${stop_price:.2f} ({self.stop_loss_pct}% below entry)."
        )
        logger.info(f"RiskManager: {reason}")
        return True, qty, stop_price, reason

    def stop_loss_hit(self, symbol: str, current_price: float) -> bool:
        """
        Returns True if current_price has fallen to or below the 2%-below-entry
        stop-loss trigger for an open long position.
        """
        position = self.portfolio.get_position(symbol)
        if not position:
            return False
        entry = position["avg_entry_price"]
        stop = entry * (1 - self.stop_loss_pct / 100)
        if current_price <= stop:
            logger.warning(
                f"Stop-loss triggered for {symbol}: "
                f"current ${current_price:.2f} ≤ stop ${stop:.2f} "
                f"(entry ${entry:.2f} - {self.stop_loss_pct}%)"
            )
            return True
        return False

    # ── Internal helpers ─────────────────────────────────────────────────────

    @staticmethod
    def _is_crypto(symbol: str) -> bool:
        return "/" in symbol

    def _portfolio_pct(self, confidence: float) -> float:
        """Map confidence → % of portfolio to allocate."""
        if confidence >= self.high_conf_min:
            return self.high_conf_pct
        if confidence >= self.low_conf_min:
            return self.low_conf_pct
        return 0.0

    def _position_size_dollars(self, confidence: float) -> float:
        pct = self._portfolio_pct(confidence)
        if pct <= 0:
            return 0.0
        return self.portfolio.portfolio_value * (pct / 100)
