# Review and publish local release notes

English | [Nederlands](release-notes.nl.md)

Use the terminal to draft bilingual notes, have a different operator review them, and publish or withdraw them locally. Publishing a note is **not proof of deployment**. This exercise cannot build or upload a release, contact a provider, send notes, or deploy or verify an installation.

## Set up a private exercise

1. Copy `examples/workshop` or `examples/library` to a private directory. Use distinct local OS accounts for authorship and review. Use the reviewer or another account for publication and withdrawal. Identity comes from the OS, not a command option.
2. In the copied `release-notes.json`, put all exercise accounts in `readers`. Add each writing account to `operators` with `grants` and a `credential` object. Grants are `author` (draft, edit, submit), `review` (approve, reject), `publish`, and `withdraw`. Generate each credential with the [local publication credential recipe](publications.md#exercise-with-synthetic-content). Do not commit the edited manifest.
3. Set `release-note-journal.json` to mode `0600` for one-account inspection, or `0660` in a `2770` directory owned by a dedicated trusted exercise group for multiple accounts. The journal and parent directory must have the same group; let only trusted operators write to that directory. Raw files are not an audience interface: filesystem access can bypass application filtering and permits tampering. Do not give a general audience the exercise directory or journal. Keep the notes, evidence and artifact synthetic.

Set `solution` and `copy` to the paths of the copied `release-notes.json` and `release-note-copy.json` in each operator's shell. Use `tools-v1` for Workshop and `shelf-v2` for Library. Set `RELEASE_NOTES_LANG=nl` for Dutch. After checking both translations and the decision preview, type `CONFIRM` (`BEVESTIG` in Dutch), then re-enter your exercise passphrase without echo.

```sh
# Author (Workshop)
python3 release_notes.py "$solution" draft practice --release tools-v1 --copy "$copy"
python3 release_notes.py "$solution" submit practice --revision 1
# Reviewer, a different account
python3 release_notes.py "$solution" review-show practice
python3 release_notes.py "$solution" approve practice --revision 2
# Publisher
python3 release_notes.py "$solution" publish practice --revision 3
python3 release_notes.py "$solution" show practice
# Operator with the withdraw grant
python3 release_notes.py "$solution" withdraw practice --revision 4
python3 release_notes.py "$solution" list
```

Only the author can view, edit or submit an unsubmitted draft in the operator view. An edit replaces both translations and the release reference, and increments the revision. After submission, operators can inspect the immutable copy and decision history with `review-list` and `review-show`. A rejection or withdrawal ends the workflow for that ID. `list` and `show` reveal only currently published notes in the selected language; a withdrawal removes both languages from that view. It cannot recall copies already read. Conflicting decisions require another inspection and confirmation.

## Evidence and audit

The manifest extends the [version 1 access contract](audit-log.md#audit-block-contract-version-1) with `mode: synthetic-test-only`, `scope`, `evidence` and `operators`. A separate evidence JSON file has the same `mode` and `scope`, plus `releases` keyed by release ID. Each entry names a solution-relative `artifact`, a source `commit` (40 lowercase hex digits) and its expected `sha256` (64 lowercase hex digits). Preserve the evidence catalog independently of note authorship. The fixture commits are synthetic labels, not real Git provenance.

Submission records the commit and checksum of the matched evidence. Approval and publication require the same evidence and a matching current artifact. Missing or changed evidence blocks the decision; start a new draft if evidence must change after submission. Withdrawal does not require the artifact. A published view shows recorded evidence, not a fresh check or proof of deployment.

The private journal includes actor, UTC time, action and outcome for each recorded decision, plus private workflow data. It is the same JSON event-array shape accepted by the audit viewer, which displays only those four audit fields. Do not distribute the raw journal. Refused, stale or unconfirmed attempts do not change it.

Exit `0` means success, `1` means refused or unavailable, and `2` means invalid arguments, copy or configuration. Run the synthetic operator checks with `python3 -m unittest discover -s tests -p test_release_notes.py -v`.
