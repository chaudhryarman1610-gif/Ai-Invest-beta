# Product Requirements Document
## AI Trading Bot — "AI Trade Beta"

**Version:** 1.0
**Date:** 2026-03-11
**Author:** Arman
**Status:** Draft — Paper Trading Phase

---

## 1. Overview

### 1.1 Product Summary

An AI-powered autonomous trading agent that combines full-spectrum technical analysis with real-time news and social sentiment to make confident, rule-governed trade decisions on Gold (GLD) and the S&P500 (SPY). The bot executes trades through Alpaca's brokerage API, starting with paper trading. A live dashboard and notification system provide full transparency into the bot's reasoning and activity.

### 1.2 Goals

- Build an autonomous agent that monitors markets 24/7 and makes trade decisions without manual input.
- Combine every major technical indicator with multi-source sentiment analysis to form a holistic market view.
- Only execute trades when AI confidence exceeds 70%, with position size scaled to confidence level.
- Never exceed a 5% daily drawdown of total portfolio value.
- Provide a real-time dashboard and notification system for full monitoring.

### 1.3 Non-Goals (Phase 1)

- Live/real-money trading (paper trading only in Phase 1).
- Assets beyond GLD (Gold ETF) and SPY (S&P500 ETF).
- Options, futures, or leveraged instruments.
- Mobile app.
- Backtesting engine (can be added in Phase 2).

---

## 2. System Architecture

```
┌─────────────────────────────────────────────────────────┐
│                     DATA LAYER                          │
│  Market Data (Alpaca)  │  News  │  Social (X/Twitter)  │
└────────────┬───────────┴───┬────┴──────────┬───────────┘
             │               │               │
┌────────────▼───────────────▼───────────────▼───────────┐
│                   ANALYSIS LAYER                        │
│   Technical Indicators   │   Sentiment Scoring         │
│   (5min / 1hr / Daily)   │   (News + Global + Social)  │
└────────────────────────┬────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────┐
│                  AI DECISION ENGINE                     │
│   Claude API — weighs TA signals + sentiment            │
│   Outputs: direction, confidence score, rationale       │
│   Threshold: only acts if confidence ≥ 70%             │
└────────────────────────┬────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────┐
│               RISK MANAGEMENT LAYER                     │
│   Position sizing  │  Daily loss cap  │  Stop-loss      │
└────────────────────────┬────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────┐
│                  EXECUTION LAYER                        │
│            Alpaca Trading API (Paper Mode)              │
└────────────────────────┬────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────┐
│              MONITORING & NOTIFICATION LAYER            │
│      Dashboard (FastAPI + React)  │  Telegram / Email   │
└─────────────────────────────────────────────────────────┘
```

---

## 3. APIs & External Services

### 3.1 Broker & Market Data

| Service | Purpose | Cost |
|---------|---------|------|
| **Alpaca Markets** | Paper/live trading execution + market data (OHLCV) | Free (paper trading) |
| **Alpaca News API** | Curated financial news feed (Benzinga, Bloomberg) | Included with Alpaca |

### 3.2 News & Sentiment

| Service | Purpose | Cost |
|---------|---------|------|
| **NewsAPI.org** | Broad financial + global news (war, politics, macro) | Free tier (100 req/day) / $449/mo paid |
| **GDELT Project** | Global events database — geopolitical risk, conflict data | Free, open |
| **X (Twitter) API** | Social sentiment on markets, gold, S&P500 | Basic tier ~$100/mo |

### 3.3 AI Decision Engine

| Service | Purpose | Cost |
|---------|---------|------|
| **Anthropic Claude API** | Core reasoning: weighs all signals, outputs confidence score + rationale | Pay-per-token |

### 3.4 Notifications

| Service | Purpose | Cost |
|---------|---------|------|
| **Telegram Bot API** | Real-time trade alerts and daily summaries | Free |

---

## 4. Technical Stack

| Layer | Technology |
|-------|-----------|
| Language | Python 3.11+ |
| Technical Analysis | `pandas-ta` (50+ indicators out of the box) |
| Data Handling | `pandas`, `numpy` |
| API Clients | `alpaca-trade-api`, `requests`, `tweepy` |
| AI Engine | `anthropic` Python SDK |
| Backend / Dashboard API | `FastAPI` |
| Dashboard Frontend | React + TailwindCSS |
| Database (logs) | SQLite (dev) → PostgreSQL (prod) |
| Scheduler | `APScheduler` |
| Notifications | `python-telegram-bot` |
| Environment Config | `python-dotenv` |

---

## 5. Functional Requirements

### 5.1 Market Data Collection

| ID | Requirement |
|----|-------------|
| F-01 | Fetch OHLCV candles for GLD and SPY at 5-minute, 1-hour, and daily intervals. |
| F-02 | Data is fetched from Alpaca on a rolling basis before each analysis cycle. |
| F-03 | Data is stored in-memory during a session; historical data pulled on startup. |

### 5.2 Technical Analysis

| ID | Requirement |
|----|-------------|
| F-04 | Compute all major indicator categories on each timeframe: trend (SMA, EMA, MACD, ADX, Ichimoku), momentum (RSI, Stochastic, CCI, Williams %R), volatility (Bollinger Bands, ATR, Keltner Channels), volume (OBV, VWAP, MFI, CMF), and pattern recognition (engulfing, doji, hammer, etc.). |
| F-05 | Each indicator produces a directional signal: `BUY`, `SELL`, or `NEUTRAL`. |
| F-06 | Signals are aggregated across timeframes into a structured summary passed to the AI engine. |
| F-07 | If signals across the 5min, 1hr, and daily candles align in the same direction, this is flagged as a "high-confluence" condition and weighted more heavily. |

### 5.3 News & Sentiment Analysis

| ID | Requirement |
|----|-------------|
| F-08 | Fetch financial news related to Gold and S&P500 every 15 minutes from Alpaca News and NewsAPI. |
| F-09 | Fetch global news (geopolitical events, war, political developments) from NewsAPI and GDELT every 30 minutes. |
| F-10 | Fetch recent X/Twitter posts about Gold and S&P500 from relevant accounts and hashtags every 15 minutes. |
| F-11 | Each news/social item is scored for sentiment (positive/negative/neutral) and estimated market impact (low/medium/high) before being passed to the AI engine. |

### 5.4 AI Decision Engine

| ID | Requirement |
|----|-------------|
| F-12 | The AI engine receives: TA signal summary (all indicators, all timeframes), news sentiment summary, social sentiment summary, current portfolio state, and open positions. |
| F-13 | The AI outputs: trade direction (BUY/SELL/HOLD), asset (GLD or SPY), confidence score (0–100%), and a plain-language rationale. |
| F-14 | **No trade is executed if confidence < 70%.** |
| F-15 | The AI re-evaluates both assets on every 5-minute cycle. |
| F-16 | The AI rationale is logged for every decision cycle, including HOLD decisions. |

### 5.5 Risk Management

| ID | Requirement |
|----|-------------|
| F-17 | **Daily loss cap:** If total portfolio value drops 5% from the day's opening value, all trading halts for the rest of the trading day. |
| F-18 | **Position sizing by confidence:** Confidence 60–79% → 10% of portfolio per trade. Confidence ≥ 80% → 20–30% of portfolio per trade. |
| F-19 | **Stop-loss:** Every position is entered with an automatic stop-loss of 2% below entry price. |
| F-20 | **Max open positions:** No more than 2 concurrent open positions (one per asset). |
| F-21 | **No overlapping trades:** Bot will not open a new position in an asset if one is already open. |

### 5.6 Trade Execution

| ID | Requirement |
|----|-------------|
| F-22 | Trades are executed via Alpaca's paper trading API. |
| F-23 | Both market orders (day trades) and limit orders (swing trades) are supported. |
| F-24 | All orders include a take-profit and stop-loss bracket where supported by Alpaca. |
| F-25 | Executed trades are logged immediately to the database with full context. |

### 5.7 Dashboard

| ID | Requirement |
|----|-------------|
| F-26 | A real-time web dashboard shows: current portfolio value, open positions, today's P&L, win/loss ratio, and a live feed of AI decisions with rationale. |
| F-27 | A trade history table shows all past trades with entry, exit, P&L, and AI confidence at the time of the trade. |
| F-28 | A sentiment panel shows the current news and social sentiment score for each asset. |
| F-29 | A technical signals panel shows the current TA signal summary per asset per timeframe. |
| F-30 | Dashboard auto-refreshes every 30 seconds. |

### 5.8 Notifications

| ID | Requirement |
|----|-------------|
| F-31 | Telegram notification sent on: trade opened, trade closed, daily loss cap triggered, and daily summary (end of day). |
| F-32 | Notification includes: asset, direction, confidence score, position size, and one-line rationale. |

---

## 6. Project File Structure

```
ai-trade-beta/
├── src/
│   ├── data/
│   │   ├── market_data.py       # Alpaca OHLCV fetcher
│   │   ├── news_data.py         # NewsAPI + GDELT + Alpaca News
│   │   └── social_data.py       # X/Twitter fetcher
│   ├── analysis/
│   │   ├── technical.py         # All TA indicators via pandas-ta
│   │   ├── sentiment.py         # Sentiment scoring for news + social
│   │   └── ai_engine.py         # Claude API — decision logic
│   ├── trading/
│   │   ├── executor.py          # Alpaca order placement
│   │   ├── risk_manager.py      # Position sizing, daily loss cap
│   │   └── portfolio.py         # Portfolio state tracking
│   ├── dashboard/
│   │   ├── app.py               # FastAPI backend
│   │   ├── frontend/            # React dashboard
│   │   └── templates/
│   └── utils/
│       ├── logger.py            # Structured logging to DB
│       └── notifier.py          # Telegram notifications
├── config/
│   └── config.yaml              # Timeframes, thresholds, assets
├── logs/                        # Log files
├── tests/                       # Unit tests
├── docs/
│   └── PRD.md                   # This document
├── .env                         # API keys (never commit this)
├── requirements.txt
└── main.py                      # Entry point / scheduler
```

---

## 7. Build Order (Recommended)

The project should be built in this sequence, with paper trading validation at each step:

| Phase | Component | Goal |
|-------|-----------|------|
| **1** | Market data + Alpaca connection | Confirm live data is flowing |
| **2** | Technical analysis layer | All indicators computing correctly |
| **3** | News + sentiment layer | Headlines being scored correctly |
| **4** | AI decision engine | Claude producing valid confidence scores |
| **5** | Risk manager + executor | Safe paper trades being placed |
| **6** | Logger + database | All decisions and trades being stored |
| **7** | Dashboard | Live visibility into the bot |
| **8** | Notifications | Telegram alerts working |
| **9** | Integration testing | Full end-to-end run in paper mode |

---

## 8. API Keys Needed (collect before starting)

- [ ] Alpaca API Key + Secret (paper trading account)
- [ ] Anthropic Claude API Key
- [ ] NewsAPI Key
- [ ] X/Twitter API Bearer Token
- [ ] Telegram Bot Token + Chat ID

---

## 9. Success Criteria (Paper Trading Phase)

- [ ] Bot runs autonomously for 5+ days without crashing.
- [ ] All trades have a logged AI rationale and confidence score.
- [ ] Daily loss cap triggers correctly in testing.
- [ ] Dashboard displays accurate real-time data.
- [ ] Telegram notifications fire on every trade.
- [ ] Win rate > 50% over 30+ paper trades.

---

*End of Document*
