# Submit and review local work requests

English | [Nederlands](work-requests.nl.md)

Submitting a request does not authorize execution. A different operator explicitly approves the named synthetic check for that request; an operator with the execution grant can then run that check locally. The register cannot accept commands, dispatch an external worker, deploy or manage infrastructure.

## Set up the exercise

Copy `work-requests.json` and `work-request-journal.json` from `examples/workshop` and `examples/library` to separate private directories. Each pair uses the [version 1 solution contract](audit-log.md#audit-block-contract-version-1), a different `scope` and a blank journal. The journal must exist beside the manifest and match its scope; do not share one journal between projects.

In each copied manifest, put the local OS account names in `readers`. In `operators`, give each writing account a `grants` list and its own `credential` object. Follow the [local publication exercise](publications.md#exercise-with-synthetic-content) to generate a verifier with a throwaway passphrase. Use `request` for the requester, `approve` for a different operator, and `execute` for the operator running the test. Readers without grants can only list and inspect. Use different reader memberships to exercise project isolation. Set `WORK_REQUESTS_LANG=nl` for Dutch.

Only trusted exercise accounts should have filesystem access. For multiple Unix accounts, use a private, setgid directory with a project-specific group, group write and search access, and a journal readable by that group (for example, directory `2770`, files `0660`). Journal updates replace the file atomically and retain its file mode. Local OS identity and terminal reauthentication are exercise boundaries, not production authentication or protection against accounts with direct write access. Do not commit populated manifests or journals.

## Submit, inspect, approve, run

Set `project` to the path of a copied manifest. Generate a random token once per intended submission, and reuse it only to retry that same submission. Confirm each new write by typing `CONFIRM` (`BEVESTIG` in Dutch), then enter the exercise passphrase at the hidden prompt.

```sh
token=$(python3 -c 'from uuid import uuid4; print(uuid4().hex)')
# Requester: use the returned public request ID as $id, not the token.
python3 work_requests.py "$project" submit sample-complete --token "$token"
python3 work_requests.py "$project" list
python3 work_requests.py "$project" show "$id"
# Independent approver: approve the request at the revision just inspected.
python3 work_requests.py "$project" approve "$id" --revision 1
# Executor: confirm the approved revision before running.
python3 work_requests.py "$project" run "$id" --revision 2
python3 work_requests.py "$project" show "$id"
```

A repeat from the same requester in the same project returns the existing ID and current state without creating or running work. A different case with the same token is refused. The `sample-partial` and `sample-unavailable` cases exercise one and zero verified checks, respectively, out of two. These are terminal outcomes, not successful completion or cancellation. The register does not retry them; use a new token to request new work.

Use `revoke ID --revision N` as an approver to withdraw an outstanding approval. A revoked request cannot run unless another explicit approval is recorded; loss of the original approver's project grant also blocks execution while that grant is absent. Use `cancel ID --revision N` as the original requester to cancel before execution. If execution records a result first, cancellation is refused and the result remains. If cancellation records first, execution is refused. Inspect again if the state or revision changes while confirming.

`show` reports state, decision history and a bounded result, not operator identities, submission tokens or adapter diagnostics. The private journal retains operator identities and token digests, but not raw tokens, passphrases or adapter diagnostics. No external worker is configurable; enabling one would require separate execution and data-policy approval.

Exit `0` means the requested register action completed, including recording a partial or unavailable synthetic result. Exit `1` means refused or register unavailable; `2` means invalid arguments or project configuration. Verify locally with `python3 -m unittest discover -s tests -p test_work_requests.py -v`.
