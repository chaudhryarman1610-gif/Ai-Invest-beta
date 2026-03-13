"""
AI Decision Engine — Phase 4
Evaluates TA signals + sentiment data and outputs a structured trade decision.

Two modes:
  • Claude mode  — active when ANTHROPIC_API_KEY is present in .env
  • Fallback mode — rule-based scoring, same output format, no API key required

To activate Claude: add ANTHROPIC_API_KEY to .env — no code changes needed.
"""

import os
from dataclasses import dataclass
from typing import Dict, Optional
from loguru import logger


# ────────────────────────────────────────────────────────────────────────────
#  Output type
# ────────────────────────────────────────────────────────────────────────────

@dataclass
class DecisionResult:
    symbol: str
    direction: str       # "BUY" | "SELL" | "HOLD"
    confidence: float    # 0–100
    rationale: str
    used_claude: bool    # True if Claude produced this decision


# ────────────────────────────────────────────────────────────────────────────
#  Engine
# ────────────────────────────────────────────────────────────────────────────

class AIDecisionEngine:
    """
    Evaluates technical + sentiment data and returns a DecisionResult.

    Claude path:   ANTHROPIC_API_KEY is set → calls claude-opus-4-6 with
                   structured JSON output (Pydantic) and adaptive thinking.
    Fallback path: No key → rule-based scoring that mirrors the same interface.
    """

    def __init__(self, config: dict):
        self.model = config["ai"]["model"]
        self.confidence_threshold = config["ai"]["confidence_threshold"]
        self.crypto_confidence_threshold = config["ai"].get(
            "crypto_confidence_threshold", self.confidence_threshold
        )
        self.client = None
        self.claude_enabled = False

        api_key = os.getenv("ANTHROPIC_API_KEY", "")
        if api_key and api_key not in ("your_anthropic_api_key", ""):
            try:
                import anthropic  # noqa: F401 — checked at runtime
                self.client = anthropic.Anthropic(api_key=api_key)
                self.claude_enabled = True
                logger.info(f"AI engine: Claude API enabled (model={self.model})")
            except ImportError:
                logger.warning(
                    "AI engine: 'anthropic' package not installed — "
                    "run 'pip install anthropic' then restart. Using fallback."
                )
        else:
            logger.info(
                "AI engine: ANTHROPIC_API_KEY not set — "
                "using rule-based fallback. Add the key to .env to enable Claude."
            )

    # ── Public interface ─────────────────────────────────────────────────────

    def evaluate(
        self,
        symbol: str,
        ta_summary: Dict,
        sentiment_summary: Dict,
        portfolio_state: Optional[Dict] = None,
    ) -> DecisionResult:
        """
        Produce a trade decision for one asset.
        Logs every decision (including HOLDs) — nothing is silently discarded.
        """
        portfolio_state = portfolio_state or {}

        if self.claude_enabled:
            result = self._evaluate_with_claude(symbol, ta_summary, sentiment_summary, portfolio_state)
        else:
            result = self._evaluate_with_rules(symbol, ta_summary, sentiment_summary, portfolio_state)

        # Downgrade to HOLD if below confidence threshold (crypto has its own lower threshold)
        threshold = (
            self.crypto_confidence_threshold if "/" in symbol else self.confidence_threshold
        )
        if result.direction != "HOLD" and result.confidence < threshold:
            logger.info(
                f"{symbol} decision overridden to HOLD — confidence {result.confidence:.1f}% "
                f"< threshold {self.confidence_threshold}%"
            )
            result = DecisionResult(
                symbol=symbol,
                direction="HOLD",
                confidence=result.confidence,
                rationale=(
                    f"Confidence {result.confidence:.1f}% below threshold "
                    f"{self.confidence_threshold}%. Original signal: {result.direction}. "
                    + result.rationale
                ),
                used_claude=result.used_claude,
            )

        logger.info(
            f"{symbol} AI decision — {result.direction} | "
            f"confidence: {result.confidence:.1f}% | "
            f"claude: {result.used_claude}"
        )
        logger.debug(f"{symbol} rationale: {result.rationale}")

        return result

    # ── Claude path ──────────────────────────────────────────────────────────

    def _build_prompt(
        self,
        symbol: str,
        ta: Dict,
        sentiment: Dict,
        portfolio: Dict,
    ) -> str:
        """Format all inputs into a single structured prompt for Claude."""
        sym_sent = sentiment.get(symbol, {})

        # Timeframe breakdown
        tf_lines = []
        for tf, data in ta.get("timeframes", {}).items():
            if "error" in data:
                tf_lines.append(f"  {tf}: insufficient data")
            else:
                tf_lines.append(
                    f"  {tf}: overall={data.get('overall')} "
                    f"(BUY={data.get('buy_count')} SELL={data.get('sell_count')} "
                    f"NEUTRAL={data.get('neutral_count')} / {data.get('total_indicators')} indicators)"
                )

        # Top headlines
        top_headlines = sym_sent.get("top_headlines", [])
        headline_lines = [
            f"  [{h.get('impact','?').upper()}] {h.get('title','')} ({h.get('sentiment','')})"
            for h in top_headlines[:5]
        ]

        # Portfolio context
        positions = portfolio.get("positions", {})
        portfolio_value = portfolio.get("portfolio_value", "unknown")
        open_position = positions.get(symbol)
        has_position = open_position is not None

        prompt = f"""You are an AI trading analyst for a paper trading bot.

ASSET: {symbol}

## Technical Analysis
Consensus: {ta.get('consensus', 'MIXED')}  |  High-confluence (all timeframes agree): {ta.get('high_confluence', False)}
{chr(10).join(tf_lines)}

## News Sentiment
News sentiment: {sym_sent.get('news_sentiment', 'neutral')}  (positive={sym_sent.get('news_positive',0)}, negative={sym_sent.get('news_negative',0)}, neutral={sym_sent.get('news_neutral',0)})
Social sentiment: {sym_sent.get('social_sentiment', 'neutral')}  (positive={sym_sent.get('social_positive',0)}, negative={sym_sent.get('social_negative',0)})
High-impact articles: {sym_sent.get('high_impact_count', 0)}
Top headlines:
{chr(10).join(headline_lines) if headline_lines else "  None available"}

## Portfolio State
Portfolio value: ${portfolio_value}
Open position in {symbol}: {"YES — already holding, only output BUY to add or SELL to exit" if has_position else "NO — free to open a new position"}

## Instructions
Based on all of the above, decide whether to BUY, SELL, or HOLD {symbol}.

Rules:
- Only recommend BUY or SELL if you are genuinely confident (60%+). Default to HOLD when signals are mixed.
- Confidence must reflect real signal strength — never inflate it.
- If all timeframes agree AND sentiment aligns, higher confidence is warranted.
- Provide a concise 2–3 sentence rationale.

Respond with a JSON object only — no extra text:
{{"direction": "BUY"|"SELL"|"HOLD", "confidence": <0-100 float>, "rationale": "<2-3 sentences>"}}"""

        return prompt

    def _evaluate_with_claude(
        self,
        symbol: str,
        ta_summary: Dict,
        sentiment_summary: Dict,
        portfolio_state: Dict,
    ) -> DecisionResult:
        import anthropic
        import json

        prompt = self._build_prompt(symbol, ta_summary, sentiment_summary, portfolio_state)

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=1024,
                thinking={"type": "adaptive"},
                system=(
                    "You are a disciplined quantitative trading analyst. "
                    "You output only valid JSON when asked. Never trade on noise — "
                    "high-confidence signals only."
                ),
                messages=[{"role": "user", "content": prompt}],
            )

            # Extract text block (thinking blocks are also present with adaptive thinking)
            raw = ""
            for block in response.content:
                if block.type == "text":
                    raw = block.text.strip()
                    break

            # Strip markdown fences if present
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
                raw = raw.strip()

            data = json.loads(raw)
            direction = str(data.get("direction", "HOLD")).upper()
            if direction not in ("BUY", "SELL", "HOLD"):
                direction = "HOLD"

            confidence = float(data.get("confidence", 0))
            rationale = str(data.get("rationale", "No rationale provided."))

            return DecisionResult(
                symbol=symbol,
                direction=direction,
                confidence=confidence,
                rationale=rationale,
                used_claude=True,
            )

        except anthropic.AuthenticationError:
            logger.error("Claude API: invalid ANTHROPIC_API_KEY — falling back to rules")
        except anthropic.RateLimitError:
            logger.warning("Claude API: rate limited — falling back to rules")
        except anthropic.APIConnectionError:
            logger.warning("Claude API: connection error — falling back to rules")
        except Exception as e:
            logger.error(f"Claude API unexpected error for {symbol}: {e} — falling back to rules")

        # Any Claude error → fall through to rule-based
        return self._evaluate_with_rules(symbol, ta_summary, sentiment_summary, portfolio_state)

    # ── Rule-based fallback ──────────────────────────────────────────────────

    def _evaluate_with_rules(
        self,
        symbol: str,
        ta_summary: Dict,
        sentiment_summary: Dict,
        portfolio_state: Dict,
    ) -> DecisionResult:
        """
        Deterministic scoring fallback. Produces decisions in the same format
        as the Claude path so downstream code works unchanged.
        """
        sym_sent = sentiment_summary.get(symbol, {})
        news_sent = sym_sent.get("news_sentiment", "neutral")
        social_sent = sym_sent.get("social_sentiment", "neutral")
        high_impact = sym_sent.get("high_impact_count", 0)

        consensus = ta_summary.get("consensus", "MIXED")
        high_confluence = ta_summary.get("high_confluence", False)

        # ── Score on a -100 to +100 scale ────────────────────────────────
        score = 0

        # TA consensus (±35)
        if consensus == "BUY":
            score += 35
        elif consensus == "SELL":
            score -= 35

        # High-confluence bonus (±15)
        if high_confluence:
            score += 15 if score >= 0 else -15

        # Per-timeframe votes (±5 each, max ±15)
        for tf_data in ta_summary.get("timeframes", {}).values():
            overall = tf_data.get("overall", "NEUTRAL")
            if overall == "BUY":
                score += 5
            elif overall == "SELL":
                score -= 5

        # News sentiment (±10)
        _sent_weight = {"positive": 10, "negative": -10, "neutral": 0}
        score += _sent_weight.get(news_sent, 0)

        # Social sentiment (±5)
        _social_weight = {"positive": 5, "negative": -5, "neutral": 0}
        score += _social_weight.get(social_sent, 0)

        # High-impact news amplifies (up to ×1.3)
        if high_impact > 0:
            multiplier = min(1.3, 1.0 + high_impact * 0.1)
            score = int(score * multiplier)

        # ── Map score → direction + confidence ───────────────────────────
        SIGNAL_THRESHOLD = 20  # min abs(score) to issue BUY/SELL

        if score >= SIGNAL_THRESHOLD:
            direction = "BUY"
            confidence = min(88.0, 50.0 + score * 0.55)
        elif score <= -SIGNAL_THRESHOLD:
            direction = "SELL"
            confidence = min(88.0, 50.0 + abs(score) * 0.55)
        else:
            direction = "HOLD"
            # Low, flat confidence communicates "no clear signal"
            confidence = max(10.0, 45.0 - abs(score) * 0.5)

        # ── Build rationale ───────────────────────────────────────────────
        ta_detail = (
            f"TA consensus: {consensus} (high-confluence: {high_confluence})"
        )
        sent_detail = f"news: {news_sent}, social: {social_sent}, high-impact stories: {high_impact}"
        note = "" if self.claude_enabled else " [Rule-based fallback — add ANTHROPIC_API_KEY for Claude decisions]"

        rationale = (
            f"{ta_detail}. Sentiment — {sent_detail}. "
            f"Composite score: {score:+d}.{note}"
        )

        return DecisionResult(
            symbol=symbol,
            direction=direction,
            confidence=round(confidence, 1),
            rationale=rationale,
            used_claude=False,
        )
