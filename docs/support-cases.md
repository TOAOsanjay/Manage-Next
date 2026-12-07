# Support case register

English | [Nederlands](support-cases.nl.md)

Use a private, solution-specific queue for synthetic cases. The queue shows only generated case IDs and statuses. Open a case to read its subject, description, assignment, links, notes, messages and history. An empty queue means the journal is readable and contains no cases. An unavailable queue means the journal could not be read or validated; no changes are accepted until the source is restored.

## Run a local exercise

From the repository root, copy one sample into a short, private temporary directory (Unix socket paths have a length limit):

```sh
sample=$(mktemp -d /tmp/mn-cases.XXXXXX)
cp examples/workshop/support-cases.json examples/workshop/support-case-events.json "$sample/"
printf '%s\n' "$sample/support-cases.json"
python3 support_case_register.py "$sample/support-cases.json" --user workshop-operator
```

Choose a throwaway password in the terminal and open the printed loopback address. Sign in as `workshop-operator`. Use the language link to switch to Dutch, or set `SUPPORT_CASES_LANG=nl` at startup. For Library, use that solution's files, `library-operator`, a separate directory and a different `--port`.

1. Create two fictional cases. Open one, assign a handler from this solution and link the other case. Add an internal note.
2. Move the case from **Open** to **In progress** to **Resolved**. If work resumes, move it back to **In progress**. Opening pages never changes the case.
3. Save an outbound draft and confirm delivery with the current local password. With the receiver stopped, the case shows **Acceptance unconfirmed**; it does not mark the message as delivered.
4. In a separate terminal, start the receiver with the configuration path printed by the setup command:

   ```sh
   python3 support_case_receiver.py /tmp/mn-cases.XXXXXX/support-cases.json
   ```

   Reopen the case and retry the same message. **Accepted by local receiver** means the receiver committed the message to a private SQLite outbox. Nothing is forwarded. Retry uses the same delivery key, including after a lost acknowledgment. Keep the journal and outbox together; a failed acknowledgment is not proof of non-delivery.

## Access and boundaries

- `readers`: can inspect queue and details in this solution. `manage`: can create, assign, transition, link and add notes. `message`: can draft and, after reauthentication, explicitly send or retry. A case can be assigned only to a solution operator with `manage`. Links go to other cases in the same journal.
- The workstation launcher binds only to loopback. A WSGI gateway must supply trusted `REMOTE_USER` and `manage_next.reauthenticate`. The register checks the actor, action, case and revision of each POST before writing. Changing permissions or destinations requires restarting the launcher with updated configuration.
- The operator history and audit-compatible event journal record state changes, attempts and outcomes. Keep the journal and outbox private: they contain synthetic case and message text. No external recipients, production records or unattended sending are supported.

Run the focused checks from the repository root: `python3 -m unittest discover -s tests -p test_support_cases.py`.
