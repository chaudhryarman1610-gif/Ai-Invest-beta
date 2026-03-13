"""
Trade Executor — Phase 5
Places and cancels paper trading orders via Alpaca.
All orders are bracket orders (entry + stop-loss) where possible.
"""

import os
from typing import Optional
from loguru import logger

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import (
    MarketOrderRequest,
    LimitOrderRequest,
    StopLossRequest,
)
from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass


class TradeExecutor:
    """
    Thin Alpaca order wrapper.
    open_position  → bracket market order (entry + stop-loss)
    close_position → market order to flatten the position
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
        logger.info("TradeExecutor: connected to Alpaca paper trading")

    # ── Open a new position ──────────────────────────────────────────────────

    @staticmethod
    def _is_crypto(symbol: str) -> bool:
        return "/" in symbol

    def open_position(
        self,
        symbol: str,
        direction: str,          # "BUY" or "SELL"
        qty,                     # int for equities, float for crypto
        stop_price: Optional[float] = None,
    ) -> Optional[dict]:
        """
        Place a bracket market order.
        Returns a summary dict on success, None on failure.

        Note: Alpaca bracket orders require a stop-loss; if stop_price is not
        provided we fall back to a plain market order.
        Crypto uses GTC time-in-force (markets never close); equities use DAY.
        """
        side = OrderSide.BUY if direction == "BUY" else OrderSide.SELL
        tif = TimeInForce.GTC if self._is_crypto(symbol) else TimeInForce.DAY

        try:
            if stop_price:
                # Bracket order: entry (market) + stop-loss leg
                request = MarketOrderRequest(
                    symbol=symbol,
                    qty=qty,
                    side=side,
                    time_in_force=tif,
                    order_class=OrderClass.BRACKET,
                    stop_loss=StopLossRequest(stop_price=stop_price),
                )
            else:
                # Plain market order (fallback)
                request = MarketOrderRequest(
                    symbol=symbol,
                    qty=qty,
                    side=side,
                    time_in_force=tif,
                )

            order = self.client.submit_order(request)

            summary = {
                "order_id": str(order.id),
                "symbol": symbol,
                "direction": direction,
                "qty": qty,
                "stop_price": stop_price,
                "status": order.status.value if hasattr(order.status, "value") else str(order.status),
                "type": "bracket" if stop_price else "market",
            }

            logger.info(
                f"Order placed: {direction} {qty}x {symbol} | "
                f"stop=${stop_price} | id={order.id} | status={summary['status']}"
            )
            return summary

        except Exception as e:
            logger.error(f"Failed to open {direction} position in {symbol}: {e}")
            return None

    # ── Close an existing position ───────────────────────────────────────────

    def close_position(self, symbol: str) -> Optional[dict]:
        """
        Close the full open position for a symbol using a market order.
        Returns a summary dict on success, None on failure.
        """
        try:
            # close_position submits a liquidating market order for the full qty
            order = self.client.close_position(symbol)

            summary = {
                "order_id": str(order.id),
                "symbol": symbol,
                "direction": "CLOSE",
                "status": order.status.value if hasattr(order.status, "value") else str(order.status),
            }

            logger.info(
                f"Position closed: {symbol} | id={order.id} | status={summary['status']}"
            )
            return summary

        except Exception as e:
            logger.error(f"Failed to close position in {symbol}: {e}")
            return None

    # ── Cancel all open orders for a symbol ─────────────────────────────────

    def cancel_open_orders(self, symbol: str) -> int:
        """Cancel all open orders for a symbol. Returns the count cancelled."""
        try:
            cancelled = self.client.cancel_orders_for_symbol(symbol)
            count = len(cancelled) if cancelled else 0
            if count:
                logger.info(f"Cancelled {count} open order(s) for {symbol}")
            return count
        except Exception as e:
            logger.warning(f"Could not cancel orders for {symbol}: {e}")
            return 0

    # ── Check market hours ───────────────────────────────────────────────────

    def is_market_open(self) -> bool:
        """Returns True if the US equity market is currently open."""
        try:
            clock = self.client.get_clock()
            return clock.is_open
        except Exception as e:
            logger.warning(f"Could not fetch market clock: {e}")
            return False
