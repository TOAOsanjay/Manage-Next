# Manage-Next

English | [Nederlands](README.nl.md)

Manage-Next is a management platform in development. Its goal is to let people assemble solutions from reusable components. Each installation must work without accounts, domains or services from the original application.

**Status:** No installable release yet.

## Start a development session

Run `./manage-next` on your workstation, not a production VPS. On first use, the launcher downloads the pinned development environment and starts Oh My Pi (`omp`). Try asking: **Explore the structure of Manage-Next without changing any files.**

You need Linux or macOS, Python 3, Git and a configured `omp`. To prepare the environment and link the project without starting an agent, run `./manage-next --prepare`. For Orca workers, install the Orca app and CLI, then set `config/backend` in the local development environment to `orca`. No tmux required. Launcher messages are in English by default; use `MANAGE_NEXT_LANG=nl ./manage-next` for Dutch.

The agent works in your existing checkout. Its environment and session data live under `${XDG_STATE_HOME:-$HOME/.local/state}/manage-next/` and are reused on subsequent starts. New installations use `[local-only]`: no pull requests or automatic merges. To have workers open pull requests, change the existing `Manage-Next` entry in the local `data/projects.md` to `[direct-PR]`. Only `[direct-PR +yolo]` also allows Firstmate to merge work that passes checks and meets the task requirements. The launcher preserves your choice. This is not a sandbox: use an ordinary developer account without production credentials.

## Contribute

Write first-party identifiers, comments, tests, flags and translation keys in English. Provide all project documentation and user-facing messages in both languages: English by default, Dutch by choice. Put launcher translations in `locales/en.json` and `locales/nl.json`, not in the implementation. A [Dutch pull request template](PULL_REQUEST_TEMPLATE.nl.md) is available.

1. Search [Issues](https://github.com/TOAOsanjay/Manage-Next/issues) before opening one. For a bug, include the version, reproduction steps, expected result and actual result. For a proposal, explain who has the problem and how to tell when it is solved.
2. Add the issue to the [Manage-Next roadmap](https://github.com/users/TOAOsanjay/projects/2) through **Projects**, track its status there and work on a separate branch.
3. Build and test locally before each push. Choose checks that exercise the change; do not use GitHub Actions, even with a self-hosted runner. Link the issue in the pull request: `Closes #123` for completed work, `Refs #123` for partial work. Record the tested commit, commands, results and limitations. Update the evidence after each push.
4. Let GitHub delete the working branch after merge. If a pull request closes without merging, check for unique work and other open pull requests using the branch before deleting it. Age alone is not a reason to delete a branch.

### Publish release files

Build the intended files locally from a clean checkout of the release tag. Verify their contents and behavior. For an installable release, test both a clean installation and recovery from backup. Upload only the verified files to [Releases](https://github.com/TOAOsanjay/Manage-Next/releases) under the same tag. Record checks and known limitations in the release notes.

## Project skills

Use the full BMAD Creative Intelligence Suite for brainstorming and decisions. The brainstorming coach uses `bmad-brainstorming`; for design thinking, problem solving, innovation and storytelling, use the corresponding CIS workflow. See [project skills and local setup](SKILLS.md) for packages, licenses, dependencies and optional downloads.

## Extract components from manage-app

Migrate one user action at a time, not one directory at a time. Map the interface, API, data and permissions each action needs. Extract only the generic parts. A component is independent when a second solution can use it without changes to the platform core. Do not publish production configuration, customer data or the source application's Git history.

**First building block: [find failed attempts in an audit log](docs/audit-log.md).**
Run either sample solution locally with Python 3; no external service is required.

Use the [approved audit producers connection](docs/audit-producers.md) to read events from several approved synthetic producers in one scoped, redacted view with source and estimate provenance and retention boundaries.

Use the [backup and recovery status block](docs/recovery-status.md) to inspect coverage and recorded recovery tests without running a restore.

Use [backup execution and restore drills](docs/backup-execution.md) to run a synthetic backup and rehearse an isolated restore that preserves records and access grants.

Use [operational reports and trends](docs/operational-reports.md) to review closed reporting periods, deliver reports to a local receiver, or explore daily counts with small groups withheld. For the reporting and analytics family's reconciliation against the operation inventory and its local acceptance proof, see [the family record](docs/reporting-family.md).

Use the [financial reports and tax-preparation records](docs/financial-reports.md) to review synthetic figures for a closed period, record internal review and export scoped totals.

Use the [synthetic ledger](docs/financial-ledger.md) to inspect journal history, record an opening balance, post manual or synchronized entries, reverse a posting and close a period.

Use [promotional credits](docs/promotional-credits.md) to create and deactivate solution credits and review redemptions against synthetic transactions without posting to the ledger.

Use [cost observations and budgets](docs/cost-observations.md) to compare synthetic measured costs and forecasts with a period budget, record budget changes and export scoped results.

Use the [supplier register](docs/supplier-register.md) to check contract expiry, trace linked risk and cost evidence, and record operational review decisions.

For the finance, costs and suppliers family's reconciliation against the operation inventory and its local acceptance proof, see [the family record](docs/finance-family.md).

Use the [risk register](docs/risk-register.md) to review synthetic risks and evidence, reassess risks, and record time-limited acceptance.

Use [vulnerability-disclosure custody](docs/vulnerability-disclosure.md) to keep the desired disclosure policy, recipient verification, the signed publication and protected-report handling as separate evidence, with custody opening only on control-owner activation.

For the security-policy, risk and audit family's reconciliation against the operation inventory and its local acceptance proof, see [the family record](docs/security-family.md). For the support and knowledge family's reconciliation, see [its family record](docs/support-family.md).

For the communication and moderation family's reconciliation against the operation inventory and its local acceptance proof, see [the family record](docs/communication-family.md).

Use the [alert register](docs/alert-register.md) to inspect a monitoring snapshot and follow related incident links without changing either system.

Use the [operational signal register](docs/operational-signals.md) to explicitly acknowledge a current synthetic signal without changing a notification, incident or monitoring source.

Use the [incident register](docs/incident-register.md) to record synthetic responses, flag potential breaches and approve notices for local delivery to affected parties.

For the monitoring and incidents family's reconciliation against the operation inventory and its local acceptance proof, see [the family record](docs/monitoring-family.md).

Use the [platform resource inspection block](docs/platform-resources.md) to browse a solution's sample inventory, details, health and diagnostics without connecting to a live platform.

Use the [service catalog](docs/service-catalog.md) to check a service's reported health or confirm access to its approved management destination.

Use [plans and limits](docs/plans-and-limits.md) to compare synthetic plans, preview the effect on current usage, and approve a change for one solution.

Use the [support knowledge catalog](docs/support-knowledge.md) to read published articles and reuse response templates, or edit and publish them with the editor grant.

Use the [support case register](docs/support-cases.md) to triage synthetic cases, link related cases and confirm local message delivery.

Use the [feedback inbox](docs/feedback.md) to submit feedback, review proposals and distinguish a human decision from evidence of delivery.

Use the [local service status workflow](docs/service-status.md) to review both translations before publishing a notice, suppressing a proposal or withdrawing published copy.

Use the [change dossier register](docs/change-decisions.md) to record synthetic change proposals, notes and links, check and reserve windows, record decisions and outcomes, and review and close dossiers without executing changes.

Use the [local publication workflow](docs/publications.md) to draft bilingual copy, obtain an independent review, and schedule dispatch to a synthetic provider.

Use the [approved documentation reader](docs/documentation.md) to view and download an approved synthetic snapshot without treating its digest as live service status.

Use the [synthetic campaign and referral exercise](docs/campaigns.md) to review copy and audience, obtain consent through a confirmation code, dispatch to a local test provider and read aggregate results without sending externally or issuing rewards.

Use the [local media review queue](docs/media-review.md) to review synthetic media, record destination-specific consent and independent decisions, and dispatch to a local test destination. The same tool can run a [shared-content library](docs/media-review.md#run-a-shared-content-library) with protected downloads, curation, local rehearsal and revocable sharing.

Use [local release notes](docs/release-notes.md) to review, publish and withdraw bilingual synthetic notes linked to artifact evidence, without deploying anything.

Use the [local work request register](docs/work-requests.md) to submit, inspect and cancel project requests separately from approval to run a synthetic check.

Use the [automation emergency stop](docs/automation-stop.md) to observe an active, inactive or unknown stop state per solution and to engage or release the stop as separate, confirmed actions that deny synthetic automation while stopped.

Use [stalled upload recovery](docs/upload-recovery.md) to inspect a solution's synthetic stalled uploads, re-queue them for a local resume, or dispose of them irreversibly under an approved retention policy.

Use [approved data retention](docs/data-retention.md) to apply a solution's approved retention schedule to its synthetic analytics, communications and financial records: preview bounded deletions, honor legal holds, preserve required financial records, and dispose irreversibly behind a typed confirmation and fresh authentication.

Use [solution onboarding governance](docs/solution-onboarding.md) to track a solution-configured onboarding workflow over synthetic steps: prerequisite checks, retries that preserve progress, explicit completion, approved skip rules, and sensitive steps behind a typed confirmation and fresh authentication - never mixed up with verification or publication decisions.

Use the [personal profile and activity view](docs/personal-profile.md) to change your display name and review your own recent activity.

Use [account preferences](docs/account-preferences.md) to choose your interface language and optional notifications without changing your device appearance.

Use the [notification inbox](docs/notification-inbox.md) to open synthetic notifications and mark them as read individually or across all pages, without acknowledging incidents or approving changes.

Use the [invitation register](docs/invitation-register.md) to review synthetic invitations and pause or resume scheduled reminders without sending to recipients.

Use the [membership register](docs/memberships.md) to manage synthetic members, roles and partner relationships per solution; role changes need confirmation and a fresh passphrase, removal ends a member's relationships, and a reused ID starts a fresh membership.

Use the [verification decision register](docs/verification-decisions.md) to record synthetic verification approvals and denials and grant time-bounded exceptions; decisions need confirmation and a fresh passphrase, and an expired exception allows nothing.

Use the [scoped partner operations workspace](docs/partner-operations.md) to govern synthetic partner grants, room and group assignments, device pairing, display and physical control commands, incidents and reviewed shift handoffs; scoped actions need an active grant of the right authority class and room scope, every change needs confirmation and a fresh passphrase, offline devices are recorded as unavailable, and recorded commands never activate physical controls.

Use [protected scoped content ingestion](docs/content-ingestion.md) to pair synthetic clients, resume bounded chunked uploads into approved destinations, quarantine failed intake, and record approved external imports; a local receipt proves local finalization, never remote retention, and integration credentials stay disabled until their policy is approved.

Use [member access](docs/member-access.md) to invite a synthetic member, restrict that member's access and revoke sessions, with every refusal visible on the next request.

For the identity, invitations and sessions family's reconciliation against the operation inventory and its local acceptance proof, see [the family record](docs/identity-family.md).

For the early first-value measurement, use the [trial protocol and local evidence](docs/first-value.md). Independent observation on an installed platform remains open.

## Planned onboarding

The administrator chooses a provider, region and server size. Before incurring charges, onboarding must show the resources and permissions required and ask for approval. After deployment, the platform verifies that the administrator can sign in securely. If interrupted, it must show what already exists and how to resume or clean up.

Target providers: Hetzner Cloud, TransIP OpenStack, Azure, AWS and Infomaniak. The administrator follows the same steps; authentication and provisioning are implemented and tested per provider.

Use the [provider onboarding CLI](onboarding/README.md) to review resources, approve deployment, verify the first login and clean up.

Before ordering a VPS, review the [single-server K3s plan, installation instructions and local pod-loss test](profiles/k3s-single-server/README.md).

## Rust re-foundation

The approved TOAO design rebuilds the platform in Rust as isolated addons on a stable core, with Kubernetes as the product core. The first bounded spike (gates G0+G1) proves the pattern on the audit-log block: the Cargo workspace in `rust/`, the `mn` addon binary and the additive test harness adapter. The Python acceptance suite remains the judge. See [the Rust spike record](docs/rust-spike.md) for build commands, the addon-contract groundwork and the limits.

## Design criteria

- Start small on a single VPS. Each additional service needs a demonstrated purpose.
- Give deployment and daily administration separate, least-privilege permissions. Keep provider keys out of the repository, browser storage and logs.
- Default to encrypted connections, strong administrator authentication and explicit confirmation for irreversible actions.
- Test clean installation and recovery from backup. A successful build does not prove that an installation can be restored.
