# Would copying top Polymarket traders work? (rules fixed before any result)

Research on public history only. No account, no orders, no contact with Polymarket.
Data: `vgregoire/polymarket-users` on Hugging Face (CC-BY 4.0), trades to March 2026.

**Who we copy.** Chosen at the start of each test month using earlier months only:
- `top_pnl`: 20 wallets with the most profit over the previous 3 months.
- `steady`: 20 highest t-statistics of monthly profit over the previous 6 months, needing
  5+ active months and $10,000+ profit in total.
- `random`: 100 wallets picked by hash from those with $10,000+ profit or loss over 3 months (control).
- `worst`: 20 biggest losers over the previous 3 months (contrast).

**When.** July 2025 to March 2026; days 3, 8, 13, 18, 23 and 28 of each month.

**What we copy.** The first moment in a day when a wallet's buying of one outcome passes $100.
One copy per group, outcome and day. US$20 each, held to the result. Sales are not copied.

**Our price.** Starting 30 seconds after their trade (also 5 s, 120 s and 3,600 s), we take the real
prices at which takers bought that outcome over the next 10 minutes until $20 is filled.
Not enough buying means no fill. Fee: shares x rate x p x (1-p), at the October 2026 published rates.

**Pass** (30 s, after fees), for `top_pnl` or `steady`: the 95% range (resampling whole events)
is above zero, both halves of the period are positive, and it stays positive without its 3 best events.

**Known limits.** Unresolved outcomes are dropped and counted. A print shows a price someone else got,
not one we would surely get, so results lean optimistic. Later fee, speed and competition changes are not covered.
Breakdowns by category and price are description only, not new strategies.
