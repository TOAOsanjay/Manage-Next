# Govern a maintenance window

English | [Nederlands](maintenance-windows.nl.md)

Reserve a window, record reported progress or cancel it in a private register. None of these actions authorizes or performs maintenance. Public notices require a separate publication decision.

## Run a synthetic exercise

Copy `examples/workshop` or `examples/library` to a private directory. In the copy, set `solution` to the path to `maintenance-windows.json`. Add the exact local OS account name to `readers`. For a writing account, add an `operators` entry with `grants` and a `credential` generated using the [local exercise passphrase instructions](publications.md#exercise-with-synthetic-content). The available grants are `create`, `progress` and `cancel`. Give only trusted operators access to the exercise files. Do not commit the edited manifest.

Choose future UTC timestamps in `YYYY-MM-DDTHH:MM:SSZ` for `start` and `end`. Workshop uses `booking-window` for the `bookings` target. In Library, use `search-window` and `catalog-search`. Confirm a write by typing `CONFIRM` at the preview and re-entering the exercise passphrase without echo. Set `MAINTENANCE_WINDOWS_LANG=nl` for Dutch prompts (`BEVESTIG`).

```sh
python3 maintenance_windows.py "$solution" create booking-window --target bookings \
  --start "$start" --end "$end" --reason exercise
python3 maintenance_windows.py "$solution" list
python3 maintenance_windows.py "$solution" progress booking-window --revision 1 \
  --state in-progress --reason observation
python3 maintenance_windows.py "$solution" show booking-window
python3 maintenance_windows.py "$solution" cancel booking-window --revision 2 \
  --reason capacity-unavailable
```

A window starts at revision 1 in **Planned**. Progress reports move it to **In progress (reported)** and then **Completed (reported)**. The clock does not change those states, and a progress report is not evidence that work was authorized or performed. You can cancel a planned or in-progress window, not a completed or already cancelled one. Cancellation preserves history and releases the reservation; use a new ID to reserve it again. Uncancelled windows for the same target cannot overlap, but one can start exactly when another ends. For a revision conflict, run `show`, review the current record and confirm again.

## Review a notice separately

If readers need an update, prepare public wording in both languages in the solution's existing `status-proposals.json`. Use `public.kind: maintenance` and the `public.en` and `public.nl` title and body fields in the [service status contract](service-status.md#files-and-trust-boundary). Reuse the window ID to make the manual handoff easy to find. Workshop already has a synthetic proposal under `booking-window`; update its public timing to match the exercise before review. Library can add a `search-window` maintenance proposal. Do not copy internal reasons or audit history into public fields.

An authorized status publisher reviews both translations and publishes them locally, or withholds them. Neither a failed publication nor a successful one changes the window. Cancelling a window does not withdraw a published notice: the publisher must separately review updated copy or explicitly withdraw it. The window register never reads or writes the notice files.

## Storage and local checks

The manifest uses the [version 1 access contract](audit-log.md#audit-block-contract-version-1), `mode: synthetic-test-only`, a unique `scope`, configured `targets`, and a separate solution-local `events` journal. `readers` grants private register access only; no window grant lets an operator approve a notice. The supplied journal starts as `[]`. Never substitute an empty file for lost history: an unavailable or inconsistent journal blocks reads and writes until restored. Confirmed writes record actor, UTC time, action and outcome together with revision and private decision data. To inspect just the audit fields, configure the audit viewer with its own readers and this journal as `events`.

Run `python3 -m unittest discover -s tests -p test_maintenance_windows.py -v`. The checks use disposable copies of both solutions, local credentials and the existing status workflow. No live maintenance, delivery or deployment is involved.

For the family-wide acceptance path and the disposition of every recorded operation, see [the monitoring family record](monitoring-family.md).
