# Plans and limits

English | [Nederlands](plans-and-limits.nl.md)

Compare synthetic plans, check the impact on one solution's usage, and approve a change without touching real entitlements. Pricing and retention policy are outside this workflow and require accountable approval.

## Try it locally

From the checkout, copy the examples to a temporary directory so the sample history stays unchanged:

```sh
trial=$(mktemp -d)
cp -R examples "$trial/"
python3 plans.py "$trial/examples/library/plans.json" --user library-plan-approver --port 0
```

Choose a disposable local password at the prompt. Open the printed loopback URL and sign in with that identity and password. From **Plans and limits**, **Plan catalog**, or **Change history**, select **Change plan or limits**. Choose **Small**, review the old limit, new limit, difference, usage and any overage, then confirm and re-enter your password to approve. Library has eight seats in use and Small allows five, so the preview shows three seats over the new limit. Approval records the overage; it does not remove any seats. After approval, **Change history** shows who approved which limits, when, and the usage reviewed at the time.

For the independent Workshop example, use `PLANS_LANG=nl python3 plans.py "$trial/examples/workshop/plans.json" --user workshop-plan-approver --port 0`. Both examples read the same catalog; approvals go only to the selected solution. The `library-plan-reader` and `workshop-plan-reader` identities can view their respective overview, catalog and history but cannot approve. Do not expose the workstation launcher over the network.

## Configure a solution

- Use a separate directory per solution and put the shared catalog one directory level above those directories. In `plans.json`, set `catalog` to the catalog filename without `.json`. `plans` lists the plan IDs authorized for this solution. The catalog file contains the plan names in English and Dutch and limits for seats and projects.
- Set a distinct `scope`, a display `name`, and the local `readers` and `approvers`. Every approver must also be a reader. Keep mode `synthetic-test-only`.
- Set `initial` to the starting plan and limits, and `usage` to current synthetic counts. Create the solution-owned `journal` in the same directory with `[]` for a new solution. The latest approved assignment is taken from the journal, not recomputed from catalog limits. To change the limits of an assigned plan, update its catalog entry and approve the new limits. Do not edit the initial assignment after recording approvals.
- Replace configuration and catalog files atomically. If the assignment, selected catalog plan or usage changes during review, start a new preview. If the catalog is missing or invalid, approval stops; the current assignment and history remain available while their sources are healthy.

Run the local checks with `python3 -m unittest discover -s tests -p test_plans.py`.
