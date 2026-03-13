"""
Social Data Fetcher — Phase 3
Fetches market sentiment from X/Twitter via Tweepy v2.
Requires TWITTER_BEARER_TOKEN in .env.

Note: Stubbed out if no bearer token is set — bot operates without social data.
"""

import os
from typing import List, Dict
from loguru import logger

try:
    import tweepy
    TWEEPY_AVAILABLE = True
except ImportError:
    TWEEPY_AVAILABLE = False


# Queries and accounts to monitor for each asset
ASSET_QUERIES = {
    "GLD": '(gold OR "#gold" OR "GLD" OR "XAUUSD" OR "gold ETF") lang:en -is:retweet',
    "SPY": '(SPY OR "S&P500" OR "S&P 500" OR "#SPX" OR "stock market") lang:en -is:retweet',
}


class SocialFetcher:
    """
    Fetches recent X/Twitter posts about GLD and SPY.
    Gracefully disabled if TWITTER_BEARER_TOKEN is not set.
    """

    def __init__(self):
        bearer_token = os.getenv("TWITTER_BEARER_TOKEN")

        if bearer_token and TWEEPY_AVAILABLE and bearer_token != "your_twitter_bearer_token":
            self.client = tweepy.Client(bearer_token=bearer_token, wait_on_rate_limit=True)
            self.enabled = True
            logger.info("Social data fetcher: Twitter API enabled")
        else:
            self.client = None
            self.enabled = False
            logger.info("Social data fetcher: Twitter API not configured — social signals disabled")

    def fetch_tweets(self, symbol: str, max_results: int = 25) -> List[Dict]:
        """Fetch recent tweets for a given asset symbol."""
        if not self.enabled:
            return []

        query = ASSET_QUERIES.get(symbol, f"{symbol} lang:en -is:retweet")

        try:
            response = self.client.search_recent_tweets(
                query=query,
                max_results=max_results,
                tweet_fields=["created_at", "public_metrics", "text"],
            )
            if not response.data:
                return []

            tweets = []
            for tweet in response.data:
                metrics = tweet.public_metrics or {}
                tweets.append({
                    "source": "twitter",
                    "text": tweet.text,
                    "created_at": str(tweet.created_at),
                    "likes": metrics.get("like_count", 0),
                    "retweets": metrics.get("retweet_count", 0),
                    "symbol": symbol,
                })

            logger.debug(f"Twitter: {len(tweets)} tweets for {symbol}")
            return tweets

        except Exception as e:
            logger.error(f"Twitter fetch error for {symbol}: {e}")
            return []

    def fetch_all(self, symbols: List[str]) -> Dict[str, List[Dict]]:
        """Fetch tweets for all assets. Returns empty dict if not enabled."""
        if not self.enabled:
            return {symbol: [] for symbol in symbols}

        return {symbol: self.fetch_tweets(symbol) for symbol in symbols}
