"""
AI Trade Beta — Main Entry Point

Scheduler jobs:
  • Every 3 min  → fetch Alpaca news → update sentiment → spike check
  • Every 5 min  → refresh candles → TA → stop-loss patrol → spike check
  • Every 15 min → fetch full news (NewsAPI + GDELT) → rebuild sentiment
  • Every 15 min → AI decision + trade execution
  • On spike     → immediate trade cycle (4-min cooldown)
  • 4:05 PM EST  → end-of-day Telegram summary
  • Always       → FastAPI dashboard served at http://localhost:8000
"""

import asyncio
from datetime import datetime, timezone
from typing import Dict, Optional

import uvicorn
import yaml
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv
from loguru import logger


# ─────────────────────────────────────────────────────────────────────────────
#  Config loader
# ─────────────────────────────────────────────────────────────────────────────

def _load_config() -> dict:
    with open("config/config.yaml") as f:
        return yaml.safe_load(f)


# ─────────────────────────────────────────────────────────────────────────────
#  Shared bot state (mutable between scheduler jobs)
# ─────────────────────────────────────────────────────────────────────────────

class _State:
    """Holds live data shared between scheduler jobs."""
    sentiment: Dict = {}            # {symbol: {news_sentiment, social_sentiment, ...}}
    signals: Dict = {}              # {symbol: ta_summary_dict}
    open_trade_ids: Dict = {}       # {symbol: trade_log row id}
    price_spike: bool = False       # Set by candle cycle; cleared after trade cycle
    sentiment_spike: bool = False   # Set by Alpaca cycle; cleared after trade cycle
    last_spike_trade_at: Optional[datetime] = None
    prev_sentiment_snapshot: Dict = {}  # {symbol: {high_impact_count, news_sentiment}}


# ─────────────────────────────────────────────────────────────────────────────
#  Scheduled jobs
# ─────────────────────────────────────────────────────────────────────────────

async def _job_alpaca_cycle(
    state: _State,
    assets: list,
    news_fetcher,
    sentiment_analyser,
    dashboard_update_state,
    trade_cycle_args: tuple,
) -> None:
    """
    Every 3 minutes: fetch Alpaca news, update sentiment, detect sentiment spikes.
    """
    logger.info("Alpaca cycle: fetching Alpaca news...")
    loop = asyncio.get_event_loop()

    try:
        news = await loop.run_in_executor(None, news_fetcher.fetch_alpaca_only, assets)
    except Exception as e:
        logger.warning(f"Alpaca cycle: fetch failed — {e}")
        return

    try:
        # Save snapshot of current sentiment for spike comparison
        state.prev_sentiment_snapshot = {
            sym: {
                "high_impact_count": state.sentiment.get(sym, {}).get("high_impact_count", 0),
                "news_sentiment": state.sentiment.get(sym, {}).get("news_sentiment", "neutral"),
            }
            for sym in assets
        }

        scored_news = sentiment_analyser.score_news(news)
        # Build sentiment using empty social (Alpaca cycle is news-only)
        new_sentiment = sentiment_analyser.build_summary(scored_news, {}, assets)

        # Merge: preserve social sentiment from full news cycle
        for sym in assets:
            if sym in new_sentiment:
                existing = state.sentiment.get(sym, {})
                new_sentiment[sym].setdefault("social_sentiment", existing.get("social_sentiment", "neutral"))
                new_sentiment[sym].setdefault("social_positive",  existing.get("social_positive", 0))
                new_sentiment[sym].setdefault("social_negative",  existing.get("social_negative", 0))

        # Spike detection
        for sym in assets:
            prev = state.prev_sentiment_snapshot.get(sym, {})
            curr = new_sentiment.get(sym, {})
            prev_impact = prev.get("high_impact_count", 0)
            curr_impact = curr.get("high_impact_count", 0)
            prev_sent   = prev.get("news_sentiment", "neutral")
            curr_sent   = curr.get("news_sentiment", "neutral")

            impact_surge = curr_impact - prev_impact >= 2
            sent_flip    = (
                prev_sent != curr_sent
                and prev_sent != "neutral"
                and curr_sent != "neutral"
            )
            if impact_surge or sent_flip:
                state.sentiment_spike = True
                logger.warning(
                    f"Sentiment spike detected for {sym} — "
                    f"impact: {prev_impact}→{curr_impact}, "
                    f"sentiment: {prev_sent}→{curr_sent} — "
                    f"flagging for immediate trade check"
                )

        state.sentiment = new_sentiment
        dashboard_update_state(sentiment=state.sentiment)
        logger.info(f"Alpaca cycle: sentiment updated for {assets}")

    except Exception as e:
        logger.warning(f"Alpaca cycle: scoring failed — {e}")
        return

    await _maybe_spike_trade(state, trade_cycle_args)


async def _job_news_cycle(
    state: _State,
    assets: list,
    news_fetcher,
    social_fetcher,
    sentiment_analyser,
    dashboard_update_state,
) -> None:
    """
    Every 15–30 minutes: fetch full news (NewsAPI + GDELT) + social,
    rebuild sentiment, reset sentiment spike flag.
    """
    logger.info("News cycle: fetching full news + social...")
    loop = asyncio.get_event_loop()

    try:
        news   = await loop.run_in_executor(None, news_fetcher.fetch_all, assets)
        social = await loop.run_in_executor(None, social_fetcher.fetch_all, assets)
    except Exception as e:
        logger.warning(f"News cycle: fetch failed — {e}")
        return

    try:
        scored_news    = sentiment_analyser.score_news(news)
        scored_social  = sentiment_analyser.score_social(social)
        state.sentiment = sentiment_analyser.build_summary(scored_news, scored_social, assets)
        state.sentiment_spike = False  # Full rebuild resets the spike flag
        dashboard_update_state(sentiment=state.sentiment)
        logger.info(f"News cycle: sentiment updated for {assets}")
    except Exception as e:
        logger.warning(f"News cycle: scoring failed — {e}")


async def _job_candle_cycle(
    state: _State,
    config: dict,
    market_data,
    ta_analyser,
    executor,
    risk_manager,
    portfolio,
    bot_logger,
    notifier,
    dashboard_update_state,
    trade_cycle_args: tuple,
) -> None:
    """
    Every 5 minutes: refresh candles, run TA, patrol stop-losses, detect price spikes.
    Does NOT call the AI engine or place trades.
    """
    loop = asyncio.get_event_loop()

    assets = config["trading"]["assets"]
    equity_assets = [a for a in assets if "/" not in a]
    crypto_assets = [a for a in assets if "/" in a]

    try:
        market_open = executor.is_market_open()
    except Exception:
        market_open = True

    if not market_open and not crypto_assets:
        logger.debug("Candle cycle: market closed, skipping")
        return

    assets_to_analyze = list(crypto_assets)
    if market_open:
        assets_to_analyze += equity_assets

    logger.info(f"Candle cycle: starting for {assets_to_analyze}...")

    # 1. Refresh market data + portfolio
    try:
        await loop.run_in_executor(None, market_data.refresh_all)
        await loop.run_in_executor(None, portfolio.refresh)
    except Exception as e:
        logger.error(f"Candle cycle: data refresh failed — {e}")
        return

    # 2. Stop-loss patrol
    for symbol in list(portfolio.positions.keys()):
        pos = portfolio.get_position(symbol)
        if not pos:
            continue
        current_price = pos.get("current_price", 0)
        if risk_manager.stop_loss_hit(symbol, current_price):
            logger.warning(f"Stop-loss hit for {symbol} — closing position")
            await _close_trade(
                symbol, portfolio, executor, bot_logger, notifier,
                state, reason="Stop-loss triggered",
            )

    # 3. TA + price spike detection
    for symbol in assets_to_analyze:
        try:
            ta_summary = ta_analyser.get_signal_summary(symbol)
            state.signals[symbol] = ta_summary

            df = market_data.get(symbol, "5Min")
            if len(df) >= 21:
                latest_close = float(df["close"].iloc[-1])
                prev_close   = float(df["close"].iloc[-2])
                pct_change   = abs((latest_close - prev_close) / prev_close) * 100
                avg_vol      = float(df["volume"].iloc[-21:-1].mean())
                latest_vol   = float(df["volume"].iloc[-1])
                if pct_change >= 1.5 or (avg_vol > 0 and latest_vol > 2 * avg_vol):
                    state.price_spike = True
                    logger.warning(
                        f"Price spike detected for {symbol} "
                        f"({pct_change:.2f}% move, vol {latest_vol:.0f} vs avg {avg_vol:.0f}) "
                        f"— flagging for immediate trade decision"
                    )
        except Exception as e:
            logger.error(f"Candle cycle: error processing {symbol} — {e}")

    dashboard_update_state(signals=state.signals)
    logger.info("Candle cycle: complete")

    await _maybe_spike_trade(state, trade_cycle_args)


async def _job_trade_cycle(
    state: _State,
    config: dict,
    market_data,
    ai_engine,
    risk_manager,
    executor,
    portfolio,
    bot_logger,
    notifier,
    dashboard_update_state,
) -> None:
    """
    Every 15 minutes (+ immediately on spike): run AI decisions and execute trades.
    Uses already-computed state.signals and state.sentiment — no new data fetching.
    """
    assets = config["trading"]["assets"]
    equity_assets = [a for a in assets if "/" not in a]
    crypto_assets = [a for a in assets if "/" in a]

    try:
        market_open = executor.is_market_open()
    except Exception:
        market_open = True

    if not market_open and not crypto_assets:
        logger.debug("Trade cycle: market closed, skipping")
        state.price_spike = False
        state.sentiment_spike = False
        return

    assets_to_analyze = list(crypto_assets)
    if market_open:
        assets_to_analyze += equity_assets

    logger.info(f"Trade cycle: starting for {assets_to_analyze}...")

    try:
        await asyncio.get_event_loop().run_in_executor(None, portfolio.refresh)
    except Exception as e:
        logger.warning(f"Trade cycle: portfolio refresh failed — {e}")
    portfolio_state = portfolio.to_dict()

    for symbol in assets_to_analyze:
        if symbol not in state.signals:
            logger.debug(f"Trade cycle: no TA signal for {symbol}, skipping")
            continue
        try:
            result = ai_engine.evaluate(
                symbol=symbol,
                ta_summary=state.signals[symbol],
                sentiment_summary=state.sentiment,
                portfolio_state=portfolio_state,
            )

            decision_id = bot_logger.log_decision(result, executed=False)

            if result.direction == "HOLD":
                continue

            current_price = _get_current_price(symbol, portfolio, market_data)
            if not current_price:
                logger.warning(f"{symbol}: cannot determine current price, skipping")
                continue

            # SELL path
            if result.direction == "SELL":
                if portfolio.has_position(symbol):
                    await _close_trade(
                        symbol, portfolio, executor, bot_logger, notifier,
                        state, reason=f"AI SELL signal ({result.confidence:.0f}%)",
                    )
                    bot_logger.mark_decision_executed(decision_id)
                else:
                    logger.debug(f"{symbol}: SELL signal but no open position")
                continue

            # BUY path
            approved, qty, stop_price, reason = risk_manager.approve_trade(
                symbol, result.direction, result.confidence, current_price
            )

            if not approved:
                logger.info(f"{symbol}: trade blocked — {reason}")
                if "Daily loss cap" in reason:
                    await notifier.daily_loss_cap(
                        portfolio_value=portfolio.portfolio_value,
                        loss_pct=abs(portfolio.daily_pnl_pct()),
                    )
                continue

            order = executor.open_position(symbol, result.direction, qty, stop_price)
            if not order:
                logger.error(f"{symbol}: order placement failed")
                continue

            trade_id = bot_logger.log_trade_open(
                symbol=symbol,
                direction=result.direction,
                confidence=result.confidence,
                qty=qty,
                entry_price=current_price,
                stop_price=stop_price,
                rationale=result.rationale,
                order_id=order.get("order_id"),
            )
            state.open_trade_ids[symbol] = trade_id
            bot_logger.mark_decision_executed(decision_id)

            await notifier.trade_opened(
                symbol=symbol,
                direction=result.direction,
                confidence=result.confidence,
                qty=qty,
                entry_price=current_price,
                rationale=result.rationale,
            )

        except Exception as e:
            logger.error(f"Trade cycle: error processing {symbol} — {e}")

    state.price_spike = False
    state.sentiment_spike = False
    logger.info("Trade cycle: complete")


async def _job_eod_summary(bot_logger, notifier) -> None:
    """Send an end-of-day summary via Telegram."""
    stats = bot_logger.trade_stats()
    await notifier.eod_summary(
        total=stats["total_trades"],
        wins=stats["wins"],
        losses=stats["losses"],
        win_rate=stats["win_rate"],
        total_pnl=stats["total_pnl"],
    )


# ─────────────────────────────────────────────────────────────────────────────
#  Spike mode — immediate trade trigger
# ─────────────────────────────────────────────────────────────────────────────

async def _maybe_spike_trade(state: _State, trade_cycle_args: tuple) -> None:
    """
    If a price or sentiment spike is flagged, immediately run the trade cycle
    (subject to a 4-minute cooldown to avoid hammering the AI during volatility).
    """
    if not (state.price_spike or state.sentiment_spike):
        return

    now = datetime.now(timezone.utc)
    cooldown_secs = 240  # 4 minutes
    last = state.last_spike_trade_at
    if last is not None and (now - last).total_seconds() < cooldown_secs:
        remaining = int(cooldown_secs - (now - last).total_seconds())
        logger.debug(f"Spike mode: cooldown active ({remaining}s remaining), skipping")
        return

    logger.warning("Spike mode: running immediate trade decision cycle")
    state.last_spike_trade_at = now
    await _job_trade_cycle(*trade_cycle_args)
    state.price_spike = False
    state.sentiment_spike = False


# ─────────────────────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────────────────────

async def _close_trade(
    symbol: str,
    portfolio,
    executor,
    bot_logger,
    notifier,
    state: _State,
    reason: str = "",
) -> None:
    """Close an open position and record P&L in the trade log."""
    pos         = portfolio.get_position(symbol)
    entry_price = pos.get("avg_entry_price") if pos else None
    direction   = pos.get("side", "long").upper() if pos else "BUY"
    exit_price  = pos.get("current_price", entry_price) if pos else entry_price
    pnl         = pos.get("unrealized_pl", 0.0) if pos else 0.0

    order = executor.close_position(symbol)
    if not order:
        return

    trade_id = state.open_trade_ids.pop(symbol, None)
    if trade_id and exit_price:
        bot_logger.log_trade_close(trade_id, exit_price, pnl)

    await notifier.trade_closed(
        symbol=symbol,
        direction=direction,
        entry_price=entry_price,
        exit_price=exit_price or 0.0,
        pnl=pnl,
    )
    logger.info(f"Closed {symbol}: exit=${exit_price} | P&L=${pnl:+.2f} | {reason}")


def _get_current_price(symbol: str, portfolio, market_data) -> Optional[float]:
    """Return the best available current price for a symbol."""
    pos = portfolio.get_position(symbol)
    if pos and pos.get("current_price"):
        return float(pos["current_price"])

    df = market_data.get(symbol, "5Min")
    if not df.empty:
        return float(df["close"].iloc[-1])

    return None


# ─────────────────────────────────────────────────────────────────────────────
#  Entry point
# ─────────────────────────────────────────────────────────────────────────────

async def main() -> None:
    load_dotenv()
    config = _load_config()

    assets      = config["trading"]["assets"]
    alpaca_secs = config["data"]["alpaca_fetch_interval_seconds"]
    candle_secs = config["data"]["candle_cycle_interval_seconds"]
    trade_secs  = config["data"]["trade_cycle_interval_seconds"]
    news_secs   = config["data"]["global_news_fetch_interval_seconds"]
    dash_host   = config["dashboard"]["host"]
    dash_port   = config["dashboard"]["port"]

    logger.info("=" * 60)
    logger.info("  AI Trade Beta — starting up")
    logger.info(f"  Assets: {assets}  |  Mode: PAPER")
    logger.info(f"  Alpaca news:    every {alpaca_secs}s (3 min)")
    logger.info(f"  Candle/TA:      every {candle_secs}s (5 min)")
    logger.info(f"  Full news:      every {news_secs}s (30 min)")
    logger.info(f"  Trade decision: every {trade_secs}s (15 min) + immediately on spike")
    logger.info(f"  Spike cooldown: 4 min")
    logger.info(f"  EOD summary:    21:05 UTC")
    logger.info("=" * 60)

    # ── Imports (deferred to avoid circular issues at module level) ───────────
    from src.data.market_data     import MarketDataFetcher
    from src.data.news_data       import NewsFetcher
    from src.data.social_data     import SocialFetcher
    from src.analysis.technical   import TechnicalAnalyser
    from src.analysis.sentiment   import SentimentAnalyser
    from src.analysis.ai_engine   import AIDecisionEngine
    from src.trading.portfolio    import Portfolio
    from src.trading.risk_manager import RiskManager
    from src.trading.executor     import TradeExecutor
    from src.utils.logger         import BotLogger
    from src.utils.notifier       import Notifier
    from src.dashboard.app        import update_state, app as dashboard_app

    # ── Initialise all components ─────────────────────────────────────────────
    market_data        = MarketDataFetcher(config)
    ta_analyser        = TechnicalAnalyser(market_data)
    news_fetcher       = NewsFetcher()
    social_fetcher     = SocialFetcher()
    sentiment_analyser = SentimentAnalyser()
    ai_engine          = AIDecisionEngine(config)
    portfolio          = Portfolio()
    risk_manager       = RiskManager(config, portfolio)
    executor           = TradeExecutor()
    bot_logger         = BotLogger()
    notifier           = Notifier()
    state              = _State()

    loop = asyncio.get_event_loop()

    # ── Startup: prime market data ────────────────────────────────────────────
    logger.info("Fetching initial market data (200 candles per asset/timeframe)...")
    await loop.run_in_executor(None, market_data.refresh_all)
    await loop.run_in_executor(None, portfolio.refresh)
    logger.info("Market data and portfolio ready")

    # ── Startup: prime news/sentiment (all sources) ───────────────────────────
    logger.info("Fetching initial news and building sentiment...")
    try:
        news_alpaca = await loop.run_in_executor(None, news_fetcher.fetch_alpaca_only, assets)
        news_full   = await loop.run_in_executor(None, news_fetcher.fetch_all, assets)
        social      = await loop.run_in_executor(None, social_fetcher.fetch_all, assets)
        combined_news = {
            "financial":   news_alpaca["financial"] + news_full["financial"],
            "geopolitical": news_full["geopolitical"],
        }
        scored_news     = sentiment_analyser.score_news(combined_news)
        scored_social   = sentiment_analyser.score_social(social)
        state.sentiment = sentiment_analyser.build_summary(scored_news, scored_social, assets)
        update_state(sentiment=state.sentiment)
        logger.info("Initial sentiment built")
    except Exception as e:
        logger.warning(f"Initial news fetch failed (will retry at next cycle): {e}")

    # ── Build shared args tuple for trade cycle (used by spike handler too) ───
    trade_cycle_args = (
        state, config, market_data, ai_engine, risk_manager,
        executor, portfolio, bot_logger, notifier, update_state,
    )

    # ── Scheduler ─────────────────────────────────────────────────────────────
    scheduler = AsyncIOScheduler()

    scheduler.add_job(
        _job_alpaca_cycle,
        trigger="interval",
        seconds=alpaca_secs,
        args=[state, assets, news_fetcher, sentiment_analyser, update_state, trade_cycle_args],
        id="alpaca",
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        _job_news_cycle,
        trigger="interval",
        seconds=news_secs,
        args=[state, assets, news_fetcher, social_fetcher, sentiment_analyser, update_state],
        id="news",
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        _job_candle_cycle,
        trigger="interval",
        seconds=candle_secs,
        args=[
            state, config, market_data, ta_analyser,
            executor, risk_manager, portfolio, bot_logger, notifier,
            update_state, trade_cycle_args,
        ],
        id="candle",
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        _job_trade_cycle,
        trigger="interval",
        seconds=trade_secs,
        args=list(trade_cycle_args),
        id="trade",
        max_instances=1,
        coalesce=True,
    )

    # EOD summary at 4:05 PM US/Eastern (21:05 UTC) — unchanged
    scheduler.add_job(
        _job_eod_summary,
        trigger="cron",
        hour=21,
        minute=5,
        timezone="UTC",
        args=[bot_logger, notifier],
        id="eod",
    )

    scheduler.start()
    logger.info(
        "Scheduler running — alpaca: 3 min | candle: 5 min | "
        "news: 30 min | trade: 15 min | EOD: 21:05 UTC"
    )

    # ── Dashboard ─────────────────────────────────────────────────────────────
    dash_cfg = uvicorn.Config(
        dashboard_app,
        host=dash_host,
        port=dash_port,
        log_level="warning",
    )
    server = uvicorn.Server(dash_cfg)

    logger.info(f"Dashboard: http://localhost:{dash_port}")
    logger.info("Bot is live. Press Ctrl+C to stop.")

    try:
        await server.serve()
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Shutdown signal received")
    finally:
        scheduler.shutdown(wait=False)
        logger.info("AI Trade Beta stopped cleanly")


if __name__ == "__main__":
    asyncio.run(main())
