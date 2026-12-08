# Notification inbox

English | [Nederlands](notification-inbox.nl.md)

Open a notification by selecting its title. Viewing the details does not change the read state. Select **Mark as read** on the detail page, or **Mark all notifications as read (all pages)** in the inbox. Both actions affect only your inbox in this solution. Neither action acknowledges an incident, approves a change, or delivers a message.

## Try it locally

The examples contain fictional accounts and dated snapshots. To exercise a fresh inbox and keep the checked-in snapshots unchanged, copy one sample into a temporary directory and set the copied observation time to now:

```sh
sample=workshop # or library
scratch=$(mktemp -d)
cp "examples/$sample/notification-inbox.json" "examples/$sample/notifications.json" "$scratch/"
python3 - "$scratch/notifications.json" <<'PY'
import json, sys
from datetime import datetime, timezone
from pathlib import Path
path = Path(sys.argv[1])
source = json.loads(path.read_text(encoding='utf-8'))
source['observed_at'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
path.write_text(json.dumps(source), encoding='utf-8')
PY
python3 notifications.py "$scratch/notification-inbox.json" --user workshop-member --port 0
```

For Library use `--user catalog-member`. Enter a temporary local password, then open the printed loopback address and sign in. Use the language link at the bottom of the page, or set `NOTIFICATIONS_LANG=nl` before starting. `workshop-guest` has a different inbox; `catalog-guest` has an observed empty inbox. Stop the server before discarding the temporary copy.

## Read the source status

- **No notifications found:** the source is fresh and explicitly reports an empty inbox for this account.
- **Last inbox check out of date:** the source observation exceeded the solution’s freshness limit. The observation time remains visible; notifications and read actions do not.
- **Inbox unavailable:** the source could not be read, did not contain a valid observation for the account, or an update could not be saved. Do not interpret that as zero notifications or a successful update.

## Solution configuration

One solution directory owns `notification-inbox.json` and a separate `notifications` snapshot. The version-1 configuration lists `name`, `readers`, a relative `notifications` path and `max_age_hours`. Each granted account needs its own object in `accounts`; use `{}` for a measured empty inbox. Notification keys must be stable within the account (1–64 ASCII letters, digits, hyphens or underscores). A notice has `created_at`, bilingual `title` and `detail` objects with `en` and `nl` entries, and a Boolean `read` field. `observed_at` and `created_at` use UTC `YYYY-MM-DDTHH:MM:SSZ` timestamps. The source must be a regular, unshared file in the solution directory.

The local launcher uses the existing loopback sign-in; a WSGI gateway must supply a trusted `REMOTE_USER`. Both the solution grant and the authenticated account determine access. In this synthetic implementation, refresh a snapshot only while its inbox server is stopped, preserving existing read flags for retained notification keys. Read actions update the snapshot without refreshing its observation time.

Run the focused checks from the repository root:

```sh
python3 -m unittest discover -s tests -p test_notifications.py
```

For the family-wide acceptance path and the disposition of every recorded operation, see [the monitoring family record](monitoring-family.md).
