#!/usr/bin/env python3
"""
Signal Tracker - Paper trading mode for PolyFlup
Watches markets, logs predictions, tracks outcomes WITHOUT placing trades.

Strategy: FOLLOW the combined signals
- Signal says UP → We bet UP
- Signal says DOWN → We bet DOWN
"""

import os
import sys
import json
import time
import sqlite3
import requests
from datetime import datetime, timezone, timedelta
from pathlib import Path

# Suppress SSL warning
import warnings
warnings.filterwarnings('ignore')

# Constants
BINANCE_API = "https://api.binance.com/api/v3"
GAMMA_API = "https://gamma-api.polymarket.com"
SYMBOLS = ["XRP", "SOL"]  # Focused strategy: only profitable coins
CHECK_INTERVAL = 30  # seconds between checks
DB_PATH = Path(__file__).parent / "paper_trades.db"

# --- Sharpening tweaks (paper mode) ---
# 1) Skip low-conviction signals (reduces churn/noise)
MIN_CONFIDENCE_TO_BET = float(os.getenv("MIN_CONFIDENCE_TO_BET", "0.25"))
MIN_SIGNAL_GAP = float(os.getenv("MIN_SIGNAL_GAP", "0.10"))  # |up_score - down_score|

# 2) Avoid illiquid markets (volume is a coarse proxy)
MIN_MARKET_VOLUME = float(os.getenv("MIN_MARKET_VOLUME", "2000"))

# 3) Risk/exposure control: cap total open stake vs equity
MAX_OPEN_STAKE_PCT_EQUITY = float(os.getenv("MAX_OPEN_STAKE_PCT_EQUITY", "0.60"))

# 4) Bet sizing: scale with confidence (keeps size down in marginal cases)
MIN_BET_MULT = float(os.getenv("MIN_BET_MULT", "0.6"))
MAX_BET_MULT = float(os.getenv("MAX_BET_MULT", "1.4"))


def init_db():
    """Initialize SQLite database for tracking predictions."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS predictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            symbol TEXT,
            market_slug TEXT,
            window_end TEXT,
            prediction TEXT,
            confidence REAL,
            poly_price_up REAL,
            poly_price_down REAL,
            binance_price REAL,
            momentum_score REAL,
            momentum_dir TEXT,
            flow_score REAL,
            flow_dir TEXT,
            outcome TEXT,
            outcome_price REAL,
            pnl_simulated REAL,
            resolved INTEGER DEFAULT 0,
            bet_amount REAL DEFAULT 5.0,
            dollar_pnl REAL DEFAULT 0.0
        )
    """)
    
    # Add columns if they don't exist (for existing DBs)
    try:
        c.execute("ALTER TABLE predictions ADD COLUMN bet_amount REAL DEFAULT 5.0")
    except:
        pass
    try:
        c.execute("ALTER TABLE predictions ADD COLUMN dollar_pnl REAL DEFAULT 0.0")
    except:
        pass
    
    # Portfolio tracking
    c.execute("""
        CREATE TABLE IF NOT EXISTS portfolio (
            id INTEGER PRIMARY KEY,
            starting_balance REAL DEFAULT 100.0,
            current_balance REAL DEFAULT 100.0,
            bet_percent REAL DEFAULT 5.0,
            cash_model TEXT DEFAULT 'legacy',
            updated_at TEXT
        )
    """)
    
    # Add column if it doesn't exist (for existing DBs)
    try:
        c.execute("ALTER TABLE portfolio ADD COLUMN cash_model TEXT DEFAULT 'legacy'")
    except:
        pass

    # Initialize portfolio if empty
    c.execute("SELECT COUNT(*) FROM portfolio")
    if c.fetchone()[0] == 0:
        c.execute(
            "INSERT INTO portfolio (starting_balance, current_balance, cash_model, updated_at) VALUES (100.0, 100.0, 'reserved', ?)",
            (datetime.now(timezone.utc).isoformat(),),
        )

    # One-time migration from legacy balance model (did not reserve stake) to reserved-cash model.
    # Legacy model:
    #   current_balance = starting_balance + SUM(resolved dollar_pnl)
    # Reserved model:
    #   current_balance = starting_balance + SUM(resolved dollar_pnl) - SUM(unresolved bet_amount)
    c.execute("SELECT starting_balance, current_balance, cash_model FROM portfolio LIMIT 1")
    row = c.fetchone()
    if row:
        starting_balance, current_balance, cash_model = row
        if cash_model != 'reserved':
            c.execute("SELECT COALESCE(SUM(dollar_pnl), 0) FROM predictions WHERE resolved = 1 AND prediction != 'NEUTRAL'")
            realized_pnl = c.fetchone()[0] or 0.0
            c.execute("SELECT COALESCE(SUM(bet_amount), 0) FROM predictions WHERE resolved = 0 AND prediction != 'NEUTRAL'")
            open_stake = c.fetchone()[0] or 0.0

            legacy_balance_expected = float(starting_balance) + float(realized_pnl)

            # Only migrate if it looks like we're still on the legacy formula.
            if abs(float(current_balance) - legacy_balance_expected) < 0.01:
                new_balance = legacy_balance_expected - float(open_stake)
                c.execute(
                    "UPDATE portfolio SET current_balance = ?, cash_model = 'reserved', updated_at = ?",
                    (new_balance, datetime.now(timezone.utc).isoformat()),
                )
            else:
                # If it's already been manually adjusted or diverged, just mark as reserved so we don't keep shifting it.
                c.execute(
                    "UPDATE portfolio SET cash_model = 'reserved', updated_at = ?",
                    (datetime.now(timezone.utc).isoformat(),),
                )

    conn.commit()
    return conn

def get_binance_klines(symbol: str, interval: str = "15m", limit: int = 10):
    """Fetch recent klines from Binance."""
    try:
        pair = f"{symbol}USDT"
        url = f"{BINANCE_API}/klines?symbol={pair}&interval={interval}&limit={limit}"
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"[{symbol}] Binance klines error: {e}")
        return []

def get_binance_price(symbol: str) -> float:
    """Get current Binance price."""
    try:
        pair = f"{symbol}USDT"
        url = f"{BINANCE_API}/ticker/price?symbol={pair}"
        r = requests.get(url, timeout=10)
        return float(r.json()["price"])
    except:
        return 0.0

def calculate_momentum(klines) -> dict:
    """Calculate price momentum from klines."""
    if len(klines) < 5:
        return {"direction": "NEUTRAL", "strength": 0.0, "velocity": 0.0}
    
    closes = [float(k[4]) for k in klines]
    
    # Simple momentum: compare recent vs older prices
    recent_avg = sum(closes[-3:]) / 3
    older_avg = sum(closes[:3]) / 3
    
    velocity = (recent_avg - older_avg) / older_avg if older_avg else 0
    
    if velocity > 0.001:
        direction = "UP"
    elif velocity < -0.001:
        direction = "DOWN"
    else:
        direction = "NEUTRAL"
    
    strength = min(abs(velocity) * 100, 1.0)  # Scale to 0-1
    
    return {
        "direction": direction,
        "strength": strength,
        "velocity": velocity * 100
    }

def calculate_order_flow(symbol: str) -> dict:
    """Analyze recent trades for buy/sell pressure."""
    try:
        pair = f"{symbol}USDT"
        url = f"{BINANCE_API}/trades?symbol={pair}&limit=100"
        r = requests.get(url, timeout=10)
        trades = r.json()
        
        buy_vol = sum(float(t["qty"]) for t in trades if not t["isBuyerMaker"])
        sell_vol = sum(float(t["qty"]) for t in trades if t["isBuyerMaker"])
        total = buy_vol + sell_vol
        
        buy_pressure = buy_vol / total if total > 0 else 0.5
        
        return {
            "buy_pressure": buy_pressure,
            "direction": "UP" if buy_pressure > 0.55 else "DOWN" if buy_pressure < 0.45 else "NEUTRAL",
            "strength": abs(buy_pressure - 0.5) * 2
        }
    except Exception as e:
        return {"buy_pressure": 0.5, "direction": "NEUTRAL", "strength": 0.0}

def find_active_1h_markets():
    """Find currently active 1H Up/Down markets by checking known slug patterns."""
    markets = []
    
    # Get current time in ET (UTC-5)
    now_utc = datetime.now(timezone.utc)
    et_offset = timedelta(hours=-5)
    now_et = now_utc + et_offset
    
    current_hour = now_et.hour
    
    # Only check next 4 hours (much faster)
    hours_to_check = [(current_hour + i) % 24 for i in range(4)]
    
    for symbol in SYMBOLS:
        symbol_name = {
            "BTC": "bitcoin",
            "ETH": "ethereum", 
            "SOL": "solana",
            "XRP": "xrp"
        }.get(symbol, symbol.lower())
        
        for hour in hours_to_check:
            # Handle day rollover
            if hour < current_hour:
                check_date = now_et + timedelta(days=1)
            else:
                check_date = now_et
            
            month_name = check_date.strftime("%B").lower()
            day = check_date.day
            
            if hour == 0:
                hour_str = "12am"
            elif hour < 12:
                hour_str = f"{hour}am"
            elif hour == 12:
                hour_str = "12pm"
            else:
                hour_str = f"{hour-12}pm"
            
            slug = f"{symbol_name}-up-or-down-{month_name}-{day}-{hour_str}-et"
            
            try:
                url = f"{GAMMA_API}/events/slug/{slug}"
                r = requests.get(url, timeout=5)
                
                if r.status_code == 200:
                    event = r.json()
                    
                    # Check if active and not closed
                    if event.get("active") and not event.get("closed"):
                        end_date = event.get("endDate", "")
                        
                        # Only include if ends in the future
                        if end_date:
                            end_dt = datetime.fromisoformat(end_date.replace("Z", "+00:00"))
                            if end_dt > now_utc:
                                market_data = event.get("markets", [{}])[0]
                                prices = json.loads(market_data.get("outcomePrices", "[0.5, 0.5]"))
                                
                                markets.append({
                                    "symbol": symbol,
                                    "title": event.get("title", ""),
                                    "slug": slug,
                                    "end_date": end_date,
                                    "up_price": float(prices[0]),
                                    "down_price": float(prices[1]) if len(prices) > 1 else 1 - float(prices[0]),
                                    "volume": float(market_data.get("volume", 0))
                                })
            except:
                pass
    
    return markets

def calculate_signals(symbol: str, poly_up_price: float) -> dict:
    """Calculate all trading signals for a symbol."""
    # Get Binance data
    klines = get_binance_klines(symbol)
    current_price = get_binance_price(symbol)
    
    # Calculate indicators
    momentum = calculate_momentum(klines)
    order_flow = calculate_order_flow(symbol)
    
    # Simple divergence: Poly price vs Binance momentum
    poly_implied_up = poly_up_price
    binance_bullish = momentum["direction"] == "UP"
    
    divergence = 0.0
    if binance_bullish and poly_implied_up < 0.5:
        divergence = 0.5 - poly_implied_up  # Poly underpricing UP
    elif not binance_bullish and poly_implied_up > 0.5:
        divergence = poly_implied_up - 0.5  # Poly overpricing UP
    
    # Weighted confidence calculation (simplified PolyFlup)
    weights = {
        "momentum": 0.35,
        "order_flow": 0.25,
        "divergence": 0.20,
        "poly_momentum": 0.20
    }
    
    up_score = 0.0
    down_score = 0.0
    
    # Momentum contribution
    if momentum["direction"] == "UP":
        up_score += momentum["strength"] * weights["momentum"]
    elif momentum["direction"] == "DOWN":
        down_score += momentum["strength"] * weights["momentum"]
    
    # Order flow contribution
    if order_flow["direction"] == "UP":
        up_score += order_flow["strength"] * weights["order_flow"]
    elif order_flow["direction"] == "DOWN":
        down_score += order_flow["strength"] * weights["order_flow"]
    
    # Divergence contribution (bet against Poly if Binance disagrees)
    if divergence > 0.05:
        if binance_bullish:
            up_score += divergence * weights["divergence"] * 2
        else:
            down_score += divergence * weights["divergence"] * 2
    
    # Determine prediction (FOLLOW THE SIGNALS)
    if up_score > down_score and up_score > 0.15:
        prediction = "UP"
        confidence = min(up_score, 0.85)
    elif down_score > up_score and down_score > 0.15:
        prediction = "DOWN"
        confidence = min(down_score, 0.85)
    else:
        prediction = "NEUTRAL"
        confidence = 0.0
    
    signal_gap = abs(up_score - down_score)

    return {
        "prediction": prediction,
        "confidence": confidence,
        "momentum": momentum,
        "order_flow": order_flow,
        "divergence": divergence,
        "binance_price": current_price,
        "up_score": up_score,
        "down_score": down_score,
        "signal_gap": signal_gap,
    }

def log_prediction(conn, market: dict, signals: dict):
    """Log a prediction to the database.

    Paper-trading cash model:
    - We *reserve* stake up front by deducting bet_amount from portfolio.current_balance.
    - When the market resolves, we add back the payout (0 on loss, bet_amount/price on win).
    This prevents open exposure from exceeding available cash.
    """
    c = conn.cursor()

    # Determine bet sizing
    c.execute("SELECT current_balance, bet_percent FROM portfolio LIMIT 1")
    row = c.fetchone()
    current_balance, bet_percent = row if row else (100.0, 5.0)

    base_bet = max(0.0, float(current_balance) * float(bet_percent) / 100.0)

    # Scale bet with confidence (paper-mode proxy for "only size up when edge is clear")
    conf = float(signals.get("confidence", 0.0) or 0.0)
    # Map confidence into a bounded multiplier band
    # Example: conf=0.25 → ~0.6x, conf=0.50 → ~1.0x, conf=0.85 → ~1.4x
    mult = MIN_BET_MULT + (MAX_BET_MULT - MIN_BET_MULT) * min(conf / 0.85, 1.0)
    bet_amount = round(base_bet * mult, 2)

    # Keep bets sensible
    if bet_amount < 1.0:
        bet_amount = 1.0

    # Exposure cap: don't reserve beyond a fraction of equity
    c.execute("SELECT COALESCE(SUM(bet_amount), 0) FROM predictions WHERE resolved = 0 AND prediction != 'NEUTRAL'")
    open_stake = float(c.fetchone()[0] or 0.0)
    equity = float(current_balance) + open_stake
    if equity > 0 and (open_stake + bet_amount) > (MAX_OPEN_STAKE_PCT_EQUITY * equity):
        return None

    # Do not place a paper bet if we don't have the cash available
    if float(current_balance) < bet_amount:
        return None

    # Reserve stake now
    new_balance = float(current_balance) - bet_amount
    c.execute(
        "UPDATE portfolio SET current_balance = ?, updated_at = ?",
        (new_balance, datetime.now(timezone.utc).isoformat()),
    )

    c.execute("""
        INSERT INTO predictions 
        (timestamp, symbol, market_slug, window_end, prediction, confidence,
         poly_price_up, poly_price_down, binance_price, 
         momentum_score, momentum_dir, flow_score, flow_dir, bet_amount)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        datetime.now(timezone.utc).isoformat(),
        market["symbol"],
        market["slug"],
        market["end_date"],
        signals["prediction"],
        signals["confidence"],
        market["up_price"],
        market["down_price"],
        signals["binance_price"],
        signals["momentum"]["strength"],
        signals["momentum"]["direction"],
        signals["order_flow"]["strength"],
        signals["order_flow"]["direction"],
        bet_amount,
    ))

    conn.commit()
    return c.lastrowid

def check_outcomes(conn):
    """Check and update outcomes for resolved markets."""
    c = conn.cursor()
    c.execute("""
        SELECT id, symbol, market_slug, window_end, prediction, confidence, 
               poly_price_up, poly_price_down, bet_amount
        FROM predictions 
        WHERE resolved = 0 AND window_end < ?
    """, (datetime.now(timezone.utc).isoformat(),))
    
    pending = c.fetchall()
    
    for pred in pending:
        pred_id, symbol, slug, window_end, prediction, confidence, up_price, down_price, bet_amount = pred
        
        # Try to get market outcome
        try:
            url = f"{GAMMA_API}/events/slug/{slug}"
            r = requests.get(url, timeout=10)
            event = r.json()
            
            markets = event.get("markets", [])
            if markets:
                market = markets[0]
                # Check if resolved
                if market.get("closed"):
                    prices = market.get("outcomePrices", "[]")
                    if isinstance(prices, str):
                        prices = json.loads(prices)
                    
                    # Outcome: if UP price is 1.0, UP won; if 0.0, DOWN won
                    up_final = float(prices[0]) if prices else 0.5
                    
                    if up_final > 0.9:
                        outcome = "UP"
                    elif up_final < 0.1:
                        outcome = "DOWN"
                    else:
                        outcome = "UNKNOWN"
                    
                    # Cash / P&L model:
                    # - Stake was reserved (deducted) at placement time.
                    # - On resolution we credit the *payout* (0 on loss, stake/price on win).
                    # - dollar_pnl stores profit = payout - stake.
                    payout = 0.0
                    pnl_pct = 0.0

                    if prediction == "UP" and outcome == "UP":
                        payout = (bet_amount / up_price) if up_price > 0 else 0.0
                        pnl_pct = (1.0 - up_price) / up_price * 100 if up_price > 0 else 0.0
                    elif prediction == "DOWN" and outcome == "DOWN":
                        payout = (bet_amount / down_price) if down_price > 0 else 0.0
                        pnl_pct = (1.0 - down_price) / down_price * 100 if down_price > 0 else 0.0
                    elif prediction in ["UP", "DOWN"] and outcome in ["UP", "DOWN"] and prediction != outcome:
                        payout = 0.0
                        pnl_pct = -100.0

                    dollar_pnl = payout - bet_amount
                    
                    # Update prediction with outcome and P&L.
                    # IMPORTANT: guard against concurrent workers double-crediting the portfolio.
                    c.execute("""
                        UPDATE predictions
                        SET resolved = 1, outcome = ?, outcome_price = ?,
                            pnl_simulated = ?, dollar_pnl = ?
                        WHERE id = ? AND resolved = 0
                    """, (outcome, up_final, pnl_pct, dollar_pnl, pred_id))

                    if c.rowcount == 1:
                        # Only credit the portfolio if we were the worker that successfully
                        # transitioned this prediction from unresolved -> resolved.
                        c.execute("SELECT current_balance FROM portfolio LIMIT 1")
                        current_balance = c.fetchone()[0]
                        # Credit payout (stake was already reserved)
                        new_balance = float(current_balance) + float(payout)
                        c.execute(
                            "UPDATE portfolio SET current_balance = ?, updated_at = ?",
                            (new_balance, datetime.now(timezone.utc).isoformat()),
                        )

                        conn.commit()

                        emoji = "✅" if prediction == outcome else "❌"
                        print(
                            f"{emoji} [{symbol}] {prediction} @ {confidence:.1%} → {outcome} | ${dollar_pnl:+.2f} (Balance: ${new_balance:.2f})"
                        )
                    else:
                        # Someone else already resolved it.
                        conn.commit()
        except Exception as e:
            pass  # Market not yet resolved or API error

def print_stats(conn):
    """Print performance statistics.

    Shows:
      - Realized performance (resolved bets)
      - Cash/exposure breakdown (available cash vs open stake)
      - Equity = available cash + open stake

    Note: In this paper-trader, stake is reserved at bet placement time.
    """
    c = conn.cursor()

    # Resolved performance
    c.execute(
        """
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN prediction = outcome THEN 1 ELSE 0 END) as wins,
            SUM(CASE WHEN prediction != outcome AND prediction != 'NEUTRAL' THEN 1 ELSE 0 END) as losses,
            AVG(dollar_pnl) as avg_pnl,
            SUM(dollar_pnl) as total_pnl
        FROM predictions 
        WHERE resolved = 1 AND prediction != 'NEUTRAL'
        """
    )
    total, wins, losses, avg_pnl, total_pnl = c.fetchone()

    # Cash / exposure
    c.execute("SELECT starting_balance, current_balance FROM portfolio LIMIT 1")
    portfolio = c.fetchone()
    starting, available_cash = portfolio if portfolio else (100.0, 100.0)

    c.execute("SELECT COALESCE(SUM(bet_amount), 0) FROM predictions WHERE resolved = 0 AND prediction != 'NEUTRAL'")
    open_stake = float(c.fetchone()[0] or 0.0)

    equity = float(available_cash) + open_stake

    if total and total > 0:
        win_rate = (wins / total * 100) if total else 0
        roi_equity = ((equity - starting) / starting * 100) if starting else 0

        print(
            f"\n📊 PERFORMANCE: {wins}/{total} wins ({win_rate:.1f}%) | Avg: ${avg_pnl or 0:.2f} | Realized P&L: ${total_pnl or 0:.2f}"
        )
        print(
            f"💰 CASH/EXPOSURE: Available ${float(available_cash):.2f} | Open stake ${open_stake:.2f} | Equity ${equity:.2f} ({roi_equity:+.1f}% ROI)\n"
        )
    else:
        print(
            f"\n📊 No resolved predictions yet | Available ${float(available_cash):.2f} | Open stake ${open_stake:.2f} | Equity ${equity:.2f}\n"
        )

def main():
    print("🔍 PolyFlup Signal Tracker - Paper Trading Mode")
    print("=" * 50)
    print(f"Tracking: {', '.join(SYMBOLS)}")
    print(f"Database: {DB_PATH}")
    print("=" * 50)
    print()
    
    conn = init_db()
    seen_markets = set()
    
    try:
        while True:
            print(f"⏰ {datetime.now().strftime('%H:%M:%S')} - Scanning markets...")
            
            # Check outcomes for past predictions
            check_outcomes(conn)
            
            # Find active 1H markets
            markets = find_active_1h_markets()
            
            if not markets:
                print("   No active 1H markets found")
            
            for market in markets:
                # Skip if we've already logged this market
                market_key = f"{market['slug']}_{market['end_date']}"
                if market_key in seen_markets:
                    continue
                
                # Calculate signals
                signals = calculate_signals(market["symbol"], market["up_price"])
                
                # Sharpening: only log/"bet" when conviction + separation are decent, and market isn't illiquid
                if (
                    signals["prediction"] != "NEUTRAL"
                    and signals["confidence"] >= MIN_CONFIDENCE_TO_BET
                    and signals.get("signal_gap", 0.0) >= MIN_SIGNAL_GAP
                    and float(market.get("volume", 0) or 0.0) >= MIN_MARKET_VOLUME
                ):
                    pred_id = log_prediction(conn, market, signals)
                    if pred_id:
                        seen_markets.add(market_key)

                        emoji = "🎯"
                        print(
                            f"{emoji} [{market['symbol']}] {signals['prediction']} @ {signals['confidence']:.1%} (gap {signals.get('signal_gap',0):.2f})"
                        )
                        print(
                            f"   Poly: UP={market['up_price']:.2f} DOWN={market['down_price']:.2f} | Vol={market.get('volume',0):.0f}"
                        )
                        print(f"   Binance: ${signals['binance_price']:,.2f}")
                        print(
                            f"   Momentum: {signals['momentum']['direction']} ({signals['momentum']['strength']:.2f})"
                        )
                        print(
                            f"   Flow: {signals['order_flow']['direction']} ({signals['order_flow']['strength']:.2f})"
                        )
                        print(f"   → {market['title']}")
                        print()
            
            # Print stats periodically
            print_stats(conn)
            
            # Wait before next check
            print(f"⏳ Next scan in {CHECK_INTERVAL}s... (Ctrl+C to stop)\n")
            time.sleep(CHECK_INTERVAL)
            
    except KeyboardInterrupt:
        print("\n\n🛑 Stopped. Final stats:")
        print_stats(conn)
        conn.close()

if __name__ == "__main__":
    main()
