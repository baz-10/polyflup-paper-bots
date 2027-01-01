# Results, 2 January 2027: both groups failed

All 54 sampled days ran, July 2025 to March 2026. US$20 per copy, held to the result, rules unchanged from RULES.md.

| Group | Copies filled | Return 30 s later, after fees (95% range) | Without best 3 events | At the trader's own price, no fees | In profit the next month |
|---|---|---|---|---|---|
| top_pnl | 8,973 | -1.95% (-3.85 to -0.19) | -2.59% | +2.90% | 41% |
| steady | 3,973 | -2.60% (-5.01 to 0.05) | -3.68% | +1.88% | 90% |
| random (control) | 4,961 | +1.89% (-1.83 to 5.92) | -0.87% | +2.99% | 39% |
| worst | 1,126 | -9.57% (-15.25 to -3.72) | -11.41% | -2.31% | 24% |

Other delays, after fees: top_pnl 5 s -2.56%, 120 s -2.19%, 1 h -1.08% (-4.66 to 3.08);
steady 5 s -2.14%, 120 s -2.07%, 1 h +2.40% (-4.38 to 11.09, and -2.57% without its best 3 events).

The price moved 2.1 cents (top_pnl) and 1.5 cents (steady) against the copier within 30 seconds.
Resting orders made up 77% of the steady group's volume and 60% of the top_pnl group's.

## Doubts
- When a YES buyer is matched with a NO buyer, the data records only one side, so the main run misses some
  trader buys and some prices we could have taken. Two extra checks outside the fixed rules added them back.
  Adding prices: top_pnl -4.15%, steady -3.44%. Also adding buys (and some real sales by mistake):
  top_pnl -3.67%, steady -3.26%. Every 95% range for these two groups was below zero.
- About 36% of top_pnl and 50% of steady signals with a known result were filled at 30 s. Filled ones may not be typical.
- A past trade price isn't one we would surely get, so results lean optimistic.
- About 1.4% of rows on one checked day were exact duplicates and were left in.
- The sample ends in March 2026 and covers six days a month.
