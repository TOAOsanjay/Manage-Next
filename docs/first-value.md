# First-value trial protocol

[Nederlands](first-value.nl.md)

This protocol supports the early baseline in [roadmap #58](https://github.com/TOAOsanjay/Manage-Next/issues/58) and [PRD R03](https://github.com/TOAOsanjay/Manage-Next/issues/62). It is not the final two-operator release rehearsal. An unfamiliar operator must use the guide alone; a guide author or script is not independent observation.

## Measurement rules (set before the trial)

Start a monotonic timer immediately before creating the empty project directory. Stop when the operator first sees the fictional failed event in the running solution, not when the process starts. Record actual start and stop times, elapsed time, operator experience, language, machine and platform versions. Record provisioning separately, from its start to a healthy installed platform; do not include it in first-value time. If there is no installed platform, say so and do not claim the R03 trial passed.

Count each operator-initiated command, file edit, credential entry, navigation or selection as one manual intervention, including retries. Reading the guide and passive waiting do not count. Record each action and retry, interruptions, unexpected results and any assistance; do not move the boundary after a miss. The initial design targets are at most 30 minutes and five interventions. A miss is a finding, not a reason to alter the count. Test failure recovery and isolation after stopping the first-value timer and report their actions separately.


## Local preparation and recovery exercise

The existing [audit block guide](audit-log.md) defines the manifest, isolation and launcher. On a trusted workstation with Python 3, start with an empty directory outside this checkout; use fictional data only. Create `solution.json` and `events.json` inside it, using the contract in the guide. Include one `failed` event and grant only `trial-reader`. Launch `python3 auditlog.py /path/to/solution.json --user trial-reader --port 0` from the repository root, enter a temporary password privately, open the printed loopback address, sign in and select **Show failed attempts**. Record the event shown. This loopback launcher is not an installed platform or a production gateway.

For example, after creating the empty directory, put the following fictional records in its two files:

```json
{"version":1,"name":"Trial","events":"events.json","readers":["trial-reader"]}
```

```json
[{"time":"2026-01-01T00:00:00Z","actor":"fictional","action":"trial failure","outcome":"failed"}]
```

For recovery, stop the launcher, temporarily make the manifest version invalid, launch it again and record the refusal. Restore version `1`, restart and confirm the same event is visible. Do not repair by editing the block. For a cross-project read, create a separate second solution directory and identity; run the first solution with `--user` set to the second identity, authenticate to that process and request `/api/events`. Record the expected `403`. This tests the block's reader check, not filesystem isolation or a production identity provider. Stop both processes and remove only the disposable trial directories.

Publish sanitized observations: action log and counts, timings, visible outcome, failure and recovery, denied request, largest observed friction and its remedy or tracked follow-up. Never publish passwords, real customer events or credentials. If the run is scripted or by the author, label it accordingly and leave independent observation open.

## Local scripted evidence

On 2026-12-07 a guide author ran an automated local exercise against commit `6f8804481c4edf43074179df26ec58d72080b8b2`, Linux x86-64 and Python 3.14.4. No installed platform or provisioning was involved. From directory creation to an HTTP 200 page containing the fictional failed event took 0.087 seconds. This is script execution time, not an operator first-value measurement; manual interventions, operator experience and human friction were not observed.

Afterward, version `2` was rejected with exit code 2 before credentials; restoring version `1` returned HTTP 200 with the event. An authenticated second identity requesting the first solution's API received 403 without the event. This uses the local launcher and a separate second solution directory; it does not demonstrate platform-level isolation. The most apparent preparation obstacle is translating the contract into two valid files; the concrete examples above reduce that burden, but their effect has not been independently measured. An unfamiliar operator on an installed disposable platform, independent timings and interventions, and the largest *observed* friction and its fix remain open.
