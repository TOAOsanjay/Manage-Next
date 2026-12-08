# Operational signal register

English | [Nederlands](operational-signals.nl.md)

Acknowledge a synthetic signal to record who saw it and when. Opening the register leaves everything unchanged. Acknowledgment neither marks a notification read nor resolves an incident, silences an alert, or calls monitoring.

## Try both example solutions locally

From the repository root, copy either example to a temporary directory. Refresh the exercise snapshot in the **copy**: its recorded dates are deliberately fixed, so the checked-in snapshot also demonstrates stale data. The command shifts all expiry times by the same amount as the observation time.

```sh
solution=workshop                 # or library
sample=$(mktemp -d)
cp "examples/$solution/"signal-*.json "$sample/"
python3 - "$sample/signal-source.json" <<'PY'
import json, sys
from datetime import datetime, timezone
from pathlib import Path

path = Path(sys.argv[1])
snapshot = json.loads(path.read_text(encoding='utf-8'))
now = datetime.now(timezone.utc).replace(microsecond=0)
shift = now - datetime.fromisoformat(snapshot['observed_at'].replace('Z', '+00:00'))
snapshot['observed_at'] = now.strftime('%Y-%m-%dT%H:%M:%SZ')
for signal in snapshot['signals']:
    expiry = datetime.fromisoformat(signal['expires_at'].replace('Z', '+00:00')) + shift
    signal['expires_at'] = expiry.strftime('%Y-%m-%dT%H:%M:%SZ')
path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
PY
python3 signal_register.py "$sample/signal-register.json" --user "$solution-operator" --port 0
```

Choose a disposable password when prompted. Open the printed loopback URL and sign in as `workshop-operator` or `library-operator` with that password. Choose **Acknowledge signal** next to a current, unexpired signal. After the page reloads, verify the recorded operator and time. Switch between **English** and **Nederlands** in the footer. For read-only access use the `-reader` identity instead. Stop the local server with Ctrl+C.

## Interpret the register

- **Current:** the snapshot is within the solution's freshness limit. An empty snapshot reports no signals in that snapshot, not verified health.
- **Unknown:** the source explicitly reports no known observation; no acknowledgment is possible.
- **Stale:** the last reported signals remain visible for reference, but cannot be acknowledged.
- **Unavailable:** a missing, invalid or wrong-scope source cannot be read. It is not treated as an empty snapshot.
- An unacknowledged signal expires at its stated UTC time. Expiry disables acknowledgment, not the audit history. A second submission cannot add another acknowledgment for the same signal occurrence, even by a different operator.

## Assemble a solution

Give each solution its own directory, `scope`, readers, explicit `acknowledge` grants, source and acknowledgment journal. The two examples deliberately share a signal ID but never share identities or state. Use stable IDs for occurrences and never reuse an ID for a new occurrence. An available snapshot supplies `observed_at`, a `signals` array with `id`, `en`, `nl` and `expires_at`, and the matching `mode` (`synthetic-test-only`) and `scope`. An unknown snapshot contains only `mode`, `scope` and `status` (`unknown`). Supply canonical UTC timestamps ending in `Z`. Publish snapshots by replacing the file atomically.

Start with a separate `signal-events.json` containing `[]`. A successful acknowledgment writes one entry with the actor, UTC time, scope, signal occurrence (in `signals.acknowledge:<id>`) and outcome. The same file can be read by the existing [audit viewer](audit-log.md) using the same scope's readers; do not share the journal with notification or incident workflows. The local launcher is for exercises only; a WSGI deployment must supply authenticated `REMOTE_USER` through its trusted gateway. No live source is supported.

Local checks: `python3 -m unittest discover -s tests -p test_signal_register.py -v`.

For the family-wide acceptance path and the disposition of every recorded operation, see [the monitoring family record](monitoring-family.md).
