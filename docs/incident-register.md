# Incident register

English | [Nederlands](incident-register.nl.md)

Create and inspect synthetic incidents in a solution's private register. Opening a link or generating a link preview does not acknowledge the incident. A responder explicitly acknowledges it, starts investigating and resolves it, adding a reason at each step. A responder can also add notes and flag a possible data breach without declaring that one occurred.

## Run a local exercise

From the repository root, copy one sample into a short, private temporary directory (Unix socket paths have a length limit):

```sh
sample=$(mktemp -d /tmp/mn-inc.XXXXXX)
cp examples/workshop/incident-{register,audience,events}.json "$sample/"
python3 incident_register.py "$sample/incident-register.json" --user workshop-operator
```

Choose a throwaway password in the terminal. Open the printed loopback address and sign in as `workshop-operator`. Use the language link to switch to Dutch. To start in Dutch, prefix the command with `INCIDENTS_LANG=nl`. For the independent Library example, copy from `examples/library/` and use `library-operator`. Use a different directory and `--port` to run both at once.

1. Create incident `sample-export`, add a note, acknowledge it and start the investigation. Flag a potential breach with a fictional reason.
2. Save an English and Dutch notice. The supplied source time is fixed so you can see the stale warning. To simulate a new **synthetic** observation, update `observed_at` in the copied `incident-audience.json` to the current UTC time (`date -u +%Y-%m-%dT%H:%M:%SZ`) and reload the detail page.
3. Read both versions and the affected-party list, then explicitly approve. The register checks the source again at approval and sending. A missing, invalid, out-of-scope or stale observation cannot authorize a notice.
4. In a separate terminal, run one receiver using the absolute config path printed from `printf '%s\n' "$sample/incident-register.json"`:

   ```sh
   python3 incident_receiver.py /tmp/mn-inc.XXXXXX/incident-register.json synthetic-studio
   ```

   Confirm with your current password and send. Expect one acknowledgment and one unconfirmed acceptance. Start a second receiver for `synthetic-makers` and send again to finish. For Library use `synthetic-archives` and `synthetic-readers` instead. Each receiver stores only its selected language in a local `*.sock.sqlite3` outbox. Nothing is sent beyond the receiver. Resolve the incident when the investigation exercise is complete.

## Grants and outcomes

- `readers` can inspect only this solution. `respond` can create, note, transition, flag and draft; `review` can approve a specific draft and current audience; `send` can explicitly deliver that approved notice after reauthentication. The example operator combines all three for a local exercise. The separate sample accounts demonstrate least privilege. The WSGI gateway must supply trusted `REMOTE_USER` and `manage_next.reauthenticate`; the standalone launcher binds to loopback only.
- The scoped observation lists affected synthetic IDs by incident. The trusted solution configuration maps those IDs to a language and a distinct Unix socket inside the solution. An updated audience or route requires a new review. Before the first attempt, saving a replacement draft clears the review; after an attempt the batch is locked to the original draft and recipients. A changed audience blocks the remaining sends under that review.
- The history records who changed what and when, including attempts and receiver acknowledgments. A timeout, receiver rejection or lost acknowledgment is **unconfirmed**, not proof of non-delivery. Retry skips acknowledged parties and uses the same keys for the rest. The bundled receiver deduplicates by that key. Do not delete the outbox or journal while relying on those receipts. A journal failure stops processing; reload to inspect recorded outcomes before retrying.
- The JSON journal is compatible with the audit viewer's `events` input. Keep it and its private notes within the exercise solution; do not enter real personal data. This workflow does not contact real recipients, declare a breach or write to the public service status workflow.

Run the focused checks from the repository root: `python3 -m unittest discover -s tests -p test_incident_register.py`.

For the family-wide acceptance path and the disposition of every recorded operation, see [the monitoring family record](monitoring-family.md).
