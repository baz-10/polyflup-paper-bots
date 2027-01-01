# US company news paper test: rules

Written before any result was seen. Pretend trades only. Changing a rule starts a new test.

**Question:** can AI, reading small US companies' announcements, pick shares that beat the market after costs?

1. **Companies:** listed on Nasdaq or NYSE, last close US$2 or more, typical (median) daily trading of US$1m to US$25m
   over the last 30 days.
2. **News:** 8-K filings with a press release attached (exhibit 99), accepted by the US regulator from 4 pm to 10 pm
   New York time. If there are more than 30 in an evening, 30 are picked by a fixed scramble of the filing number.
3. **Scoring:** before the next market open, Claude reads the first 6,000 characters of each release and scores it from
   -100 (very bad for the share price over the next week) to +100 (very good). It is shown no share prices.
4. **Pretend buys:** up to three filings an evening, the highest scores of 60 or more. About A$1,000 (US$650) each.
   Scores saved after 9:50 am New York time don't count.
5. **Buying:** 10 am on the next trading day, at the real best offer across US exchanges plus 0.05%. Skipped if the gap
   between bid and offer is over 1.5%.
6. **Selling:** 10 am five trading days later, at the real best bid less 0.05%. If there is no bid, try each later
   trading day, up to ten; after that it counts as a total loss.
7. **Fees:** US$1 a trade, Interactive Brokers' fixed-plan minimum. Currency conversion and tax are left out, so a pass
   here is still flattering.
8. **Yardstick:** the small-company fund IWM over exactly the same hours, with no costs taken off.

**Verdict, once only:** at the first point with 150 finished buys and 60 scored evenings. It passes if the average
buy beat IWM after costs, the weekly averages give a t-score of 2 or more, and the average is still above zero without
the three best trades. If that point isn't reached within nine months of the first evening, the test ends without a pass.

Every scored filing is followed, not only the buys, so we can also see whether higher scores did better.
