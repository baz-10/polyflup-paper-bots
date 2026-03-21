# AU Betfair Rollout Pack (Polyflup Signal -> Live Execution)

Updated: 2026-02-24

## 1) Betfair API onboarding checklist

## Account + Compliance
- [ ] Betfair AU account created
- [ ] Full KYC complete (ID + address)
- [ ] Bank account linked (same legal name)
- [ ] 2FA enabled
- [ ] Deposit/weekly loss limits configured

## Developer setup
- [ ] SSO login working
- [ ] Delayed App Key created
- [ ] API login cert/session tested
- [ ] Read-only market pull tested end-to-end
- [ ] Live App Key activation request sent to automation@betfair.com.au
- [ ] Live key approved + fee confirmed/paid (if required)

## Operational safety
- [ ] Kill switch command tested
- [ ] Max stake caps hard-coded
- [ ] Daily drawdown stop hard-coded
- [ ] Structured trade logging verified
- [ ] Withdrawal test passed after tiny live trades

---

## 2) Execution adapter spec (v1)

## Inputs (from Polyflup)
- symbol
- direction (UP/DOWN)
- confidence / edge
- time-to-expiry
- max acceptable entry price
- suggested size

## Mapping layer
- Map Polyflup signal to Betfair market + runner selection
- Reject if market unmapped / low liquidity / stale

## Pre-trade checks
- Market status = OPEN
- Time-to-off within configured band
- Best back/lay spread under threshold
- Available size >= required size
- Price <= max entry threshold
- Exposure + daily risk limits not breached

## Order logic (v1)
1. Place limit order at configured price
2. Wait short timeout for fill
3. If partial fill:
   - either cancel remainder or re-price once (configurable)
4. Log final fill state

## Post-trade
- Persist order id, fill price, size, fees
- Reconcile expected vs actual position
- Update realized/unrealized P&L ledger

---

## 3) Guardrails (initial)

- Max per-trade risk: 1.0% bankroll
- Max open exposure: 5.0% bankroll
- Max daily drawdown: 3.0% bankroll (hard stop)
- Max consecutive losses before pause: 4
- Max slippage tolerance: 2 ticks
- Min liquidity at price level: configurable by market type

Auto-pause triggers:
- API auth failures > N
- Order reject rate > threshold
- Reconciliation mismatch detected

---

## 4) Tiny-live pilot plan

## Phase A (paper parity, 2-3 days)
- Run adapter in shadow mode
- Compare expected fills vs top-of-book snapshots
- Produce slippage baseline

## Phase B (micro live, 20-30 trades)
- Min stake only
- Strict guardrails enabled
- Daily report: hit rate, net P&L, average slippage, reject rate

## Phase C (scale gate)
Scale only if all pass:
- Positive net after fees/slippage
- No unresolved reconciliation errors
- At least 1 successful withdrawal cycle
- No compliance/account warnings

---

## 5) Required artifacts

- `reports/betfair_market_mapping.csv`
  - signal_symbol, signal_type, betfair_market_id, selection_id, notes
- `reports/live_risk_config.json`
- `reports/trade_journal_live.csv`
- `reports/daily_execution_report.md`

---

## 6) Open questions for Betfair AU (send in activation email)

1. Any AU-specific restrictions for personal automated trading?
2. Live key activation SLA?
3. Rate limits and best-practice request cadence?
4. Any conditions that can force delayed pricing on a live key?
5. Any staking/market-type constraints for API users?
