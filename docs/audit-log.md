# Find failed attempts in an audit log

Select **Show failed attempts** to see who attempted which action and when. **Show all events** clears the filter. Choose **Nederlands** to change the interface language without losing the selection. Names and actions are records, not interface labels; their text does not change.

## Run either solution

From the project root, start either command. Use separate terminals to run both at once:

```sh
python3 auditlog.py examples/workshop/solution.json --user workshop-reader
python3 auditlog.py examples/library/solution.json --user catalog-reader --port 8081
```

Choose a different temporary password at each prompt. Open the loopback address printed by the server and sign in with that process's username and password. Stop it with Ctrl+C. The launcher stores no credentials and is for a trusted workstation only. Do not expose it through a proxy or tunnel. Both solutions contain only fictional events.

## What was separated

| Part | Existing management action | Reusable contract |
| --- | --- | --- |
| Interface | Select failed attempts in an event list; clear the selection to return. | One accessible table, newest first. An empty selection says that no failures were found. |
| API | The list request carries the filter; the server selects matching records. | `GET /api/events` returns a JSON array. Add `?outcome=failed` to select only failures. The page and the API share the same query. |
| Data | The log supplies time, actor and action. The source recognizes failures by application-specific action names. | Each solution supplies an event file. Records specify UTC `time` (`YYYY-MM-DDTHH:MM:SSZ`), `actor`, `action` and explicit `outcome` (`failed` or `success`). Only these fields are returned. |
| Authorization | The server requires an authenticated administrator before reading the platform log. | Both routes check the authenticated identity against the solution's `readers` before opening the file. This grants read access only. A signed-in user without the grant receives `403`. |

A third solution needs only its own `solution.json` and event file: set `name`, `readers` and `events` (path relative to the config). Protect both files with local filesystem permissions. The reader loads one small JSON snapshot per request; it does not collect events or serve unbounded log streams. A missing or malformed snapshot returns `503`, not an empty result.

For integration, `auditlog.create_app(config_path)` returns a WSGI application. The hosting gateway must handle TLS and authentication and set `REMOTE_USER` itself. Never trust a browser-supplied identity header. No export or write operation is exposed.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_auditlog.py -v
```

The HTTP test follows the filter, language and reset links in both solutions. It also checks the filtered API result, isolation between readers, and the difference between no matches and an unreadable source. No source installation, network account or Python package installation is needed.

## Nederlands

Start een van de twee bovenstaande opdrachten. Kies per proces een apart tijdelijk wachtwoord en meld je op het getoonde loopbackadres aan. Kies **Nederlands**, daarna **Toon mislukte pogingen**. De lijst toont wie welke handeling probeerde en wanneer. Met **Toon alle gebeurtenissen** wis je de selectie. De werkplaats en bibliotheek gebruiken dezelfde bouwsteen, maar lezen uit een eigen bestand en hebben verschillende lezers. Gebruik de starter alleen op een vertrouwd werkstation, niet via een proxy of tunnel.
