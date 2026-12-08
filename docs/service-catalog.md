# Inspect service health and open a management service

English | [Nederlands](service-catalog.nl.md)

The catalog shows the last health value in a synthetic snapshot. **Unknown** means no usable observation, not an outage. Reading the catalog does not contact a service. A reader can inspect health; a service's opener can also review its exact destination and request a handoff.

## Try the library solution

Copy the sample so the opening record stays out of the checkout:

```sh
sample=$(mktemp -d)
cp -r examples/library "$sample/library"
python3 resources.py "$sample/library/resources.json" --user catalog-reader --port 18781
```

Keep this synthetic management service running. In another terminal, use the same sample directory and start the catalog:

```sh
python3 service_catalog.py "$sample/library/service-catalog.json" --user catalog-operator --port 0
```

Choose different temporary passwords for the two launchers. Sign in at the printed catalog address. Select **Review access to Library index**, check the displayed address, select the confirmation, and re-enter the **catalog** password. The current tab leaves the catalog. At the resource viewer, sign in separately as `catalog-reader` with the **destination** password. Nothing runs on the managed platform. Switch catalog language with **Nederlands**; `CATALOG_LANG=nl` also translates the launcher.

For read-only inspection, start the catalog as `catalog-reader`: there is no opening control, and navigating directly to the review page is denied. For an independent solution use `examples/workshop`, `workshop-operator`, `workshop-reader` and destination port `18782`. If the chosen port is occupied, pick another free loopback port and update the copied manifest to match; do not approve an unknown listener.

## Rust addon

This block is also delivered as an isolated Rust addon, `mn-service-catalog` (crate `addon-catalog-resources`), on the merged Phase-1 core — the same governed handoff, journal and destination confinement, judged by the same tests. Build it with `(cd rust && cargo build)`; run the acceptance suite against it with `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_service_catalog.py` (assertions unchanged). The standalone launcher parity is `mn-service-catalog CONFIG --user NAME [--port PORT]`; the hosted addon (`mn-service-catalog serve --config CONFIG --port PORT`) is spawned by the core gateway. In a hosted cluster the request-local password verifier is supplied by the session gateway (later-phase work); the acceptance judge supplies it through the loopback gateway, so a handoff never opens without it. See [rust-spike.md](rust-spike.md) and the [family record](catalog-resources-family.md).

## Configuration and trust

- The version-1 manifest binds solution `readers`, a relative `health` snapshot and a `services` map. Each service ID has `en` and `nl` display names, one exact `destination`, and `openers` drawn from that solution's readers. An empty opener list makes a service inspection-only. Restart the catalog after changing grants or destinations.
- Health comes only from a matching service row's `health` field (`healthy`, `degraded`, `unhealthy`). Missing, unreadable or malformed snapshots, absent rows and unsupported values yield **Unknown**. Observations cannot add services or change grants or addresses. Health is not an access grant or a reachability guarantee.
- Only `http://127.0.0.1:PORT/` with an optional plain path is supported: port 1024–65535, path segments made of ASCII letters, digits, hyphens or underscores. No hostnames, user info, queries, fragments or encoded paths. Use a separate port controlled by the approved synthetic destination. The catalog neither proxies traffic nor embeds content, and cannot be framed. The destination owns its own authorization, redirects and framing policy; do not configure a redirector or an untrusted listener.
- The trusted gateway supplies `REMOTE_USER` and its request-local `manage_next.reauthenticate` verifier. A service-bound confirmation form posts only to the catalog. A successful decision returns a 303 to the configured URL, without forwarding the form or granting a destination session.
- The sibling `catalog-openings.json` must start as `[]`. For POSTs by a solution reader to a known service, it records UTC time, actor, `catalog.open:<service-id>` and `success` or `failed`, never credentials or destination URLs. Success records authorization of the handoff, not arrival. An unavailable or invalid journal blocks opening. Keep the directory private; use `python3 auditlog.py "$sample/library/catalog-audit.json" --user catalog-auditor --port 0` to inspect records (workshop: `workshop-auditor`). No VM, external health probe or production identity is needed.
