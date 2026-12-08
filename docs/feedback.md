# Triage feedback locally

English | [Nederlands](feedback.nl.md)

Accepting a proposal records a human decision. It does not create a work item, execute the proposal or prove delivery. The inbox shows delivery separately, and only while a matching independent verification is available.

## Try two synthetic solutions

```sh
trial=$(mktemp -d)
cp -R examples/library examples/workshop "$trial/"
python3 feedback.py "$trial/library/feedback.json" --user catalog-reviewer --port 8080
```

Choose a temporary password at the terminal. Open the printed loopback address to submit signed-in feedback, or `/public` without signing in. Use synthetic text only. **Mark an attachment** records only that a file was withheld. The browser does not upload the file; the app discards its name and rejects multipart uploads. Neither receipt reveals inbox contents. The solution accepts at most three public submissions in a rolling minute, across all clients and app restarts. Member submissions do not consume that quota.

Open **Feedback inbox**, select a submission, inspect its proposed change and choose a classification and decision. Confirm and re-enter your password. A stale form cannot overwrite another review. The Library seed already has an accepted decision and a matching test attestation: **Link verified evidence** records their association. Make a new decision and the old attestation no longer applies.

In another terminal, with the same trial directory:

```sh
FEEDBACK_LANG=nl python3 feedback.py "$trial/workshop/feedback.json" --user workshop-reviewer --port 8081
```

Workshop has a different submission, evidence and grants. Use the language link on any form or inbox page to switch without changing records. Restart either application with `catalog-member` / `workshop-member` for submission only, or `catalog-steward` / `workshop-steward` for the extra synthetic erasure grant. Keep these loopback launchers on a trusted workstation; do not proxy or tunnel them.

## Scope and evidence

- One version-1 manifest per private solution directory. `readers` may submit; `reviewers` are a subset with inbox and decision access; `erasers` must also be reviewers. Only the exact `/public` path can bypass local login, and only when `public_intake` is true can it accept feedback. The `journal` is a relative solution-local path. Gateway identity is WSGI `REMOTE_USER`, never an identity from a form or request header. Decisions, evidence links and synthetic erasures require explicit confirmation and a request-local `manage_next.reauthenticate` check for that same identity. The launcher supplies it via the existing local gateway.
- `feedback-journal.json` holds private submissions and audit-compatible events. Under the solution directory lock each write re-reads the journal, checks the reviewed record and atomically replaces the file. For a content-free audit view, run `python3 auditlog.py "$trial/library/feedback-audit.json" --user catalog-auditor --port 0` (Workshop: `workshop-auditor`). Do not serve raw snapshots. An unreadable journal blocks review and submission; it is never replaced with an empty inbox.
- `feedback-evidence.json` is a trusted **read-only input**, not produced by the inbox. Its local reference, verifier, result (`passed`/`failed`) and `review` digest belong to the record ID. `review` is the SHA-256 of `json.dumps([submission_event, decision_event], sort_keys=True).encode('ascii')`. An accepted decision, passing result, verifier other than the decider and matching digest are all required. Link confirmation binds to the displayed attestation; if the source changes, disappears or fails, the inbox does not claim linked delivery. The sample references identify synthetic checks, not external deployments.
- No retention interval, automatic purge or operational erasure is enabled. Only preloaded `feedback.fixture` records named by an operator in `feedback-policy.json` → `synthetic_erasures` qualify. Submitted records **never** acquire fixture provenance. The app cannot edit the policy. Erasure rechecks the grant and current policy; it removes the chosen fixture’s text, proposal and attachment marker from the current journal but preserves actor, decision and erasure events. It does not erase backups or change verification sources. Loss of the policy blocks erasure, not inspection. This is a local rehearsal, not policy approval.

Keep the manifest, policy and verification source operator-controlled, outside any static web root. Use coordinated atomic source replacement under the same directory lock. This small-snapshot trial is not an internet-scale intake service: the shared quota can be used up by one client, the journal grows without automatic cleanup, and the per-process form secret requires reopening forms after a restart or worker change. Do not collect real content or enable public deployment without separate operational controls and approved data policy.

## Verify

```sh
python3 -m unittest discover -s tests -p test_feedback.py -v
```

For the family-wide acceptance path and the disposition of every recorded operation, see [the support family record](support-family.md).
