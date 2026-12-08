# Manage a synthetic finance ledger

English | [Nederlands](financial-ledger.nl.md)

Inspect an opening balance, postings, source references, reversals and period decisions in one local journal. Use **synthetic test data only**. This command does not choose an accounting policy, connect to banks, make payments, or send data anywhere.

## Configure a solution

Start with a private copy of the `workshop` example. Follow [financial reconciliation setup](financial-reconciliation.md#try-two-independent-solutions) to grant your local OS account access to the finance and reconciliation configurations and their source. In the copy of `finance.json`, set `ledger` to a new path such as `managed-journal.json`. Leave the old export intact. Operators choose the opening balance; the command does not migrate or infer it from that export.

Save this as `ledger-operator.json` beside `finance.json`, replacing `your-local-account` with the account running the commands. Use separate solution directories and separate accounts where isolation is needed.

```json
{
  "version": 1,
  "name": "Workshop",
  "finance": "finance.json",
  "reconciliation": "reconciliation.json",
  "readers": ["your-local-account"],
  "posters": ["your-local-account"],
  "synchronizers": ["your-local-account"],
  "reversers": ["your-local-account"],
  "closers": ["your-local-account"]
}
```

The name must match the finance configuration. The finance configuration supplies the synthetic scope, currency, categories and UTC calendar (`anchor`, `period_days`). An actor must be a reader in both configurations and have the grant for the requested change. Each grant may be empty; omit `reconciliation` where no synchronization source is used. Synchronization also requires reconciliation import permission and access to every supplier in the package. Protect the configuration and journal directory with OS permissions; the audit trail is not tamper-proof against someone with direct filesystem access.

## Record, inspect and correct

These commands use the dates and category in the Workshop sample. Run closing only after the period has ended in UTC. Set `FINANCE_LANG=nl` to see Dutch operator text; option names do not change.

```sh
ledger="$demo/workshop/ledger-operator.json"
python3 ledger.py "$ledger" --open 5000 --reason 'Sample opening balance'
python3 ledger.py "$ledger" --manual sample-cash 2026-07-06T09:00:00Z sales 1500 --reason 'Sample sale'
python3 ledger.py "$ledger" --sync local-export --reason 'Post sample source records'
python3 ledger.py "$ledger" --reverse sample-cash sample-correction 2026-07-06T10:00:00Z --confirm sample-cash --reason 'Correct sample sale'
python3 ledger.py "$ledger" --close 2026-07-06 --confirm 2026-07-06 --reason 'Reviewed sample period'
python3 ledger.py "$ledger"
python3 ledger.py "$ledger" --audit
```

- The signed opening balance is recorded once at the configured anchor, in minor units. It is not income or expense. Postings use nonnegative whole minor-unit amounts and unique IDs. A reversal appends an opposite movement with its own ID and a link to the original; it never changes the original. Reverse into a still-open period, at or after the original effective time. You cannot reverse a reversal or reverse an entry twice.
- Synchronization uses entry IDs, timestamps, categories and amounts already present in the selected local package. It preserves the source and record IDs and an evidence digest; it does not copy the document or record a reconciliation match. Unchanged rows are skipped; a conflict rejects the whole batch.
- Close the next period in order. The start is included and the end excluded. New postings cannot take effect before the opening date or within closed periods. [Financial reports](financial-reports.md) and [reconciliation](financial-reconciliation.md) read only the closed periods of a managed journal; existing external finance snapshots still work.
- `--audit` emits an event array usable by the [audit log](audit-log.md). Changes require a reason and record the actor and UTC time. If a write is not confirmed, inspect the journal, then retry with the same arguments and unchanged source package. A retry does not duplicate a recorded decision. Exit `0` means success, `1` means denied, unavailable or rejected, and `2` means invalid command setup or confirmation.

Run the local scenarios with `python3 -m unittest discover -s tests -p test_ledger.py -v`.

For the family-wide acceptance path and the disposition of every recorded operation, see [the finance family record](finance-family.md).
