# Device notifications

English | [Nederlands](device-notifications.nl.md)

In **Account preferences**, open **Manage device notifications**. Only approved synthetic devices for the signed-in account appear. To register one, check the consent box and select **Register device**. Nothing is sent on registration. Optional tests are off until you save a minimum severity. The severity preference does not filter mandatory security or account-access tests for a registered device.

Use **Run local test** to check all your registered devices at a selected severity. Each device is reported separately as acknowledged, skipped by its severity preference, or not acknowledged. An acknowledgment is from the local receiver, not a notification on a real device. **Revoke device** removes that device’s registration and severity preference and stops later handoffs; it does not recall a test already handed off or change mandatory account notices.

## Try it locally

From the repository root, copy the Workshop example to a temporary directory, then start the preferences page:

```sh
trial=$(mktemp -d)
cp -R examples/workshop "$trial/"
python3 account_preferences.py "$trial/workshop/account-preferences.json" --user workshop-member --port 0
```

Choose a temporary password and sign in at the printed loopback address. In a separate terminal with `trial` set to the same directory, start just one local receiver:

```sh
python3 device_notification_receiver.py "$trial/workshop/account-preferences.json" workshop-phone
```

Register `workshop-phone` and `workshop-tablet`, then run a mandatory test. The phone receiver prints a JSON receipt and the page reports that the tablet did not acknowledge. Save **Warning** for the phone and run an **Information** test to see the filter. Revoke the phone and run another mandatory test to verify that the phone no longer appears in the results. Use the language link to repeat in Dutch, or set `ACCOUNT_PREFERENCES_LANG=nl` before starting the commands. Stop both processes before discarding the temporary copy.

## Configure a solution

The account preferences manifest can include `device_notifications` with two fields: `state`, a separate JSON filename in the solution directory, and `accounts`, a map from granted account identities to lists of up to four synthetic device IDs. Each ID must be unique in the solution and contain 1–24 lowercase ASCII letters, digits or hyphens, starting with a letter or digit. Do not reuse IDs for a different device. Without this configuration there is no device page or delivery route.

Keep the solution directory writable only by trusted operators and the local components. Leave the state file absent on first use; the feature creates it privately on the first change. The local destination is derived as `device-<id>.sock` in that directory. The receiver accepts only a fixed synthetic test for its configured ID. The feature neither accepts nor stores provider URLs, subscription credentials or real device tokens. It uses no external transport or retry. This is a local acceptance surface, not a live push integration.

```sh
python3 -m unittest discover -s tests -p test_device_notifications.py
```
