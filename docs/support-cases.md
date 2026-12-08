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

## Inspect and act on request deadlines

When creating a local case, choose **Pausable operational clock** or **Non-pausable operational clock** under **Synthetic deadline scenario**. Open the case and look under **Request deadlines**. Both scenarios start with an operational due time 24 hours after creation and a separate, fixed example statutory deadline at 72 hours. These durations are fixtures, not a policy or an interpretation of law. Cases created without a scenario, including requester intake, show **No deadline recorded**.

With the project's `deadline` grant, acknowledge the deadlines once, pause an eligible operational clock before it is overdue, or resume a paused clock. Each action needs a synthetic reason and the current local password. **Waiting for customer** describes the case, not the clock: entering or leaving that status does not pause or resume anything. While paused, available operational time is frozen; resuming adds only the time spent paused to the operational due time. Resume before marking the case resolved. No action changes the example statutory deadline, even when it passes during a pause.

The case history records each accepted action with its actor, UTC time and reason. A replay or stale form does not add another event; reopen the case and review its current state. The deadline grant is separate from case management and messaging. Readers can inspect deadlines in their own project but cannot change them. No deadline or reason is exposed through requester access. This exercise cannot pause a real statutory obligation or approve a policy.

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

## Preview and apply retention in a disposable copy

The samples have **no retention policy or retention operator**. For a test, have the fixture owner explicitly choose the term for that service. In the private copy only, add `retention` to the authorized test operator's grants and a top-level `retention` object to the solution configuration:

| Field | Required value |
| --- | --- |
| `scope` | This solution's exact scope. |
| `approval` | `synthetic-test-only`: permission for this fixture, not a production approval. |
| `days` | A positive integer chosen for this test. Count full 24-hour periods from the **last transition to Resolved**, not creation. |
| `holds` | Array of case IDs under legal hold; explicitly `[]` if none. |

Use the unmounted `support_retention.create_app(config_path)` in-process. Supply the authenticated operator through trusted `REMOTE_USER`, not through the JSON body. Update configuration while the fixture is idle. Stop its local receivers and leave them stopped through confirmation. Both calls take `application/json`; use `?lang=nl` for Dutch.

1. `POST /preview` with `{"limit": 1}` (allowed range: 1–100). Review the UTC `as_of`, test term `days`, and selected `cases`, oldest closure first. The journal records who previewed which IDs; case content and outboxes do not change. Open, in-progress, held and too-recent cases are excluded.
2. To remove **only** those cases, the same operator sends `POST /apply` with `{"confirm": "<preview ID>"}`, using the returned `preview`. A new preview, an intervening case edit or a changed policy requires a fresh review. Repeating a completed confirmation never selects the next batch.
3. If cleanup is interrupted after confirmation, the cases are already inaccessible. Keep the receiver offline, restore the fixture outbox if unavailable and repeat the **same confirmation** to finish it; another preview cannot start while cleanup is pending. Only a completed response means the selected receiver rows were removed.

Case text, posts, message drafts, receiver copies and requester credentials are removed from the current fixture stores. Content-free journal markers preserve other cases' message IDs and prevent an old intake receipt from recreating access. The audit retains case and batch IDs, actor, time and result. This is logical cleanup, not secure disk or backup erasure. No scheduler, public route or production deletion is provided.

For the family-wide acceptance path and the disposition of every recorded operation, see [the support family record](support-family.md).
