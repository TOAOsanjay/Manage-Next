# Personal profile and activity

English | [Nederlands](personal-profile.nl.md)

Use **My account** to change your display name and review your own recent activity. Changing your display name does not change your sign-in identity. This view cannot manage accounts, change sign-in details, or recover access.

## Try two independent solutions

From the repository root, copy the examples to a disposable directory so saves do not change the checked-in samples:

```sh
trial=$(mktemp -d)
cp -R examples/workshop examples/library "$trial/"
python3 personal_profile.py "$trial/workshop/personal-profile.json" --user workshop-member --port 8080
```

Choose a temporary password at the prompt. Open the printed loopback address, sign in with `workshop-member`, and check the account and recent activity. Change **Display name**, choose **Save display name**, and check the confirmation. The **Nederlands** link switches languages without selecting another account.

In another terminal, using the same trial directory:

```sh
PERSONAL_PROFILE_LANG=nl python3 personal_profile.py "$trial/library/personal-profile.json" --user catalog-member --port 8081
```

Sign in with `catalog-member` and repeat in Dutch. The Library has its own names and activity; a Workshop edit does not affect it. To use the second synthetic account within either solution, start a separate local instance with `workshop-guest` or `catalog-guest`. These launchers are loopback-only trials, not production authentication.

## Connect a solution

The version-1 manifest sets `name`, an exact `readers` grant, and two separate JSON paths within the solution. Both snapshots are keyed by the exact gateway account identity:

- `profiles`: existing display names as strings. Self-service can only replace an existing name; it cannot provision a profile or alter reader grants.
- `activity`: account lists with `date` (`YYYY-MM-DD` in UTC) and `kind` (`sign_in` or `profile_updated`). Use a trusted source that already associates records with the right account. The page shows at most the ten latest entries, newest first, with just the day and localized category. It neither displays raw audit details nor writes the activity snapshot. The examples are static exports; saving a name does not append to them.

Host `personal_profile.create_app(config_path)` at the origin root behind a trusted TLS and authentication gateway that sets WSGI `REMOTE_USER`. Browser headers, route parameters, and form fields cannot choose an account. Writes require a token issued by the running app for that identity and profile revision. A stale form must be reloaded. Keep the manifests and activity snapshots operator-controlled and keep both stores off public file routes; only the profile store needs application write access.

If activity is unavailable, the page says so and profile edits can still succeed. If the profile store is unavailable, no edit is accepted. An empty activity list means no records were provided for the signed-in account; it is not shown in place of a failed source.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_personal_profile.py
```

The tests exercise both examples, language selection, persistence, activity limits, cross-account and cross-solution denial, CSRF, stale forms, and source outages. No live identities, real data, VM, or cloud are needed.
