# PolyFlup Paper Bots

Clean local repo containing the PolyFlup paper-trading / research bot scripts, separated from runtime clutter and live-trading state.

## What’s in here

- Betfair paper trading runners and settlement scripts
- Reporting / evaluation scripts
- Signal scanning helpers
- Minimal supporting scripts and selected notes

## What’s intentionally excluded

- Secrets (`.env`)
- Local databases (`*.db`, `*.sqlite`)
- Logs and transient outputs
- UI app and unrelated runtime clutter
- Existing upstream git history/remote

## Source

Extracted from the local working tree at `~/clawd/polyflup` so Claude can work in a cleaner repo and push it to GitHub later.

## Next sensible steps

1. Review file selection
2. Add a proper project structure / tests
3. Create a new GitHub repo
4. Add that repo as `origin`
5. Commit and push
