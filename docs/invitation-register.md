# Invitation register and reminders

English | [Nederlands](invitation-register.nl.md)

The register shows the invitation status and the next configured reminder that the local receiver has not acknowledged. An operator can pause or resume reminders for **one solution**. Pausing stops new handoffs once the change is confirmed; it does not recall accepted reminders. Resuming sends nothing from the browser. The next scheduled run checks current eligibility and can pick up overdue reminders.

## Try Workshop and Library locally

From the repository root, copy one example into a private temporary directory. These examples contain fictional labels and no recipient addresses. Repeat with `library` and `library-operator` for the independent Dutch example.

```sh
solution=workshop
operator=workshop-operator
scratch=$(mktemp -d)
cp "examples/$solution/"{invitation-register,invitations,reminder-journal}.json "$scratch/"
config="$scratch/invitation-register.json"
python3 - "$config" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
config = json.loads(path.read_text(encoding='utf-8'))
config['scheduler_user'] = sys.argv[2]
path.write_text(json.dumps(config), encoding='utf-8')
PY
python3 invitation_register.py "$config" --user "$operator"
```

Choose a temporary local password when prompted. Open the printed loopback address and sign in. For Dutch, choose **Nederlands** or start the register with `INVITATIONS_LANG=nl`. The solution's `readers` grant access; only `operators` can change the setting. The form requires confirmation and the current password. A stale form cannot overwrite a later decision.

In another terminal, with `config` pointing to the same copy, start `python3 reminder_receiver.py "$config"`. This receiver writes to a local SQLite outbox only; nothing is sent to any recipient.

1. In the register, pause reminders. Run `python3 invitations.py "$config" --as-of 2026-07-05` in a third terminal: the job reports that reminders are paused and does not contact the receiver.
2. Resume reminders and repeat the job: Workshop's first 2-day reminder or Library's 4-day reminder is accepted. Repeat the same command: no reminder is due. Workshop's 7-day reminder is a separate rule and is not due until July 8.
3. Inspect `reminder-journal.json` in the copy for actor, UTC time, action and outcome. Stop the receiver and try Workshop on July 8 to see a failed handoff in the journal and register. Restart the receiver and rerun to recover. Stop both local processes when finished.

To see the source states, use a throwaway copy: `null` in `invitations.json` means not measured; `{}` means measured with no records; an absent or invalid file is unavailable. A missing or unreadable reminder journal prevents changes and dispatch; the page does not guess whether reminders are active. A failed handoff means no acknowledgment was observed, not necessarily that the receiver did nothing.

## Scheduler and messaging boundaries

- Use an existing host scheduler, as for [operational reports](operational-reports.md#schedule-a-report). Run `python3 /path/to/invitations.py /path/to/invitation-register.json` as the configured `scheduler_user`. The job uses the current UTC date unless `--as-of` is supplied for local replay. Each solution owns its statuses, eligible status codes per rule, and minimum days from invitation. Do not reuse invitation or rule IDs for a different invitation or reminder.
- The scheduler and operator use the same local gate and atomic journal. A pause waits for any in-progress pass to finish before it takes effect. Use private solution storage on a local filesystem. Initialize a new journal with `[]` only once; it is both the operator audit log and the scheduler's record of accepted handoffs.
- [The local messaging boundary](../messaging.py) uses the same solution-local Unix socket and JSON/`OK` acknowledgment as operational reports. For reminders, the receiver must accept a stable `invitation/rule` key at most once per solution and acknowledge only after recording it. [The synthetic receiver](../reminder_receiver.py) commits to a solution-specific SQLite outbox before acknowledging. If an acknowledgment is lost, the scheduler retries the same key; the receiver acknowledges without adding another outbox entry. Retain the journal and outbox when restarting. This is not a claim about external delivery.

Local evidence: `python3 -m unittest discover -s tests -p 'test_invitation_register.py' -v` exercises both manifests, grants and stale forms, pause and resume, schedule differences, unavailable/unmeasured sources, and the lost-acknowledgment retry against the local outbox. `python3 -m unittest discover -s tests -p 'test_reports.py' -v` covers the existing report caller of the same transport.
