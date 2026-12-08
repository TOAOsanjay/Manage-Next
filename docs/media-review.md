# Review synthetic media for publication

English | [Nederlands](media-review.nl.md)

The queue lists media IDs, decision states, revisions and approved local destinations, not bitmap pixels. A protected preview takes separate permission and fresh terminal authentication. Reading the queue or opening a preview never grants publication consent.

## Set up an exercise

Copy `examples/workshop` or `examples/library` to a private exercise directory. Each has a different synthetic 8 × 8 bitmap, scope, destinations and blank journal. Set `solution` to the absolute path of the copied `media-review.json`. Add the exact local OS account names to `readers`, and set the item's `owner` to the account that can grant or withdraw consent. The CLI uses the actual OS identity, not a flag or an environment variable.

Add each operator to `operators` with `grants` and a `credential` generated as in [the local publication exercise](publications.md#exercise-with-synthetic-content). Give the owner `preview` and `consent`, a different account `preview` and `review`, and the dispatcher `publish`. The `audit` grant permits audit export. A reader without any additional grant can only list the queue. Keep the manifests, bitmaps, journals and exercise credentials private: anyone given direct filesystem access to these files can bypass the CLI grants. Do not copy real media into an exercise or commit updated manifests containing credentials. Use the same trusted-workstation boundary as the local publication exercise.

For separate OS accounts, use a dedicated group containing only the trusted exercise operators. Give the group access to read the private files and write to the exercise directory; set the directory's setgid bit so journal replacements inherit the group (for example, directory mode `2770`, files `0640`). Do not use a shared or world-writable directory.

## Review, dispatch or withdraw

For Workshop set `id=workshop-mark` and `destination=notice-board`. For Library use `id=library-mark` and `destination=catalog-board`. English is the default. Set `MEDIA_REVIEW_LANG=nl` for Dutch help, prompts and results. Confirm protected actions with `CONFIRM` (`BEVESTIG` in Dutch), then enter the exercise passphrase privately.

```sh
python3 media_review.py "$solution" list
# Owner
python3 media_review.py "$solution" preview "$id"
python3 media_review.py "$solution" consent "$id" --revision 0 --destination "$destination"
# Independent reviewer
python3 media_review.py "$solution" preview "$id"
python3 media_review.py "$solution" approve "$id" --revision 1 --destination "$destination"
# Publisher
python3 media_review.py "$solution" publish "$id" --revision 2
```

Preview does not advance the decision revision. Consent applies to the bitmap the owner previewed and one approved destination. The reviewer must preview the same bitmap and approve that same destination. `reject ID --revision N` records an independent rejection before approval, even without consent. `withdraw ID --revision N` lets the consenting owner end that consent without removing the preview permission. Run `list` for the latest revision after a conflict; do not repeat a prior confirmation blindly. A changed bitmap invalidates the consent for dispatch; withdraw and start a new review under a new ID. Withdrawal before dispatch blocks it; withdrawal after local delivery preserves the historical receipt and does not undo that delivery.

## Local outcome and audit

In a fresh exercise copy, use `offline-board` (Workshop) or `closed-board` (Library) to exercise failure or refusal instead of success. Neither produces a receipt. The outcome is recorded and that item cannot be dispatched again. The provider does not contact a network, write elsewhere or send media anywhere; a local receipt identifies a decision recorded in the solution journal only.

Run `python3 media_review.py "$solution" audit` with `audit` permission to export the [audit snapshot format](audit-log.md#audit-block-contract-version-1). The JSON array records opening a preview, decisions and provider outcomes without pixels, credentials or receipts. Rejected requests and failed authentication are not journaled; failed or refused delivery is. The scoped private journal retains the decision details, digest, selected destination and historical receipt.

Exit `0` means success, `1` means denied, conflicted, unavailable or unsuccessful delivery, and `2` means invalid arguments or configuration. Run the synthetic operator checks with `python3 -m unittest discover -s tests -p test_media_review.py -v`.

## Run a shared-content library

Use the copied `shared-content.json` instead of `media-review.json` in either exercise. The manifest opts in with `library: true` and uses its own scope and journal. Each solution controls its readers, exact local account names, item owners, destinations and operator grants. The examples ship with no operator grants. Use only these example bitmaps and test accounts; the table is exercise policy, not production authorization.

| Test role | Grants and limits |
|---|---|
| Reader | Membership in `readers` permits `list`; it shows metadata, not content. |
| Owner | `preview`, `download`, `consent`, `share`, `revoke`. Only an owner can grant publication consent or share their item. |
| Independent reviewer | `preview`, `review`; can approve or reject someone else's item, not publish or download it. |
| Dispatcher | `publish`; can dispatch only approved content with current owner consent. |
| Curator | `archive`, `restore`; can be assigned separately. Does not confer content access. |
| Planner | `plan`, `unplan`, `rehearse`, `reset`; personal local work only. |
| Recipient | One or both of `receive-preview` and `receive-download`; needs an active share from the current owner for those bytes. |
| Auditor | `audit`; export the acting account and its action, without bytes, digests, share targets, credentials or receipts. |

Use the same terminal confirmation and fresh passphrase for each protected action. Inspect with `list`; it shows the owner, curation status, publication decision, historical delivery and your own work plan and rehearsal. The owner can also see share recipients.

* **Share or download:** After previewing the item, the owner runs `share ID RECIPIENT` to grant access to that bitmap, separately from publication consent. `download ID` writes only bitmap bytes to standard output; redirect it to a new file in a private directory. The shell opens the output file before confirmation; use a new filename to avoid overwriting anything. `revoke ID RECIPIENT` blocks future access via the share, not independent preview rights or copies already downloaded.
* **Curate:** `archive ID [ID ...]` confirms eligible IDs, blocks their access and publication, and revokes their shares. `restore ID [ID ...]` makes items active again without restoring shares. A bulk request lists successes and failures per ID and exits `1` when any ID failed; valid, unchanged selections still apply. Neither command deletes bytes or prior audit evidence.
* **Plan and rehearse:** `plan ID` adds private work to your list. `rehearse ID` requires your plan and a current approved publication; it records what the local destination would do, without a receipt, dispatch or change to the publication decision. `reset ID` clears only your displayed rehearsal, preserving audit history and any recorded delivery. `unplan ID` removes the work item from your plan.

Use the current revision from `list` for consent, review, dispatch or withdrawal; changes to curation, sharing, planning or rehearsal also advance it. The journal must exist and match the solution scope. Unavailable storage blocks actions, including download; it never creates a replacement journal.

For the family-wide acceptance path and the disposition of every recorded communication and moderation operation, see [the communication family record](communication-family.md).
