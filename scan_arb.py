#!/usr/bin/env python3
"""
Standalone near-expiry arbitrage scanner (no credentials needed)
"""
import requests
from datetime import datetime, timezone

SYMBOLS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "XRP": "XRPUSDT"}
GAMMA_API = "https://gamma-api.polymarket.com"
BINANCE_API = "https://api.binance.com/api/v3"

def get_binance_price(symbol):
    """Get current Binance spot price"""
    try:
        r = requests.get(f"{BINANCE_API}/ticker/price?symbol={symbol}", timeout=5)
        return float(r.json()['price'])
    except:
        return None

def get_15min_markets():
    """Get all active 15-min crypto markets"""
    try:
        r = requests.get(f"{GAMMA_API}/markets", timeout=10)
        markets = r.json()
        
        # Filter for 15-min crypto markets
        filtered = []
        for m in markets:
            if not m.get('question'):
                continue
            q = m['question'].lower()
            if '15 minute' not in q and '15-minute' not in q:
                continue
            
            for sym in SYMBOLS:
                if sym.lower() in q:
                    m['crypto'] = sym
                    filtered.append(m)
                    break
        
        return filtered
    except Exception as e:
        print(f"❌ Error fetching markets: {e}")
        return []

def scan_opportunities():
    """Scan for arbitrage opportunities"""
    print("🔍 Scanning Polymarket 15-min markets...\n")
    
    # Get all markets
    markets = get_15min_markets()
    if not markets:
        print("  ℹ️  No active 15-minute markets found\n")
        return
    
    print(f"  Found {len(markets)} active 15-minute markets\n")
    
    opportunities = []
    
    for market in markets:
        try:
            symbol = market['crypto']
            binance_symbol = SYMBOLS[symbol]
            
            # Get spot price
            spot = get_binance_price(binance_symbol)
            if not spot:
                continue
            
            # Check expiry
            end_time = datetime.fromisoformat(market['end_date'].replace('Z', '+00:00'))
            now = datetime.now(timezone.utc)
            seconds_left = (end_time - now).total_seconds()
            
            # Only near-expiry
            if seconds_left < 0 or seconds_left > 120:
                continue
            
            # Get reference price (start of window)
            ref_price = None
            for token in market.get('tokens', []):
                if 'metadata' in token and 'reference_price' in token['metadata']:
                    ref_price = float(token['metadata']['reference_price'])
                    break
            
            if not ref_price:
                continue
            
            # Calculate price change
            price_change_pct = ((spot - ref_price) / ref_price) * 100
            
            if abs(price_change_pct) < 0.5:
                continue  # Not certain enough
            
            likely_outcome = "UP" if price_change_pct > 0.5 else "DOWN"
            certainty = min(abs(price_change_pct) * 20, 99)
            
            # Get orderbook for the likely outcome token
            token_idx = 0 if likely_outcome == "UP" else 1
            if len(market.get('tokens', [])) <= token_idx:
                continue
                
            token_id = market['tokens'][token_idx]['token_id']
            
            try:
                book = requests.get(f"{GAMMA_API}/book?token_id={token_id}", timeout=5).json()
                if not book.get('asks'):
                    continue
                
                best_ask = float(book['asks'][-1]['price'])
                
                # Check if underpriced
                if best_ask < 0.80:
                    edge_pct = ((0.98 - best_ask) / best_ask) * 100
                    
                    opportunities.append({
                        'symbol': symbol,
                        'outcome': likely_outcome,
                        'certainty': certainty,
                        'price': best_ask,
                        'edge': edge_pct,
                        'seconds': int(seconds_left),
                        'change': price_change_pct
                    })
            except:
                pass
                
        except Exception as e:
            pass
    
    # Display results
    if not opportunities:
        print("  ℹ️  No arbitrage opportunities at this moment")
        print("     (Need markets <2 min from expiry with mispricing)\n")
    else:
        print(f"  🎯 Found {len(opportunities)} OPPORTUNITY(IES)!\n")
        for opp in opportunities:
            print(f"  {'🟢' if opp['outcome'] == 'UP' else '🔴'} {opp['symbol']} {opp['outcome']}")
            print(f"     Certainty: {opp['certainty']:.0f}% | Price: ${opp['price']:.3f} | Edge: {opp['edge']:.1f}%")
            print(f"     Time left: {opp['seconds']}s | Move: {opp['change']:+.2f}%")
            print()
            print(f"     📊 Paper trade simulation ($10 bet):")
            shares = 10 / opp['price']
            profit = (shares * 0.98) - 10
            print(f"        Buy {shares:.1f} shares @ ${opp['price']:.3f}")
            print(f"        Sell @ $0.98 → ${profit:.2f} profit ({profit/10*100:.1f}%)\n")

if __name__ == "__main__":
    print("=" * 70)
    print("🎰 NEAR-EXPIRY ARBITRAGE SCANNER")
    print("=" * 70)
    print(f"Time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n")
    
    scan_opportunities()
    
    print("=" * 70)
    print("💡 Tip: Most opportunities appear during US market hours (14:00-21:00 UTC)")
    print("=" * 70)
