# Review a synthetic campaign or referral

English | [Nederlands](campaigns.nl.md)

Review copy and audience before any local delivery attempt. The exercise cannot send externally, issue rewards or erase data. Approval is for the exercise only. Confirm product ownership, retention and communications policy separately before considering activation.

## Configure a private solution

Create a solution manifest, journal, data-rights policy and optional measurement export in one private directory. Use the [version 1 access contract](audit-log.md#audit-block-contract-version-1): `version`, `name`, `readers`, and these campaign fields:

| Field | Example or rule |
| --- | --- |
| `mode`, `scope` | `synthetic-test-only`, `workshop` (a unique solution key) |
| `journal` | `journal.json`; initialize once with `{"scope":"workshop","events":[]}`. Do not reset it to retry a delivery. |
| `erasure_policy` | `rights.json`; the same synthetic allowlist format as feedback, for example `{"synthetic_erasures":["test-river"]}`. This allows a local handoff for that fixture, not erasure or retention approval. |
| `measurements` | `measurements.json`; the field is required and names the export file, but the file itself does not need to exist until there is an aggregate export. A missing file is reported as "measurement missing", never as zero. |
| `confirmation_seconds` | Confirmation window of 1–86,400 seconds. |
| `operators` | Map each operator’s OS account name to `{"grants":[...],"credential":{...}}`. List the accounts in `readers`. Grants: `preview`, `author`, `review`, `deliver`, `results`, `audit` and `rights`. Author and approver must be different accounts. |
| `recipients` | Map each `test-` fixture ID to `{"actor":"exercise-user","language":"en","credential":{...}}`. Each needs a distinct local OS account not listed in `readers`. Use `en` or `nl`. Do not enter contact addresses or real recipient data. |
| `campaigns` | Map a stable campaign ID to a definition like the one below. |

Generate separate credentials for the exercise accounts as in [the local publication exercise](publications.md#exercise-with-synthetic-content). Keep the manifest, journal and credentials private. Application grants do not restrict direct filesystem access; give that access only to trusted exercise accounts.

Example `campaigns` value (replace `writer` with the operator who has the `author` grant):

```json
{
  "open-evening": {
    "kind": "referral",
    "author": "writer",
    "channel": "notice-board",
    "copy": {
      "en": {"title": "Open evening", "body": "Join our practice open evening."},
      "nl": {"title": "Open avond", "body": "Doe mee aan onze fictieve open avond."}
    },
    "audience": ["test-river", "test-orchard"],
    "provider": {"type": "local-test", "behavior": "accept"}
  }
}
```

Use `kind: campaign` without referrals. Use `behavior: refuse` or `fail` to exercise local provider refusal or failure. No endpoint, provider credential or external delivery mode is accepted.

## Preview, subscribe and review

Set `solution` to the absolute path of the private manifest. Run each step as the indicated local OS account. For Dutch prompts, set `CAMPAIGNS_LANG=nl`. For each write, type `CONFIRM` (`BEVESTIG` in Dutch), then re-enter the private exercise passphrase.

```sh
python3 campaigns.py "$solution" preview open-evening                         # preview operator
python3 campaigns.py "$solution" submit open-evening --revision "$revision"  # configured author
python3 campaigns.py "$solution" approve open-evening --revision "$revision" # independent reviewer
python3 campaigns.py "$solution" subscribe open-evening                     # recipient
python3 campaigns.py "$solution" confirm open-evening                       # same recipient
python3 campaigns.py "$solution" dispatch open-evening --revision "$revision" # delivery operator
python3 campaigns.py "$solution" results open-evening                       # results operator
```

Set `revision` to the digest from the preview; the preview includes both translations and an eligible-recipient count, not a recipient list. Changing the definition or its configured recipients requires new review and consent for the new revision. Approval itself does not send anything. For confirmation, use the short-lived code shown in the recipient’s terminal after `subscribe`. A pending or expired confirmation is not consent. The recipient can check `subscription` or use `opt-out CAMPAIGN`; only a new confirmed subscription restores consent.

For referrals, a confirmed recipient can run `referral-code CAMPAIGN` and share the code. The other recipient uses their own account and `subscribe CAMPAIGN --referral CODE`, then confirms. The referrer’s consent and code must still be valid at confirmation. One recipient counts at most once as a confirmed referral per campaign. No one can enroll someone else or claim a financial reward through this workflow.

Use `erase` without a campaign ID to hand off a request for the signed-in fixture under the synthetic allowlist. It blocks delivery across the solution and appears in `rights` for the data-rights operator. Handoff is not execution; the campaign CLI does not delete records, set retention, or approve any real policy.

## Read delivery and results

Dispatch rechecks consent and suppression after authentication. It does not add recipients who became eligible while authorization was in progress. Each recipient gets at most one recorded provider attempt per campaign ID, including across revisions. An accepted attempt is a local provider result, not evidence that a person received a message. Refusal and failure are recorded separately and are not retried. Lists and counts are only for synthetic exercises.

`results` labels delivery and referral counts as journal totals across all revisions. Conversions come only from the optional synthetic measurement export. It has `mode`, `scope`, and a `campaigns` map; each entry has `revision`, `observed_at` (UTC timestamp such as `2030-01-01T10:00:00Z`, not in the future), and `conversions` (nonnegative integer). Missing, mismatched and invalid measurements are separate from a reported zero. `audit` exports the standard audit rows without codes, copy, recipient IDs or measurement contents.

Exit `0` means success, `1` means refused, a local delivery failed, or a required source is unavailable, and `2` means invalid arguments or configuration. Run the synthetic checks with `python3 -m unittest discover -s tests -p test_campaigns.py -v`.

For the family-wide acceptance path and the disposition of every recorded communication and moderation operation, see [the communication family record](communication-family.md).
