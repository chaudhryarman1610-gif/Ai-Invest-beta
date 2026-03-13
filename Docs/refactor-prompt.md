# AI Trade Beta — Refactor Prompt

You are working on a Python async trading bot (`main.py` + `src/`). Below are all the changes needed. Implement them carefully — do not break existing logic, just extend it.

---

## 1. Fix GDELT (src/data/news_data.py)

GDELT silently fails because it sometimes returns an HTML error page instead of JSON, and the bare `except Exception` swallows it with no useful output.

- In `fetch_gdelt`, separate the `resp.json()` call into its own try/except block. If JSON parsing fails, log `resp.text[:300]` so we can see what GDELT actually returned.
- Also add `resp.raise_for_status()` before parsing so HTTP errors (4xx/5xx) are caught explicitly.
- If GDELT returns an empty `articles` list (valid JSON but no results), log a debug message saying "GDELT returned 0 articles" rather than silently returning `[]`.
- Do not remove the existing 30-minute rate-limit guard — keep it as-is.

---

## 2. Split the news fetch cycle (src/data/news_data.py + main.py)

Currently `fetch_all` bundles Alpaca, NewsAPI, and GDELT into one function called every 15 minutes. Split this into two separate fetch methods:

**`fetch_alpaca_only(symbols)`**
- Calls only `fetch_alpaca_news` with a 10-minute lookback.
- Returns the same dict format: `{"financial": [...], "geopolitical": []}` (geopolitical is empty list).
- This will be called every 3 minutes.

**`fetch_all(symbols)`** — keep existing but rename internally
- Calls NewsAPI financial, NewsAPI geopolitical, and GDELT (with its 30-min guard).
- Returns the same dict format as before.
- This will be called every 15 minutes.

---

## 3. Split the scheduler into four distinct jobs (main.py)

Replace the current two-job scheduler (analysis every 15 min, news every 15 min) with four jobs:

### Job 1: `_job_alpaca_cycle` — every 3 minutes
- Fetches Alpaca news only via `news_fetcher.fetch_alpaca_only(assets)`.
- Scores and rebuilds sentiment using the existing `SentimentAnalyser`.
- Updates `state.sentiment` and pushes to dashboard.
- **Before updating sentiment, compare with previous sentiment:**
  - Store the previous `high_impact_count` and `news_sentiment` per symbol.
  - If any symbol's `high_impact_count` increases by 2 or more, or its `news_sentiment` flips direction (e.g. positive → negative), set a flag `state.sentiment_spike = True` and log a warning: `"Sentiment spike detected for {symbol} — flagging for immediate trade check"`.

### Job 2: `_job_news_cycle` — every 15 minutes (unchanged logic, just renamed)
- Calls `news_fetcher.fetch_all(assets)` (NewsAPI + GDELT).
- Rebuilds full sentiment, updates `state.sentiment`.
- Resets `state.sentiment_spike = False` after a full rebuild.

### Job 3: `_job_candle_cycle` — every 5 minutes
- Refreshes market data and portfolio.
- Runs stop-loss patrol on all open positions (move this logic here from the analysis cycle).
- Runs TA (`ta_analyser.get_signal_summary`) for each asset and stores result in `state.signals`.
- **Spike detection:** For each asset, compare the latest close price to the close from 5 minutes ago (previous candle). If the absolute percentage change is >= 1.5% in 5 minutes, OR if volume on the latest candle is more than 2x the 20-candle average volume, set `state.price_spike = True` and log: `"Price spike detected for {symbol} — flagging for immediate trade decision"`.
- Does NOT call the AI engine or place trades. TA only.
- Pushes updated signals to dashboard.

### Job 4: `_job_trade_cycle` — every 15 minutes
- Uses the already-computed `state.signals` (TA from the candle cycle) and `state.sentiment`.
- Calls `ai_engine.evaluate(...)` for each asset and executes trades as before.
- Does NOT re-fetch market data or re-run TA — uses whatever is already in `state`.
- After running, resets `state.price_spike = False` and `state.sentiment_spike = False`.

---

## 4. Spike mode — immediate trade trigger (main.py)

Add a spike check at the end of both `_job_candle_cycle` and `_job_alpaca_cycle`.

- If `state.price_spike is True` OR `state.sentiment_spike is True` at the end of either job, immediately call `_job_trade_cycle(...)` inline (do not wait for the scheduler).
- Log: `"Spike mode: running immediate trade decision cycle"`.
- After the inline trade cycle completes, reset both spike flags to `False`.
- Add a cooldown: store `state.last_spike_trade_at` (datetime). Do not trigger spike mode more than once every 4 minutes to avoid hammering the AI during volatile periods.

---

## 5. Update _State to support new flags (main.py)

Add the following fields to the `_State` class:

```python
signals: Dict = {}
sentiment: Dict = {}
open_trade_ids: Dict = {}
price_spike: bool = False
sentiment_spike: bool = False
last_spike_trade_at: Optional[datetime] = None
prev_sentiment_snapshot: Dict = {}  # {symbol: {high_impact_count, news_sentiment}}
```

---

## 6. Update config.yaml

Add the following interval keys under `data:`:

```yaml
alpaca_fetch_interval_seconds: 180    # 3 minutes — Alpaca only
candle_cycle_interval_seconds: 300    # 5 minutes — TA + stop-loss patrol
trade_cycle_interval_seconds: 900     # 15 minutes — AI decision + execution
```

Remove or comment out `news_fetch_interval_seconds` and `cycle_interval_seconds` since they are replaced by the above. Keep `global_news_fetch_interval_seconds` as the interval for the full NewsAPI+GDELT fetch (15 min is fine).

---

## 7. Update startup logging (main.py)

Update the startup log block to reflect the new cycle structure:

```
Alpaca news:   every 3 min
Candle/TA:     every 5 min
Full news:     every 15 min
Trade decision: every 15 min (+ immediately on spike)
Spike cooldown: 4 min
```

---

## Important constraints

- Do not change `ai_engine.py`, `sentiment.py`, `technical.py`, `executor.py`, `risk_manager.py`, or `portfolio.py` — all changes are confined to `main.py`, `news_data.py`, and `config.yaml`.
- All existing error handling patterns (try/except with logger.warning/error) must be preserved.
- The EOD summary job at 21:05 UTC stays exactly as-is.
- The dashboard `update_state` call must happen at the end of every job that modifies `state.signals` or `state.sentiment`.
- `max_instances=1, coalesce=True` must be set on all four scheduler jobs to prevent overlapping runs.
