"""
Sentiment Analyser — Phase 3
Scores news articles and tweets for sentiment and estimated market impact.
Uses keyword-based scoring as a fast pre-filter; Claude does final synthesis.
"""

from typing import List, Dict, Tuple
from loguru import logger


# Sentiment keywords (score: positive = bullish, negative = bearish)
BULLISH_KEYWORDS = [
    "surge", "rally", "soar", "jump", "gain", "rise", "climb", "breakout",
    "bullish", "buy", "strong", "beat", "record high", "outperform",
    "rate cut", "stimulus", "recovery", "growth", "upside", "positive",
    "safe haven", "demand", "inflow", "upgrade",
]

BEARISH_KEYWORDS = [
    "crash", "plunge", "fall", "drop", "decline", "sell", "bearish", "weak",
    "miss", "record low", "underperform", "rate hike", "tightening",
    "recession", "inflation", "war", "conflict", "sanctions", "crisis",
    "downside", "negative", "outflow", "downgrade", "fear", "uncertainty",
    "layoffs", "default", "debt",
]

# High-impact keywords that signal major market-moving events
HIGH_IMPACT_KEYWORDS = [
    "federal reserve", "fed", "interest rate", "war", "nuclear",
    "recession", "gdp", "inflation", "cpi", "jobs report", "nfp",
    "earnings", "default", "sanctions", "crisis", "crash",
]

MEDIUM_IMPACT_KEYWORDS = [
    "rally", "selloff", "correction", "surge", "plunge", "breakout",
    "technical", "support", "resistance", "analysts", "forecast",
]


def _score_text(text: str) -> Tuple[str, str]:
    """
    Simple keyword scoring for a piece of text.
    Returns (sentiment, impact) where:
      sentiment: "positive" | "negative" | "neutral"
      impact:    "high" | "medium" | "low"
    """
    text_lower = text.lower()

    bull_hits = sum(1 for kw in BULLISH_KEYWORDS if kw in text_lower)
    bear_hits = sum(1 for kw in BEARISH_KEYWORDS if kw in text_lower)

    if bull_hits > bear_hits:
        sentiment = "positive"
    elif bear_hits > bull_hits:
        sentiment = "negative"
    else:
        sentiment = "neutral"

    # Impact level
    high_hits = sum(1 for kw in HIGH_IMPACT_KEYWORDS if kw in text_lower)
    med_hits = sum(1 for kw in MEDIUM_IMPACT_KEYWORDS if kw in text_lower)

    if high_hits >= 1:
        impact = "high"
    elif med_hits >= 2:
        impact = "medium"
    else:
        impact = "low"

    return sentiment, impact


def score_article(article: Dict) -> Dict:
    """Score a single news article and attach sentiment + impact fields."""
    text = f"{article.get('title', '')} {article.get('summary', '')}"
    sentiment, impact = _score_text(text)
    return {**article, "sentiment": sentiment, "impact": impact}


def score_tweet(tweet: Dict) -> Dict:
    """Score a single tweet and attach sentiment + impact fields."""
    text = tweet.get("text", "")
    sentiment, impact = _score_text(text)
    return {**tweet, "sentiment": sentiment, "impact": impact}


class SentimentAnalyser:
    """
    Scores all news and social data and produces a structured summary
    per asset for consumption by the AI decision engine.
    """

    def score_news(self, news: Dict[str, List[Dict]]) -> Dict[str, List[Dict]]:
        """Score all articles in a news dict (financial + geopolitical)."""
        return {
            category: [score_article(a) for a in articles]
            for category, articles in news.items()
        }

    def score_social(self, social: Dict[str, List[Dict]]) -> Dict[str, List[Dict]]:
        """Score all tweets per symbol."""
        return {
            symbol: [score_tweet(t) for t in tweets]
            for symbol, tweets in social.items()
        }

    def build_summary(
        self,
        scored_news: Dict[str, List[Dict]],
        scored_social: Dict[str, List[Dict]],
        symbols: List[str],
    ) -> Dict[str, Dict]:
        """
        Build a per-asset sentiment summary dict consumed by the AI engine.
        Format: { "SPY": { "news_sentiment": "negative", "social_sentiment": "neutral",
                           "high_impact_count": 2, "top_headlines": [...] }, ... }
        """
        summary = {}

        for symbol in symbols:
            # Collect all articles relevant to this symbol
            relevant_articles = []
            for category, articles in scored_news.items():
                for a in articles:
                    syms = a.get("symbols", [])
                    if not syms or symbol in syms:
                        relevant_articles.append(a)

            # Count sentiments
            pos = sum(1 for a in relevant_articles if a["sentiment"] == "positive")
            neg = sum(1 for a in relevant_articles if a["sentiment"] == "negative")
            neu = sum(1 for a in relevant_articles if a["sentiment"] == "neutral")
            high_impact = sum(1 for a in relevant_articles if a["impact"] == "high")

            if pos > neg:
                news_sentiment = "positive"
            elif neg > pos:
                news_sentiment = "negative"
            else:
                news_sentiment = "neutral"

            # Social sentiment
            tweets = scored_social.get(symbol, [])
            s_pos = sum(1 for t in tweets if t["sentiment"] == "positive")
            s_neg = sum(1 for t in tweets if t["sentiment"] == "negative")

            if s_pos > s_neg:
                social_sentiment = "positive"
            elif s_neg > s_pos:
                social_sentiment = "negative"
            else:
                social_sentiment = "neutral"

            # Top headlines (high-impact first, then by order)
            top = sorted(relevant_articles, key=lambda a: a["impact"] == "high", reverse=True)[:5]

            summary[symbol] = {
                "news_sentiment": news_sentiment,
                "social_sentiment": social_sentiment,
                "news_positive": pos,
                "news_negative": neg,
                "news_neutral": neu,
                "social_positive": s_pos,
                "social_negative": s_neg,
                "high_impact_count": high_impact,
                "total_articles": len(relevant_articles),
                "top_headlines": [
                    {"title": a["title"], "sentiment": a["sentiment"], "impact": a["impact"]}
                    for a in top
                ],
            }

            logger.info(
                f"{symbol} sentiment — news: {news_sentiment} "
                f"(+{pos}/-{neg}/~{neu}, {high_impact} high-impact) | "
                f"social: {social_sentiment} ({len(tweets)} tweets)"
            )

        return summary
