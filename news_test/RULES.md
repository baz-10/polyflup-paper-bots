# US company news paper test: rules

Written before any result was seen. Pretend trades only. Changing a rule once results exist starts a new test.
Shorts were added at Ben's request on 2 January 2027, before the first evening.

**Question:** can AI, reading small US companies' announcements, pick shares that beat the market after costs, and poor
ones that fall further than it?

1. **Companies:** listed on Nasdaq or NYSE, last close US$2 or more, typical (median) daily trading of US$1m to US$25m
   over the last 30 days.
2. **News:** 8-K filings with a press release attached (exhibit 99), accepted by the US regulator from 4 pm to 10 pm
   New York time. If there are more than 30 in an evening, 30 are picked by a fixed scramble of the filing number.
3. **Scoring:** before the next market open, Claude reads the first 6,000 characters of each release and scores it from
   -100 (very bad for the share price over the next week) to +100 (very good). It is shown no share prices.
4. **Pretend trades, about A$1,000 (US$650) each:** up to three buys an evening, the highest scores of 60 or more, and up
   to three shorts, the lowest scores of -60 or less. Scores saved after 9:50 am New York time don't count.
5. **Only shares that could really be shorted:** the broker Alpaca must list the share as easy to borrow that evening. A
   short is skipped if the share had already fallen 10% from its last close, that morning or the trading day before,
   because US rules then block a normal short sale.
6. **Opening:** 10 am on the next trading day. Buys pay the real best offer across US exchanges plus 0.05%. Shorts get the
   real best bid less 0.05%. Skipped if the gap between bid and offer is over 1.5%.
7. **Closing:** 10 am five trading days later, at the real best bid (buys) or best offer (shorts), again 0.05% worse. If
   there is no market, try each later trading day, up to ten; after that it counts as losing the whole stake. Shorts have
   no stop, so one can lose more than its stake.
8. **Costs:** US$1 a trade, Interactive Brokers' fixed-plan minimum, and 10% a year to borrow shares for a short, which is a
   cautious guess. Currency conversion, dividends and tax are left out.
9. **Yardstick:** the same trade, buy or short, in the small-company fund IWM over exactly the same hours, with no costs.

**Verdict, once only for each side:** at the first point with 150 finished trades on that side and 60 finished evenings. It
passes if the average trade beat the yardstick after costs, the weekly averages give a t-score of 2.3 or more, and the
average is still above zero without the three best trades. The bar is 2.3, not the usual 2, because two sides give luck two
chances. A side that isn't judged within nine months of the first evening ends without a pass.

Every scored filing is followed, not only the trades, so we can also see whether higher scores did better.

**Early read, not part of the verdict:** every trade is also worked out as if it closed at 10 am one trading day after it
opened, with the same prices, costs and yardstick. Added at Ben's request on 2 January 2027, before any result. However
good or bad it looks, it can't make the test pass or fail. A next-day strategy would need its own new test.
