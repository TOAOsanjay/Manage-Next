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

## Exercise requester access without a listener

Use the in-process WSGI adapter `support_intake.create_app(config_path, signing_key)` with a private temporary copy of a solution. It is not mounted on the operator register. Generate a test integration key with `secrets.token_bytes(32)`; never use production credentials. Requests use UTF-8 `application/json`. Add `?lang=nl` for Dutch responses.

| Request | Contract |
| --- | --- |
| `POST /intake` | Send `subject`, `description` and a private `request` nonce (`secrets.token_hex(32)`). Set `X-Intake-Signature` to the hex HMAC-SHA256 of `b'intake:' + scope.encode() + b':' + raw_body` using the integration key. |
| `POST /contact` | Same body without a signature. The entire solution shares three attempts per rolling minute, including invalid bodies and retries. The private `.contact-window` file beside the journal preserves this limit across restarts. |
| `GET /conversation/{case}` | Send the receipt's token in `Authorization: Bearer …`, never in the URL. Read the original request, status and conversation, not the queue or operator history. |
| `POST /conversation/{case}` | Same authorization; send `text` and a new `request` ID (`secrets.token_hex(16)`). Retry with the same ID and content. |

Keep the intake nonce as private as the token. If the receipt is lost, retry the same entry with the same nonce and content. The case and expiry do not change; different content conflicts. Access lasts 24 hours. Operators with `manage` can revoke it in case detail; retrying intake cannot restore access. A resolved case remains readable but accepts no new messages.

To answer, draft a **Reply to the requester**, then confirm local delivery. Only an acknowledged requester reply appears in the conversation. Ordinary outbound messages, even when accepted, and internal notes stay private. The queue names the configured receiver separately from the timestamp and outcome of the last local attempt. Neither is a live health check.

Run `python3 -m unittest discover -s tests -p test_support_cases.py` for both language paths, signed intake, contact throttling and the local delivery exercise. No public listener or external delivery is involved.
