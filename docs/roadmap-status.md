# Roadmap status: reconciliation record

[Nederlands](roadmap-status.nl.md)

This is evidence of one reconciliation, not a second tracker. The [roadmap issue](https://github.com/TOAOsanjay/Manage-Next/issues/36) is the single source of truth; the states below were read from GitHub on 8 December 2026 and the roadmap issue was corrected to match. In that issue a tick means the issue is closed, not that an entire phase has shipped.

## Rule

Every tick in the roadmap issue must equal the live state of its issue: closed issues are ticked, open issues are not. Every sub-issue of the roadmap issue must appear in exactly one phase list. The [milestones](https://github.com/TOAOsanjay/Manage-Next/milestones), the native blocked-by links and the English and Dutch structure were left unchanged.

## Ticks corrected

These issues were ticked while open. Each tick was removed; no issue was closed, reopened, relabelled or retitled.

| Issue | Phase | Live state |
| --- | --- | --- |
| [#11](https://github.com/TOAOsanjay/Manage-Next/issues/11) Inventory every operation | 01 Scope and inventory | open |
| [#13](https://github.com/TOAOsanjay/Manage-Next/issues/13) Build two complete solutions | 02 Reusable platform | open |
| [#14](https://github.com/TOAOsanjay/Manage-Next/issues/14) Identity, invitations and sessions | 02 Reusable platform | open |
| [#15](https://github.com/TOAOsanjay/Manage-Next/issues/15) Organizations and relationships | 02 Reusable platform | open |
| [#16](https://github.com/TOAOsanjay/Manage-Next/issues/16) Orders, credits and domain workflows | 02 Reusable platform | open |
| [#17](https://github.com/TOAOsanjay/Manage-Next/issues/17) Finance, costs and suppliers | 02 Reusable platform | open |
| [#18](https://github.com/TOAOsanjay/Manage-Next/issues/18) Communication and moderation | 02 Reusable platform | open |
| [#19](https://github.com/TOAOsanjay/Manage-Next/issues/19) Support and knowledge | 02 Reusable platform | open |

## Issues added

These open issues were native sub-issues of the roadmap issue with a milestone, but were missing from every phase list. Each was added under the phase whose milestone it already carries.

| Issue | Phase added | Reason |
| --- | --- | --- |
| [#58](https://github.com/TOAOsanjay/Manage-Next/issues/58) Prove first value before feature breadth | 02 Reusable platform | Milestone 02; it measures first value on one existing block before the catalogue expands. |
| [#57](https://github.com/TOAOsanjay/Manage-Next/issues/57) Move or retire a project safely | 05 Operable and verified | Milestone 05; an operator retires a project safely with evidence. |

## Open issues per phase

Counts are the open issues in each phase list of the roadmap issue after the correction. Five of the forty sub-issues are closed: #1, #5, #8, #12 and #28.

| Phase | Closed | Open | Open issues |
| --- | ---: | ---: | --- |
| 01 Scope and inventory | 1 | 1 | #11 |
| 02 Reusable platform | 2 | 17 | #13, #14, #15, #16, #17, #18, #19, #20, #21, #22, #23, #24, #25, #26, #27, #38, #58 |
| 03 First installation and five clouds | 2 | 6 | #2, #29, #30, #31, #32, #33 |
| 04 Three-server expansion | 0 | 1 | #6 |
| 05 Operable and verified | 0 | 5 | #3, #34, #37, #39, #57 |
| 06 Reproducible release | 0 | 1 | #35 |
| New-project acceptance | 0 | 4 | #41, #42, #43, #44 |
| Total | 5 | 35 | |

## Verification

A read-only script re-read the edited issue body and the live state of every issue in the repository, then compared each tick with its issue state and counted the open issues per phase. Result on 8 December 2026: 40 of 40 sub-issues listed exactly once, 0 ticks disagreeing with their issue state, and per-phase open counts equal to the table above.
