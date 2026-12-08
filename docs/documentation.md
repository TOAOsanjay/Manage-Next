# Read and export an approved documentation snapshot

English | [Nederlands](documentation.nl.md)

Approved documentation is separate from the support knowledge catalog. The publication digest identifies the approved snapshot, not live service status or evidence that a control is operating.

## Try it locally

Use the independent Workshop and Library examples. Both contain synthetic documents. Run these commands in separate terminals and choose a temporary local password when prompted:

```sh
python3 documentation.py examples/workshop/documentation.json --user workshop-reader --port 0
DOCUMENTATION_LANG=nl python3 documentation.py examples/library/documentation.json --user catalog-reader --port 0
```

Open the printed loopback URL and sign in with that example's reader. Pick a document, switch between English and Dutch, or download the selected translation as a UTF-8 text file. Only readers listed for that solution can open a page or download a document. Responses are not cacheable; a downloaded file is a local copy you must handle separately.

## Approve a synthetic snapshot

Use the [version 1 solution reader contract](audit-log.md#audit-block-contract-version-1), `mode: synthetic-test-only`, and a unique `scope`. Put the inventory JSON and its text files in a private solution directory, outside static web roots. In the solution configuration, `snapshot` is the relative inventory path and `approved_sha256` pins the exact reviewed inventory bytes. The inventory must declare the same `scope` and a `documents` mapping. Each document ID uses lowercase ASCII letters, digits and hyphens, starts with a letter, and has at most 64 characters. Each ID must have `en` and `nl` entries with a `title` and `sha256` for the exact UTF-8 bytes of `<id>.<lang>.txt` next to the inventory. Each file and the inventory are limited to 1 MiB. A digest identifies bytes; only a trusted operator can approve them by pinning the reviewed inventory. Restart the reader after changing its configuration.

Keep the configuration and publisher storage under trusted operator control. The local sign-in is for loopback exercises; a WSGI embedding must supply authenticated `REMOTE_USER` from its gateway, not from request headers. Do not serve the source files separately or use real content or public deployment with these examples.

An outdated link or changed copy is reported as stale (409), a missing document as not found (404), and a missing or invalid inventory, or unreadable document, as unavailable (503). Nothing falls back to live files or a different publication. Reopen the list to follow the current approval; if it is still unavailable, ask the publication operator to check the snapshot.

Run the local verification with `python3 -m unittest discover -s tests -p test_documentation.py -v`.

For the family-wide acceptance path and the disposition of every recorded operation, see [the support family record](support-family.md).
