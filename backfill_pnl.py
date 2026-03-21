#!/usr/bin/env python3
"""
Backfill dollar P&L for existing resolved predictions.
"""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "paper_trades.db"

def backfill_pnl():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    # Get all resolved predictions with outcome
    c.execute("""
        SELECT id, prediction, outcome, poly_price_up, poly_price_down, bet_amount
        FROM predictions 
        WHERE outcome IS NOT NULL AND dollar_pnl = 0.0
    """)
    
    trades = c.fetchall()
    
    print(f"Found {len(trades)} trades to backfill")
    
    total_pnl = 0.0
    
    for trade_id, prediction, outcome, up_price, down_price, bet_amount in trades:
        dollar_pnl = 0.0
        
        if prediction == "UP" and outcome == "UP":
            # Won: bought at up_price
            dollar_pnl = bet_amount * (1.0 / up_price - 1) if up_price > 0 else 0
        elif prediction == "DOWN" and outcome == "DOWN":
            # Won: bought at down_price
            dollar_pnl = bet_amount * (1.0 / down_price - 1) if down_price > 0 else 0
        elif prediction in ["UP", "DOWN"] and outcome in ["UP", "DOWN"] and prediction != outcome:
            # Lost
            dollar_pnl = -bet_amount
        
        c.execute("UPDATE predictions SET dollar_pnl = ? WHERE id = ?", (dollar_pnl, trade_id))
        total_pnl += dollar_pnl
        
        status = "✅ WIN" if dollar_pnl > 0 else "❌ LOSS" if dollar_pnl < 0 else "⚪ PUSH"
        print(f"{status} ID={trade_id} {prediction} → {outcome} | ${dollar_pnl:+.2f}")
    
    # Update portfolio balance
    c.execute("SELECT starting_balance FROM portfolio LIMIT 1")
    starting = c.fetchone()[0]
    new_balance = starting + total_pnl
    
    c.execute("UPDATE portfolio SET current_balance = ?", (new_balance,))
    
    conn.commit()
    conn.close()
    
    print(f"\n✅ Backfilled {len(trades)} trades")
    print(f"💰 Total P&L: ${total_pnl:+.2f}")
    print(f"📊 Balance: ${starting:.2f} → ${new_balance:.2f}")
    
if __name__ == "__main__":
    backfill_pnl()
