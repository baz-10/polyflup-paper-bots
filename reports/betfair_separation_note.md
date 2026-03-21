# Betfair / PolyMarket Separation Note

- PolyMarket strategy and execution code remains canonical and unchanged.
- Betfair scripts are standalone analysis utilities:
  - `betfair_paper_eval.py`
  - `betfair_hourly_report.py`
- Current Betfair reports are transfer tests using PolyMarket DRY_RUN resolved history as source input only.
- No PolyMarket strategy logic is overwritten or replaced by these scripts.
