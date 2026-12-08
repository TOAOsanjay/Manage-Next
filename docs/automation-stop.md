# Control an automation emergency stop

English | [Nederlands](automation-stop.nl.md)

The emergency stop denies synthetic automation actions for one solution scope. Engaging it and releasing it are separate, confirmed actions, each requiring its own grant, a typed confirmation, fresh authentication and a recorded reason. The stop state is a tri-state observation: `active`, `inactive` or `unknown`. A missing, corrupt or foreign journal is observed as `unknown` and is never reported as safely stopped. This block dispatches no external executor and stops no live automation; activating a real stop requires service and control owners to approve the policy first, and that approval is not delivered here.

## Set up the exercise

Copy `automation-stop.json` and `automation-stop-journal.json` from `examples/workshop` and `examples/library` to separate private directories. Each pair uses the [version 1 solution contract](audit-log.md#audit-block-contract-version-1), a different `scope` and an empty event journal. The journal must exist beside the manifest and match its scope; do not share one journal between projects.

In each copied manifest, put the local OS account names in `readers`. In `operators`, give each writing account a `grants` list and its own `credential` object. Follow the [local publication exercise](publications.md#exercise-with-synthetic-content) to generate a verifier with a throwaway passphrase. Use `observe` for status readers, `stop` for the controller who may engage the stop, `resume` for a different operator who may release it, and `execute` for the operator running a synthetic action. Readers without grants are denied every command. Use different reader memberships to exercise project isolation. Set `AUTOMATION_STOP_LANG=nl` for Dutch.

Only trusted exercise accounts should have filesystem access. For multiple Unix accounts, use a private, setgid directory with a project-specific group, group write and search access, and a journal readable by that group (for example, directory `2770`, files `0660`). Journal updates replace the file atomically and retain its file mode. Local OS identity and terminal reauthentication are exercise boundaries, not production authentication or protection against accounts with direct write access. Do not commit populated manifests or journals.

## Observe, stop, resume, run

Set `project` to the path of a copied manifest. Confirm each write by typing `CONFIRM` (`BEVESTIG` in Dutch), then enter the exercise passphrase at the hidden prompt. Every write names the revision it was decided against; if the journal changed meanwhile, the action is refused.

```sh
python3 automation_stop.py "$project" status
# Controller: engage the stop against the revision just observed.
python3 automation_stop.py "$project" stop --reason "synthetic drill: runaway loop" --revision 0
python3 automation_stop.py "$project" status
# While stopped, every run is denied before the adapter is consulted.
python3 automation_stop.py "$project" run job-ready --revision 1
# Resumer (separate grant): release the stop; this records the release only.
python3 automation_stop.py "$project" resume --reason "synthetic drill: loop contained" --revision 1
# Operator: run one synthetic action against the new revision.
python3 automation_stop.py "$project" run job-ready --revision 2
python3 automation_stop.py "$project" status
```

`status` prints the stop state, the revision and the recorded history of actions and reasons, without operator identities. It exits `0` even when the journal is unreadable, reporting `unknown`; control actions and runs then exit `1` with a distinct unknown-state refusal. A resume never runs an action by itself.

The run cases come from the local test adapter: `job-ready` records a completed synthetic action, while `job-stale` and `job-unavailable` are refused with distinct messages and record nothing. The adapter is a pure in-process fixture; it executes no commands and its diagnostics never reach the output or the journal.

The private journal retains operator identities and reasons, but never passphrases, credentials or adapter diagnostics. No production executor is configurable; enabling one would require separate execution and control-policy approval.

Exit `0` means the requested observation or recorded action completed. Exit `1` means refused, denied or unavailable; `2` means invalid arguments or project configuration. Verify locally with `python3 -m unittest discover -s tests -p test_automation_stop.py -v`.
