# Read and manage support knowledge

English | [Nederlands](support-knowledge.nl.md)

Find a knowledge article or open a response template and copy its text for reuse. The catalog does not send messages. Editors can add or change an entry, and choose its audience and publication status. Both English and Dutch text are required before saving.

## Try the two synthetic solutions

From the project directory, copy the examples to a temporary directory so edits do not change the checked-in fixtures:

```sh
samples=$(mktemp -d)
cp -R examples/workshop examples/library "$samples/"
python3 knowledge.py "$samples/workshop/knowledge.json" --user workshop-editor
```

Choose a temporary password at the prompt and sign in at the displayed loopback address. Open **Workbench transfer reply**, edit the two translations, choose **Customer** and **Published**, then save. Use the language link to read the Dutch version. To see the customer view, start another instance on a different port with the separate `workshop-customer` identity:

```sh
python3 knowledge.py "$samples/workshop/knowledge.json" --user workshop-customer --port 8081
python3 knowledge.py "$samples/library/knowledge.json" --user catalog-editor --port 8082
```

Run each instance in its own terminal. Library has its own entries and grants, including `catalog-customer`. Use `--port 0` for a free port, `KNOWLEDGE_LANG=nl` for Dutch help and the Dutch start page, and Ctrl+C to stop the server. Keep the local launcher on a trusted workstation; do not expose it through a proxy or tunnel.

## Solution contract (version 1)

The manifest uses the [audit block's](audit-log.md#audit-block-contract-version-1) version, name, reader grants and directory boundary. The `knowledge` field points to a separate UTF-8 JSON file inside the solution directory. `internal_readers` is a subset of `readers`; `editors` is a subset of `internal_readers`.

| Grant | Visible entries | Can save |
| --- | --- | --- |
| Reader only | Published customer entries | No |
| Internal reader | Published customer and internal entries | No |
| Editor | Published entries and drafts of either audience | Yes |

The catalog is a JSON object keyed by stable entry ID (1–64 lowercase letters, digits or hyphens, beginning with a letter or digit). Each entry has `kind` (`article` or `template`), `audience` (`internal` or `customer`), `status` (`draft` or `published`) and `content` with `en` and `nl` objects. Each language needs a plain-text `title` (up to 120 characters) and `body` (up to 4,000 characters). `{}` is an empty catalog.

For deployment, use a trusted gateway that handles TLS and authentication and supplies WSGI `REMOTE_USER` to `knowledge.create_app(config_path)` at the origin root. Browser headers cannot grant access. `GET /` and `GET /api/knowledge` use the same policy for lists and `?id=…` details: `403` for missing access and `404` for an entry the reader cannot see. Add `lang=nl` for Dutch. JSON carries only the chosen translation; an unavailable catalog returns `503`, not an empty list. `GET /edit` and `POST /edit` require an editor grant. The form carries a CSRF token bound to the identity, entry and catalog revision. Concurrent app edits are serialized; if the catalog changed, reopen the editor before saving again. When multiple WSGI workers serve the same solution, give each the same securely generated `csrf_secret` (at least 32 random bytes, kept outside the repository), and the same absolute manifest path. The local launcher generates a process-local secret.

Keep the manifest and catalog outside any static web root. Give the app write access to the catalog directory for atomic saves and keep the manifest and catalog under trusted local control. Use separate solution directories and an app-owned catalog; do not edit the file externally while the app is saving. Back up the catalog file to preserve edits.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_knowledge.py -v
```

The tests exercise the two separate synthetic catalogs, both languages, template reuse, publication changes, access and CSRF refusals, stale edits, and unavailable sources. They require no customer data, messaging system, cloud service or VM.

For the family-wide acceptance path and the disposition of every recorded operation, see [the support family record](support-family.md).
