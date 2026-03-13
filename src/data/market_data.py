"""
Market Data Fetcher — Phase 1 (+ crypto extension)
Fetches OHLCV candles from Alpaca for equities (GLD, SPY) and crypto (BTC/USD, ETH/USD)
across 5Min, 1Hour, and 1Day timeframes.
"""

import os
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

import pandas as pd
from alpaca.data.enums import DataFeed
from alpaca.data.historical import CryptoHistoricalDataClient, StockHistoricalDataClient
from alpaca.data.requests import CryptoBarsRequest, StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from loguru import logger


# Map config timeframe strings to alpaca-py TimeFrame objects
TIMEFRAME_MAP = {
    "5Min": TimeFrame(5, TimeFrameUnit.Minute),
    "1Hour": TimeFrame(1, TimeFrameUnit.Hour),
    "1Day": TimeFrame(1, TimeFrameUnit.Day),
}


class MarketDataFetcher:
    """
    Fetches OHLCV candle data from Alpaca for all configured assets and timeframes.
    Stores the latest data in-memory; refreshed on each analysis cycle.
    """

    def __init__(self, config: dict):
        api_key = os.getenv("ALPACA_API_KEY")
        secret_key = os.getenv("ALPACA_SECRET_KEY")

        if not api_key or not secret_key:
            raise ValueError("ALPACA_API_KEY and ALPACA_SECRET_KEY must be set in .env")

        self._stock_client = StockHistoricalDataClient(api_key=api_key, secret_key=secret_key)
        self._crypto_client = CryptoHistoricalDataClient(api_key=api_key, secret_key=secret_key)
        self.assets: list = config["trading"]["assets"]
        self.timeframes: list = config["trading"]["timeframes"]
        self.historical_candles: int = config["data"]["historical_candles"]

        # In-memory store: data[symbol][timeframe] = DataFrame
        self.data: Dict[str, Dict[str, pd.DataFrame]] = {
            symbol: {} for symbol in self.assets
        }

    def fetch_candles(self, symbol: str, timeframe: str, limit: Optional[int] = None) -> pd.DataFrame:
        """
        Fetch OHLCV candles for a symbol + timeframe.
        Returns a DataFrame with columns: open, high, low, close, volume.
        """
        if timeframe not in TIMEFRAME_MAP:
            raise ValueError(f"Unsupported timeframe: {timeframe}. Use one of {list(TIMEFRAME_MAP)}")

        limit = limit or self.historical_candles
        tf = TIMEFRAME_MAP[timeframe]

        # Calculate start time based on timeframe and desired number of candles
        now = datetime.now(timezone.utc)
        if timeframe == "5Min":
            start = now - timedelta(minutes=5 * limit)
        elif timeframe == "1Hour":
            start = now - timedelta(hours=limit)
        else:  # 1Day
            start = now - timedelta(days=limit)

        try:
            if "/" in symbol:
                # Crypto path — uses CryptoHistoricalDataClient (no DataFeed needed)
                request = CryptoBarsRequest(
                    symbol_or_symbols=symbol,
                    timeframe=tf,
                    start=start,
                    end=now,
                    limit=limit,
                )
                bars = self._crypto_client.get_crypto_bars(request)
            else:
                # Equity path
                request = StockBarsRequest(
                    symbol_or_symbols=symbol,
                    timeframe=tf,
                    start=start,
                    end=now,
                    limit=limit,
                    feed=DataFeed.IEX,
                )
                bars = self._stock_client.get_stock_bars(request)

            df = bars.df

            if df.empty:
                logger.warning(f"No data returned for {symbol} {timeframe}")
                return pd.DataFrame()

            # alpaca-py returns a MultiIndex (symbol, timestamp) — flatten to single index
            if isinstance(df.index, pd.MultiIndex):
                df = df.xs(symbol, level="symbol")

            df.index = pd.to_datetime(df.index, utc=True)
            df = df[["open", "high", "low", "close", "volume"]].copy()
            df.sort_index(inplace=True)

            logger.debug(f"Fetched {len(df)} candles for {symbol} {timeframe}")
            return df

        except Exception as e:
            logger.error(f"Error fetching {symbol} {timeframe}: {e}")
            return pd.DataFrame()

    def refresh_all(self) -> None:
        """
        Fetch the latest candles for all assets and timeframes and store in memory.
        Called on startup (with full historical_candles limit) and each 5-min cycle (with small limit).
        """
        for symbol in self.assets:
            for timeframe in self.timeframes:
                df = self.fetch_candles(symbol, timeframe)
                if not df.empty:
                    self.data[symbol][timeframe] = df

        logger.info(f"Market data refreshed for {self.assets} across {self.timeframes}")

    def get(self, symbol: str, timeframe: str) -> pd.DataFrame:
        """Return the in-memory DataFrame for a given symbol + timeframe."""
        return self.data.get(symbol, {}).get(timeframe, pd.DataFrame())

    def is_ready(self) -> bool:
        """Returns True if data has been loaded for all assets + timeframes."""
        for symbol in self.assets:
            for timeframe in self.timeframes:
                if self.get(symbol, timeframe).empty:
                    return False
        return True
