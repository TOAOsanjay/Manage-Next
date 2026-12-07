# Account preferences

English | [Nederlands](account-preferences.nl.md)

In **Account preferences**, choose the interface language and whether to receive optional product updates. These settings follow your account within this solution. Mandatory security and account-access notifications cannot be disabled here. Light or dark appearance follows your device or browser; the solution does not save it. The language-preview link changes only the current page until you explicitly save a language choice.

## Try two independent solutions

From the repository root, copy the examples to a disposable directory:

```sh
trial=$(mktemp -d)
cp -R examples/workshop examples/library "$trial/"
python3 account_preferences.py "$trial/workshop/account-preferences.json" --user workshop-member --port 8080
```

Choose a temporary password at the prompt. Open the printed loopback address and sign in as `workshop-member`. Turn off **Product updates**, choose **Save account preferences**, and reopen the page to check the persisted choice.

In another terminal, with `trial` set to the same directory:

```sh
ACCOUNT_PREFERENCES_LANG=nl python3 account_preferences.py "$trial/library/account-preferences.json" --user catalog-member --port 8081
```

Sign in as `catalog-member` and repeat in Dutch. Library starts with product updates enabled, regardless of what you saved in Workshop. To check a second account, start a separate local instance with `workshop-guest` or `catalog-guest`. These are loopback-only trials, not production authentication.

## Connect a solution

The version-1 manifest specifies `name`, an exact `readers` grant, and `preferences`, a relative path to an independent JSON snapshot inside the solution directory. Give each granted account an entry keyed by its exact gateway identity, with `language` (`en` or `nl`) and `product_updates` (a JSON boolean). Self-service cannot create accounts or change grants. Do not copy a device appearance setting or a mandatory notification flag into the snapshot.

Host `account_preferences.create_app(config_path)` at the origin root behind a trusted TLS and authentication gateway that sets WSGI `REMOTE_USER`. Keep the manifest and snapshot off public file routes, in a trusted, solution-owned directory writable by the component for atomic replacement. Writes require a token issued by the running app for that account and document revision. Reload after a stale form or server restart. If the store is unavailable, the page reports the error and does not present defaults as saved choices.

The account preferences form saves choices without sending messages. If the solution enables [device notifications](device-notifications.md), the separate **Manage device notifications** page can run synthetic local tests.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_account_preferences.py
```

The tests use the Workshop and Library examples to check English and Dutch saves, account and solution isolation, signed forms, mandatory-notification policy and unavailable storage. No external delivery, real identities, VM or deployment is required.
