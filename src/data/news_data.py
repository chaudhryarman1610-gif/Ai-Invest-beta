"""
News Data Fetcher — Phase 3
Fetches financial and geopolitical news from:
  - Alpaca News API (financial, curated)
  - NewsAPI.org (broad financial + geopolitical)
  - GDELT (global events, free)
"""

import os
import requests
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional
from newsapi import NewsApiClient
from loguru import logger


# Maps crypto symbols → human-readable search keywords for NewsAPI / GDELT.
# Alpaca News natively accepts "BTC/USD" style symbols, so no mapping needed there.
_CRYPTO_KEYWORDS: dict = {
    "BTC/USD": ["Bitcoin", "BTC", "cryptocurrency", "crypto market"],
    "ETH/USD": ["Ethereum", "ETH", "DeFi", "smart contracts"],
}


class NewsFetcher:
    """
    Fetches news headlines from Alpaca News, NewsAPI, and GDELT.
    Returns a unified list of article dicts for use by SentimentAnalyser.
    """

    def __init__(self):
        self.alpaca_key = os.getenv("ALPACA_API_KEY")
        self.alpaca_secret = os.getenv("ALPACA_SECRET_KEY")
        self.newsapi_key = os.getenv("NEWS_API_KEY")

        self.newsapi = NewsApiClient(api_key=self.newsapi_key) if self.newsapi_key else None

        # Alpaca news base URL (same endpoint for paper and live)
        self.alpaca_news_url = "https://data.alpaca.markets/v1beta1/news"

        # GDELT rate-limit guard — only call once every 30 minutes
        self._last_gdelt_fetch: Optional[datetime] = None
        self._gdelt_interval_minutes: int = 30

    # ------------------------------------------------------------------ #
    #  Alpaca News API
    # ------------------------------------------------------------------ #

    def fetch_alpaca_news(self, symbols: List[str], lookback_minutes: int = 60) -> List[Dict]:
        """Fetch curated financial news from Alpaca for given symbols."""
        if not self.alpaca_key:
            return []

        start = (datetime.now(timezone.utc) - timedelta(minutes=lookback_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        params = {
            "symbols": ",".join(symbols),
            "start": start,
            "limit": 50,
            "sort": "desc",
        }
        headers = {
            "APCA-API-KEY-ID": self.alpaca_key,
            "APCA-API-SECRET-KEY": self.alpaca_secret,
        }

        try:
            resp = requests.get(self.alpaca_news_url, params=params, headers=headers, timeout=10)
            resp.raise_for_status()
            articles = resp.json().get("news", [])
            logger.debug(f"Alpaca News: {len(articles)} articles for {symbols}")
            return [
                {
                    "source": "alpaca",
                    "title": a.get("headline", ""),
                    "summary": a.get("summary", ""),
                    "url": a.get("url", ""),
                    "published_at": a.get("created_at", ""),
                    "symbols": a.get("symbols", []),
                }
                for a in articles
            ]
        except Exception as e:
            logger.error(f"Alpaca News fetch error: {e}")
            return []

    # ------------------------------------------------------------------ #
    #  NewsAPI.org
    # ------------------------------------------------------------------ #

    def fetch_newsapi_financial(self, symbols: List[str], lookback_minutes: int = 480) -> List[Dict]:
        """Fetch financial news from NewsAPI for given asset symbols.
        Note: Free tier (100 req/day) — called every 30 min = ~48 req/day.
        Uses 8-hour lookback since free tier delays indexing by ~1-2 hours.
        Crypto symbols (e.g. BTC/USD) are expanded to human-readable keywords.
        """
        if not self.newsapi:
            return []

        # Expand crypto symbols to search keywords; keep equity symbols as-is
        search_terms = []
        for s in symbols:
            if s in _CRYPTO_KEYWORDS:
                search_terms.extend(_CRYPTO_KEYWORDS[s])
            else:
                search_terms.append(s)
        search_terms += ["gold ETF", "S&P500", "stock market"]
        query = " OR ".join(f'"{t}"' for t in search_terms)

        try:
            result = self.newsapi.get_everything(
                q=query,
                language="en",
                sort_by="publishedAt",
                page_size=20,
            )
            articles = result.get("articles", [])
            logger.debug(f"NewsAPI financial: {len(articles)} articles")
            return [
                {
                    "source": "newsapi",
                    "title": a.get("title", ""),
                    "summary": a.get("description", ""),
                    "url": a.get("url", ""),
                    "published_at": a.get("publishedAt", ""),
                    "symbols": symbols,
                }
                for a in articles
                if a.get("title") and "[Removed]" not in a.get("title", "")
            ]
        except Exception as e:
            logger.error(f"NewsAPI financial fetch error: {e}")
            return []

    def fetch_newsapi_geopolitical(self, lookback_minutes: int = 480) -> List[Dict]:
        """Fetch broad geopolitical/macro news that could affect markets."""
        if not self.newsapi:
            return []

        query = "war OR sanctions OR recession OR inflation OR federal reserve OR interest rates OR geopolitical"

        try:
            result = self.newsapi.get_everything(
                q=query,
                language="en",
                sort_by="publishedAt",
                page_size=20,
            )
            articles = result.get("articles", [])
            logger.debug(f"NewsAPI geopolitical: {len(articles)} articles")
            return [
                {
                    "source": "newsapi_geo",
                    "title": a.get("title", ""),
                    "summary": a.get("description", ""),
                    "url": a.get("url", ""),
                    "published_at": a.get("publishedAt", ""),
                    "symbols": [],  # Global macro, not asset-specific
                }
                for a in articles
                if a.get("title") and "[Removed]" not in a.get("title", "")
            ]
        except Exception as e:
            logger.error(f"NewsAPI geopolitical fetch error: {e}")
            return []

    # ------------------------------------------------------------------ #
    #  GDELT
    # ------------------------------------------------------------------ #

    def fetch_gdelt(self, lookback_minutes: int = 30) -> List[Dict]:
        """
        Fetch top global events from GDELT's free DOC API.
        Filters for finance/economics/conflict themes.
        """
        import json as _json

        url = "https://api.gdeltproject.org/api/v2/doc/doc"
        params = {
            "query": "gold OR \"stock market\" OR \"S&P\" OR recession OR war OR sanctions",
            "mode": "artlist",
            "maxrecords": 25,
            "timespan": f"{lookback_minutes}min",
            "format": "json",
            "sort": "DateDesc",
        }

        try:
            resp = requests.get(url, params=params, timeout=15)
            resp.raise_for_status()
        except Exception as e:
            logger.error(f"GDELT fetch error: {e}")
            return []

        try:
            data = resp.json()
        except _json.JSONDecodeError as e:
            logger.error(f"GDELT JSON parse error: {e} — response was: {resp.text[:300]}")
            return []

        articles = data.get("articles", [])
        if not articles:
            logger.debug("GDELT returned 0 articles")
            return []

        logger.debug(f"GDELT: {len(articles)} articles")
        return [
            {
                "source": "gdelt",
                "title": a.get("title", ""),
                "summary": "",
                "url": a.get("url", ""),
                "published_at": a.get("seendate", ""),
                "symbols": [],
            }
            for a in articles
            if a.get("title")
        ]

    # ------------------------------------------------------------------ #
    #  Combined fetch methods
    # ------------------------------------------------------------------ #

    def fetch_alpaca_only(self, symbols: List[str]) -> Dict[str, List[Dict]]:
        """
        Fetch only Alpaca news with a 10-minute lookback.
        Called every 3 minutes for rapid sentiment updates.
        """
        financial = self.fetch_alpaca_news(symbols, lookback_minutes=10)
        logger.info(f"Alpaca-only fetch: {len(financial)} articles")
        return {"financial": financial, "geopolitical": []}

    def fetch_all(self, symbols: List[str]) -> Dict[str, List[Dict]]:
        """
        Fetch NewsAPI (financial + geopolitical) and GDELT.
        Called every 15–30 minutes for the full news cycle.
        Alpaca news is handled separately by fetch_alpaca_only.
        """
        financial = self.fetch_newsapi_financial(symbols, lookback_minutes=120)
        now = datetime.now(timezone.utc)
        last_gdelt = self._last_gdelt_fetch
        gdelt_articles: List[Dict] = []
        if (
            last_gdelt is not None
            and (now - last_gdelt).total_seconds() < self._gdelt_interval_minutes * 60
        ):
            mins_left = self._gdelt_interval_minutes - int((now - last_gdelt).total_seconds() / 60)
            logger.debug(f"GDELT skipped — rate-limit cooldown ({mins_left} min remaining)")
        else:
            gdelt_articles = self.fetch_gdelt(lookback_minutes=60)
            self._last_gdelt_fetch = now

        geopolitical = self.fetch_newsapi_geopolitical(lookback_minutes=120) + gdelt_articles

        logger.info(
            f"News fetch complete — financial: {len(financial)}, geopolitical: {len(geopolitical)}"
        )
        return {
            "financial": financial,
            "geopolitical": geopolitical,
        }
