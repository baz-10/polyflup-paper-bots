import sqlite3
import datetime

db = "paper_trades.db"
conn = sqlite3.connect(db)
conn.row_factory = sqlite3.Row
cursor = conn.cursor()

time_threshold = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=30)).isoformat()
cursor.execute("SELECT slug, edge, sum_price, volume, timestamp FROM weather_arb_signals WHERE timestamp >= ? ORDER BY edge DESC LIMIT 3", (time_threshold,))
rows = cursor.fetchall()

if len(rows) == 0:
    print("NO_REPLY")
else:
    for r in rows:
        print(f"- {r['slug']} | Edge {r['edge']:.2f}% | Sum: {r['sum_price']:.4f} | Vol: ${r['volume']:.2f}")
