# Review and publish service status locally

English | [Nederlands](service-status.nl.md)

The published view shows approved service notices and maintenance updates, not the incident register or a health check. An empty view means nothing is published. This component sends nothing to an external service.

To reserve, track or cancel a synthetic window, use the separate [maintenance window register](maintenance-windows.md). A publication decision does not change the window or authorize maintenance.

## Try it with synthetic data

Start with a disposable copy so the sample stays unchanged:

```sh
sample=$(mktemp -d)
cp -r examples/library "$sample/library"
python3 service_status.py "$sample/library/service-status.json" --user catalog-publisher --port 0
```

Choose a temporary password at the prompt. Open the printed loopback address and sign in with that identity and password. Open **Review publication decisions**. Read the English and Dutch previews; a decision applies to both. For the intended action only, select its confirmation, re-enter the local password and submit. Open **Published service status** to check the result; use **Nederlands** to switch languages.

- **Publish both translations** copies exactly the reviewed title, kind and body into the local published view. A later source edit does not change published text until approved.
- **Suppress this proposal** withholds this version. Any previously published version stays visible. Changing the proposed public content makes a new version eligible for review.
- **Withdraw this publication** removes both translations from the view without deleting audit history or changing the incident. A remaining proposal needs explicit approval to appear again.

Repeat with `examples/workshop`, `workshop-publisher` and its maintenance proposal. To inspect just the published view, restart with `catalog-reader` or `workshop-reader` in the corresponding sample. Set `STATUS_LANG=nl` for Dutch launcher messages. Do not expose this temporary-password workstation launcher on a network.

## Files and trust boundary

Use one directory per solution. The version-1 manifest names its `proposals` file and `readers`; every `publisher` in `publishers` must also be a reader. The published-content route (`/`) admits readers; `/review` and all decisions require the solution's publisher grant. The gateway supplies `REMOTE_USER` and a request-local `manage_next.reauthenticate` password verifier for that same identity; an HTTP identity header or a cached Basic login alone cannot authorize a change. The local launcher is a synthetic gateway, not an identity provider for deployment.

`status-proposals.json` is a private, read-only snapshot keyed by a local reference. Only `public.kind` (`notice` or `maintenance`) and `public.en` / `public.nl` (`title` and `body`) are eligible for publication. Write these fields for readers; nobody should paste internal explanations into public copy. Private fields such as `incident` and `reason` are never used as fallback text. Replace a complete source snapshot atomically. For coordinated writers, lock the manifest directory with `flock` while replacing it.

The sibling `status-journal.json` starts as `[]`. Each confirmed change records a UTC timestamp, actor, action and outcome, with a copy of the approved text for publication or a fingerprint for suppression. The journal and the published view cannot diverge: the view is derived from these decisions. Keep files and directory private to trusted local operators. To inspect audit events, use `python3 auditlog.py "$sample/library/status-audit.json" --user catalog-auditor --port 0` (workshop: `workshop-auditor`). Do not serve the journal itself as public content.

A changed proposal or journal returns a conflict: reopen review and check the new text. If proposals cannot be read, new approvals and suppression stop; the last published text remains visible and can still be withdrawn. A missing, invalid or unwritable journal blocks changes rather than starting an empty history. Restore a trusted journal before retrying. No anonymous internet endpoint, notification delivery or incident mutation is part of this block.

For the family-wide acceptance path and the disposition of every recorded operation, see [the monitoring family record](monitoring-family.md).
