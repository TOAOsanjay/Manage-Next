# Promotional credits

English | [Nederlands](promotional-credits.nl.md)

Inspect, create or deactivate promotional credits and review redemptions for one solution. This workflow uses fictitious transactions. It neither pays nor posts anything to the ledger. Financial policy must be approved before production use.

## Try both solutions locally

Copy the examples before making changes. No external service is required.

```sh
sample=$(mktemp -d)
cp -R examples/library examples/workshop "$sample/"
python3 promotional_credits.py "$sample/library/promotional-credits.json" --user library-reader --port 8080
```

Set a local test password at the prompt and sign in at the printed loopback address. Open **Create credit** and create `sample-credit` for 300 minor units with one redemption. Choose an expiry within the next 30 days. Confirm the terms and re-enter the password. Open **Redeem sample-credit** and record a redemption for `sample-membership`. **Redemption history** shows the credit, transaction, amount, actor and UTC time. Deactivate the credit from the overview; the receipt remains visible.

Repeat on a different port with `PROMOTIONAL_CREDITS_LANG=nl python3 promotional_credits.py "$sample/workshop/promotional-credits.json" --user workshop-reader --port 8081`. The same credit code is available there: Workshop has its own register, uses EUR, accepts `sample-start`, and allows an expiry within 14 days. The footer switches the current page language. Sign in as `library-credit-observer` or `workshop-credit-observer` on the respective solution to try read-only access.

## Configuration and auditing

- Use a separate journal and a unique `scope` for each solution. Initialize a new journal explicitly with `[]`. Keep the credit configuration, journal and referenced finance configuration in the same solution directory. A missing or unreadable journal blocks changes instead of starting from an empty history.
- `readers` can inspect the register and history. `managers` can create or deactivate credits. `redeemers` can record synthetic redemptions and must also be readers of the finance configuration. Both write grants must be subsets of `readers`. The gateway supplies the trusted identity and verifies the password anew for every change. Forms require confirmation and a CSRF token bound to the identity, action and current revision.
- `limits` caps the amount in minor units, redemptions per credit and days to expiry. A credit expires at **00:00 UTC on its expiry date**. It cannot be redeemed after expiry, deactivation or exhaustion. IDs of deactivated credits cannot be reused.
- A redemption uses one allowance. The transaction must belong to this solution's synthetic finance source, fall in one of `eligible_categories`, and be at least as large as the credit. A transaction ID can be redeemed only once per solution, across all credit codes. The finance source is never modified.
- The journal is also an audit event source: configure the [audit viewer](audit-log.md) with the same journal path and its own explicit reader grant. Creation, redemption and deactivation are recorded with actor, UTC time, action and outcome. Rejected requests and failed writes do not record successful events or alter existing history.
