"""
Technical Analysis Layer — Phase 2
Computes all major indicators across 5Min, 1Hour, and 1Day timeframes.
Each indicator outputs BUY, SELL, or NEUTRAL.
"""

from typing import Dict, List
import pandas as pd
import ta
from loguru import logger


Signal = str  # "BUY" | "SELL" | "NEUTRAL"


def _sig(condition_buy: bool, condition_sell: bool) -> Signal:
    """Return BUY/SELL/NEUTRAL from two boolean conditions."""
    if condition_buy:
        return "BUY"
    if condition_sell:
        return "SELL"
    return "NEUTRAL"


class TechnicalAnalyser:
    """
    Computes technical indicators on OHLCV data for a given symbol and timeframe.
    Produces a structured signal summary used by the AI decision engine.
    """

    def __init__(self, market_data):
        """
        Args:
            market_data: MarketDataFetcher instance (provides .get(symbol, timeframe))
        """
        self.market_data = market_data

    # ------------------------------------------------------------------ #
    #  Trend Indicators
    # ------------------------------------------------------------------ #

    def _sma_signal(self, close: pd.Series) -> Dict[str, Signal]:
        sma20 = ta.trend.sma_indicator(close, window=20)
        sma50 = ta.trend.sma_indicator(close, window=50)
        sma200 = ta.trend.sma_indicator(close, window=200)
        price = close.iloc[-1]
        s20, s50, s200 = sma20.iloc[-1], sma50.iloc[-1], sma200.iloc[-1]
        return {
            "SMA20": _sig(price > s20, price < s20),
            "SMA50": _sig(price > s50, price < s50),
            "SMA200": _sig(price > s200, price < s200),
        }

    def _ema_signal(self, close: pd.Series) -> Dict[str, Signal]:
        ema9 = ta.trend.ema_indicator(close, window=9)
        ema21 = ta.trend.ema_indicator(close, window=21)
        price = close.iloc[-1]
        return {
            "EMA9": _sig(price > ema9.iloc[-1], price < ema9.iloc[-1]),
            "EMA21": _sig(price > ema21.iloc[-1], price < ema21.iloc[-1]),
        }

    def _macd_signal(self, close: pd.Series) -> Signal:
        macd = ta.trend.MACD(close)
        diff = macd.macd_diff().iloc[-1]
        return _sig(diff > 0, diff < 0)

    def _adx_signal(self, high: pd.Series, low: pd.Series, close: pd.Series) -> Signal:
        adx_ind = ta.trend.ADXIndicator(high, low, close, window=14)
        adx = adx_ind.adx().iloc[-1]
        dmp = adx_ind.adx_pos().iloc[-1]
        dmn = adx_ind.adx_neg().iloc[-1]
        if adx < 20:
            return "NEUTRAL"  # Weak trend — no directional signal
        return _sig(dmp > dmn, dmp < dmn)

    def _ichimoku_signal(self, high: pd.Series, low: pd.Series, close: pd.Series) -> Signal:
        ich = ta.trend.IchimokuIndicator(high, low)
        conversion = ich.ichimoku_conversion_line().iloc[-1]
        base = ich.ichimoku_base_line().iloc[-1]
        price = close.iloc[-1]
        # Price above cloud conversion/base = bullish; below = bearish
        return _sig(price > conversion and conversion > base,
                    price < conversion and conversion < base)

    # ------------------------------------------------------------------ #
    #  Momentum Indicators
    # ------------------------------------------------------------------ #

    def _rsi_signal(self, close: pd.Series) -> Signal:
        rsi = ta.momentum.rsi(close, window=14).iloc[-1]
        return _sig(rsi < 30, rsi > 70)  # Oversold = BUY, Overbought = SELL

    def _stochastic_signal(self, high: pd.Series, low: pd.Series, close: pd.Series) -> Signal:
        stoch = ta.momentum.StochasticOscillator(high, low, close, window=14, smooth_window=3)
        k = stoch.stoch().iloc[-1]
        d = stoch.stoch_signal().iloc[-1]
        return _sig(k < 20 and k > d, k > 80 and k < d)

    def _cci_signal(self, high: pd.Series, low: pd.Series, close: pd.Series) -> Signal:
        cci = ta.trend.cci(high, low, close, window=20).iloc[-1]
        return _sig(cci < -100, cci > 100)

    def _williams_r_signal(self, high: pd.Series, low: pd.Series, close: pd.Series) -> Signal:
        wr = ta.momentum.WilliamsRIndicator(high, low, close, lbp=14).williams_r().iloc[-1]
        return _sig(wr < -80, wr > -20)

    # ------------------------------------------------------------------ #
    #  Volatility Indicators
    # ------------------------------------------------------------------ #

    def _bollinger_signal(self, close: pd.Series) -> Signal:
        bb = ta.volatility.BollingerBands(close, window=20, window_dev=2)
        price = close.iloc[-1]
        lower = bb.bollinger_lband().iloc[-1]
        upper = bb.bollinger_hband().iloc[-1]
        return _sig(price < lower, price > upper)

    def _atr_signal(self, high: pd.Series, low: pd.Series, close: pd.Series) -> Signal:
        """ATR is a volatility measure — no directional signal by itself."""
        return "NEUTRAL"

    def _keltner_signal(self, high: pd.Series, low: pd.Series, close: pd.Series) -> Signal:
        kc = ta.volatility.KeltnerChannel(high, low, close, window=20)
        price = close.iloc[-1]
        lower = kc.keltner_channel_lband().iloc[-1]
        upper = kc.keltner_channel_hband().iloc[-1]
        return _sig(price < lower, price > upper)

    # ------------------------------------------------------------------ #
    #  Volume Indicators
    # ------------------------------------------------------------------ #

    def _obv_signal(self, close: pd.Series, volume: pd.Series) -> Signal:
        obv = ta.volume.on_balance_volume(close, volume)
        # Rising OBV = buying pressure; falling = selling pressure
        recent = obv.iloc[-5:]
        trend = recent.iloc[-1] - recent.iloc[0]
        return _sig(trend > 0, trend < 0)

    def _vwap_signal(self, high: pd.Series, low: pd.Series, close: pd.Series,
                     volume: pd.Series) -> Signal:
        try:
            vwap = ta.volume.VolumeWeightedAveragePrice(high, low, close, volume).volume_weighted_average_price()
            price = close.iloc[-1]
            return _sig(price > vwap.iloc[-1], price < vwap.iloc[-1])
        except Exception:
            return "NEUTRAL"

    def _mfi_signal(self, high: pd.Series, low: pd.Series, close: pd.Series,
                    volume: pd.Series) -> Signal:
        mfi = ta.volume.MFIIndicator(high, low, close, volume, window=14).money_flow_index().iloc[-1]
        return _sig(mfi < 20, mfi > 80)

    def _cmf_signal(self, high: pd.Series, low: pd.Series, close: pd.Series,
                    volume: pd.Series) -> Signal:
        cmf = ta.volume.ChaikinMoneyFlowIndicator(high, low, close, volume, window=20).chaikin_money_flow().iloc[-1]
        return _sig(cmf > 0.05, cmf < -0.05)

    # ------------------------------------------------------------------ #
    #  Pattern Recognition (candlestick patterns via price action)
    # ------------------------------------------------------------------ #

    def _pattern_signals(self, df: pd.DataFrame) -> Dict[str, Signal]:
        if len(df) < 3:
            return {"patterns": "NEUTRAL"}

        o = df["open"]
        h = df["high"]
        l = df["low"]
        c = df["close"]

        patterns = {}

        # Bullish/Bearish Engulfing (last 2 candles)
        prev_bear = c.iloc[-2] < o.iloc[-2]
        curr_bull = c.iloc[-1] > o.iloc[-1]
        bullish_engulf = prev_bear and curr_bull and c.iloc[-1] > o.iloc[-2] and o.iloc[-1] < c.iloc[-2]

        prev_bull = c.iloc[-2] > o.iloc[-2]
        curr_bear = c.iloc[-1] < o.iloc[-1]
        bearish_engulf = prev_bull and curr_bear and c.iloc[-1] < o.iloc[-2] and o.iloc[-1] > c.iloc[-2]

        patterns["Engulfing"] = _sig(bullish_engulf, bearish_engulf)

        # Doji (open ≈ close, small body)
        body = abs(c.iloc[-1] - o.iloc[-1])
        candle_range = h.iloc[-1] - l.iloc[-1]
        is_doji = candle_range > 0 and (body / candle_range) < 0.1
        patterns["Doji"] = "NEUTRAL" if is_doji else "NEUTRAL"

        # Hammer (bullish reversal) — small body at top, long lower shadow
        lower_shadow = min(o.iloc[-1], c.iloc[-1]) - l.iloc[-1]
        upper_shadow = h.iloc[-1] - max(o.iloc[-1], c.iloc[-1])
        is_hammer = (candle_range > 0 and lower_shadow > 2 * body and upper_shadow < body
                     and c.iloc[-2] < o.iloc[-2])  # Prior candle was bearish
        patterns["Hammer"] = _sig(is_hammer, False)

        return patterns

    # ------------------------------------------------------------------ #
    #  Main signal aggregation
    # ------------------------------------------------------------------ #

    def analyse_timeframe(self, symbol: str, timeframe: str) -> Dict:
        """
        Run all indicators on a single timeframe.
        Returns a dict of indicator_name → signal with a summary count.
        """
        df = self.market_data.get(symbol, timeframe)

        if df.empty or len(df) < 20:
            logger.warning(f"Insufficient data for {symbol} {timeframe} ({len(df)} candles)")
            return {"error": "insufficient_data", "signals": {}}

        o, h, l, c, v = df["open"], df["high"], df["low"], df["close"], df["volume"]

        signals: Dict[str, Signal] = {}

        # Trend
        try:
            signals.update(self._sma_signal(c))
        except Exception as e:
            logger.debug(f"SMA error {symbol} {timeframe}: {e}")

        try:
            signals.update(self._ema_signal(c))
        except Exception as e:
            logger.debug(f"EMA error {symbol} {timeframe}: {e}")

        try:
            signals["MACD"] = self._macd_signal(c)
        except Exception as e:
            logger.debug(f"MACD error {symbol} {timeframe}: {e}")

        try:
            signals["ADX"] = self._adx_signal(h, l, c)
        except Exception as e:
            logger.debug(f"ADX error {symbol} {timeframe}: {e}")

        try:
            signals["Ichimoku"] = self._ichimoku_signal(h, l, c)
        except Exception as e:
            logger.debug(f"Ichimoku error {symbol} {timeframe}: {e}")

        # Momentum
        try:
            signals["RSI"] = self._rsi_signal(c)
        except Exception as e:
            logger.debug(f"RSI error {symbol} {timeframe}: {e}")

        try:
            signals["Stochastic"] = self._stochastic_signal(h, l, c)
        except Exception as e:
            logger.debug(f"Stochastic error {symbol} {timeframe}: {e}")

        try:
            signals["CCI"] = self._cci_signal(h, l, c)
        except Exception as e:
            logger.debug(f"CCI error {symbol} {timeframe}: {e}")

        try:
            signals["WilliamsR"] = self._williams_r_signal(h, l, c)
        except Exception as e:
            logger.debug(f"WilliamsR error {symbol} {timeframe}: {e}")

        # Volatility
        try:
            signals["BollingerBands"] = self._bollinger_signal(c)
        except Exception as e:
            logger.debug(f"BB error {symbol} {timeframe}: {e}")

        try:
            signals["KeltnerChannels"] = self._keltner_signal(h, l, c)
        except Exception as e:
            logger.debug(f"Keltner error {symbol} {timeframe}: {e}")

        # Volume
        try:
            signals["OBV"] = self._obv_signal(c, v)
        except Exception as e:
            logger.debug(f"OBV error {symbol} {timeframe}: {e}")

        try:
            signals["VWAP"] = self._vwap_signal(h, l, c, v)
        except Exception as e:
            logger.debug(f"VWAP error {symbol} {timeframe}: {e}")

        try:
            signals["MFI"] = self._mfi_signal(h, l, c, v)
        except Exception as e:
            logger.debug(f"MFI error {symbol} {timeframe}: {e}")

        try:
            signals["CMF"] = self._cmf_signal(h, l, c, v)
        except Exception as e:
            logger.debug(f"CMF error {symbol} {timeframe}: {e}")

        # Patterns
        try:
            signals.update(self._pattern_signals(df))
        except Exception as e:
            logger.debug(f"Pattern error {symbol} {timeframe}: {e}")

        # Summary counts
        buy_count = sum(1 for s in signals.values() if s == "BUY")
        sell_count = sum(1 for s in signals.values() if s == "SELL")
        neutral_count = sum(1 for s in signals.values() if s == "NEUTRAL")
        total = len(signals)

        # Overall directional bias for this timeframe
        if buy_count > sell_count and buy_count / total > 0.4:
            overall = "BUY"
        elif sell_count > buy_count and sell_count / total > 0.4:
            overall = "SELL"
        else:
            overall = "NEUTRAL"

        return {
            "timeframe": timeframe,
            "overall": overall,
            "buy_count": buy_count,
            "sell_count": sell_count,
            "neutral_count": neutral_count,
            "total_indicators": total,
            "signals": signals,
        }

    def get_signal_summary(self, symbol: str) -> Dict:
        """
        Analyse all three timeframes and return a combined summary.
        Flags high-confluence if all timeframes agree on direction.
        """
        results = {}
        for timeframe in ["5Min", "1Hour", "1Day"]:
            results[timeframe] = self.analyse_timeframe(symbol, timeframe)

        # Check for high-confluence (all 3 timeframes agree)
        overalls = [r.get("overall") for r in results.values() if "overall" in r]
        high_confluence = len(set(overalls)) == 1 and overalls[0] != "NEUTRAL"
        consensus = overalls[0] if high_confluence else "MIXED"

        logger.info(
            f"{symbol} TA summary — 5Min:{results['5Min'].get('overall')} "
            f"1H:{results['1Hour'].get('overall')} "
            f"1D:{results['1Day'].get('overall')} "
            f"| High-confluence: {high_confluence}"
        )

        return {
            "symbol": symbol,
            "high_confluence": high_confluence,
            "consensus": consensus,
            "timeframes": results,
        }
