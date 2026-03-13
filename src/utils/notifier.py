"""
Notifier — Phase 8
Telegram alerts via python-telegram-bot.

Triggers:
  - trade_opened   — fired right after an order is placed
  - trade_closed   — fired after a position is closed with P&L
  - daily_loss_cap — fired when the portfolio hits the 5% intraday drawdown limit
  - eod_summary    — fired at end of trading day with win/loss stats

Credentials (from .env):
  TELEGRAM_BOT_TOKEN — bot token from @BotFather
  TELEGRAM_CHAT_ID   — numeric chat ID to receive alerts
"""

import os
from typing import Optional

from loguru import logger
from telegram import Bot
from telegram.error import TelegramError


class Notifier:
    """
    Thin async wrapper around python-telegram-bot for trade alerts.

    Usage:
        notifier = Notifier()
        await notifier.trade_opened("GLD", "BUY", 82.5, 3, 185.40, "Breakout above resistance")
        await notifier.trade_closed("GLD", "BUY", 185.40, 187.20, 5.40)
        await notifier.daily_loss_cap(portfolio_value=9450.0, loss_pct=5.3)
        await notifier.eod_summary(total=12, wins=7, losses=5, win_rate=58.3, total_pnl=124.50)
    """

    def __init__(
        self,
        token: Optional[str] = None,
        chat_id: Optional[str] = None,
    ):
        self._token = token or os.getenv("TELEGRAM_BOT_TOKEN", "")
        self._chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID", "")

        if not self._token or not self._chat_id:
            logger.warning(
                "Notifier: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing — "
                "alerts will be silently skipped."
            )
            self._enabled = False
        else:
            self._bot = Bot(token=self._token)
            self._enabled = True
            logger.info(f"Notifier: ready (chat_id={self._chat_id})")

    # ── Internal send helper ──────────────────────────────────────────────────

    async def _send(self, text: str) -> None:
        """Send a Markdown message; silently skip if not configured."""
        if not self._enabled:
            return
        try:
            await self._bot.send_message(
                chat_id=self._chat_id,
                text=text,
                parse_mode="Markdown",
            )
        except TelegramError as e:
            logger.warning(f"Notifier: send failed — {e}")

    # ── Public alert methods ──────────────────────────────────────────────────

    async def trade_opened(
        self,
        symbol: str,
        direction: str,
        confidence: float,
        qty: int,
        entry_price: Optional[float],
        rationale: str,
    ) -> None:
        """Alert fired when a new position is opened."""
        direction_icon = "🟢" if direction == "BUY" else "🔴"
        price_str = f"${entry_price:.2f}" if entry_price else "market"
        text = (
            f"{direction_icon} *TRADE OPENED*\n"
            f"Asset: `{symbol}`  |  {direction}  |  {qty} shares\n"
            f"Entry: {price_str}  |  Confidence: {confidence:.0f}%\n"
            f"_{rationale}_"
        )
        logger.info(f"Notifier: trade_opened {direction} {qty}x {symbol}")
        await self._send(text)

    async def trade_closed(
        self,
        symbol: str,
        direction: str,
        entry_price: Optional[float],
        exit_price: float,
        pnl: float,
    ) -> None:
        """Alert fired when a position is closed with realised P&L."""
        pnl_icon = "✅" if pnl > 0 else "❌"
        entry_str = f"${entry_price:.2f}" if entry_price else "?"
        text = (
            f"{pnl_icon} *TRADE CLOSED*\n"
            f"Asset: `{symbol}`  |  {direction}\n"
            f"Entry: {entry_str}  →  Exit: ${exit_price:.2f}\n"
            f"P&L: *{pnl:+.2f} USD*"
        )
        logger.info(f"Notifier: trade_closed {symbol} P&L={pnl:+.2f}")
        await self._send(text)

    async def daily_loss_cap(
        self,
        portfolio_value: float,
        loss_pct: float,
    ) -> None:
        """Alert fired when the daily loss cap (5%) is breached — trading halted."""
        text = (
            f"🚨 *DAILY LOSS CAP HIT — TRADING HALTED*\n"
            f"Portfolio: ${portfolio_value:,.2f}\n"
            f"Intraday drawdown: *{loss_pct:.1f}%*\n"
            f"_No further trades until tomorrow._"
        )
        logger.warning(f"Notifier: daily_loss_cap hit at {loss_pct:.1f}%")
        await self._send(text)

    async def eod_summary(
        self,
        total: int,
        wins: int,
        losses: int,
        win_rate: float,
        total_pnl: float,
    ) -> None:
        """End-of-day summary alert with win/loss stats."""
        pnl_icon = "📈" if total_pnl >= 0 else "📉"
        text = (
            f"{pnl_icon} *END-OF-DAY SUMMARY*\n"
            f"Trades: {total}  |  Wins: {wins}  |  Losses: {losses}\n"
            f"Win rate: *{win_rate:.1f}%*\n"
            f"Net P&L: *{total_pnl:+.2f} USD*"
        )
        logger.info(f"Notifier: eod_summary pnl={total_pnl:+.2f}")
        await self._send(text)
