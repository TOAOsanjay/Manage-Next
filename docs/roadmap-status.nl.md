# Roadmapstatus: afstemmingsoverzicht

[English](roadmap-status.md)

Dit is bewijs van één afstemming, geen tweede tracker. De [roadmap-issue](https://github.com/TOAOsanjay/Manage-Next/issues/36) is de enige bron; de statussen hieronder zijn op 8 december 2026 van GitHub gelezen en de roadmap-issue is daarnaar gecorrigeerd. In die issue betekent een vinkje dat de issue gesloten is, niet dat de hele fase is opgeleverd.

## Regel

Elk vinkje in de roadmap-issue moet gelijk zijn aan de actuele status van de issue: gesloten issues hebben een vinkje, open issues niet. Elke sub-issue van de roadmap-issue moet precies in één faselijst staan. De [mijlpalen](https://github.com/TOAOsanjay/Manage-Next/milestones), de afhankelijkheden onder "blocked by" en de Engelse en Nederlandse structuur zijn ongewijzigd gelaten.

## Gecorrigeerde vinkjes

Deze issues hadden een vinkje terwijl ze open waren. Elk vinkje is verwijderd; geen enkele issue is gesloten, heropend, van label voorzien of hernoemd.

| Issue | Fase | Actuele status |
| --- | --- | --- |
| [#11](https://github.com/TOAOsanjay/Manage-Next/issues/11) Inventariseer alle handelingen | 01 Afbakening en inventaris | open |
| [#13](https://github.com/TOAOsanjay/Manage-Next/issues/13) Bouw twee complete oplossingen | 02 Herbruikbaar platform | open |
| [#14](https://github.com/TOAOsanjay/Manage-Next/issues/14) Identiteit, uitnodigingen en sessies | 02 Herbruikbaar platform | open |
| [#15](https://github.com/TOAOsanjay/Manage-Next/issues/15) Organisaties en relaties | 02 Herbruikbaar platform | open |
| [#16](https://github.com/TOAOsanjay/Manage-Next/issues/16) Orders, tegoeden en domeinprocessen | 02 Herbruikbaar platform | open |
| [#17](https://github.com/TOAOsanjay/Manage-Next/issues/17) Financiën, kosten en leveranciers | 02 Herbruikbaar platform | open |
| [#18](https://github.com/TOAOsanjay/Manage-Next/issues/18) Communicatie en moderatie | 02 Herbruikbaar platform | open |
| [#19](https://github.com/TOAOsanjay/Manage-Next/issues/19) Ondersteuning en kennis | 02 Herbruikbaar platform | open |

## Toegevoegde issues

Deze open issues waren native sub-issues van de roadmap-issue met een mijlpaal, maar ontbraken in elke faselijst. Elke issue is toegevoegd onder de fase van de mijlpaal die hij al had.

| Issue | Toegevoegde fase | Reden |
| --- | --- | --- |
| [#58](https://github.com/TOAOsanjay/Manage-Next/issues/58) Bewijs vroeg de eerste gebruikerswaarde | 02 Herbruikbaar platform | Mijlpaal 02; het meet de eerste waarde op één bestaande bouwsteen vóór de catalogus verbreedt. |
| [#57](https://github.com/TOAOsanjay/Manage-Next/issues/57) Verplaats of beëindig een project veilig | 05 Beheerbaar en geverifieerd | Mijlpaal 05; een beheerder beëindigt een project veilig met bewijs. |

## Open issues per fase

De aantallen zijn de open issues in elke faselijst van de roadmap-issue na de correctie. Vijf van de veertig sub-issues zijn gesloten: #1, #5, #8, #12 en #28.

| Fase | Gesloten | Open | Open issues |
| --- | ---: | ---: | --- |
| 01 Afbakening en inventaris | 1 | 1 | #11 |
| 02 Herbruikbaar platform | 2 | 17 | #13, #14, #15, #16, #17, #18, #19, #20, #21, #22, #23, #24, #25, #26, #27, #38, #58 |
| 03 Eerste installatie en vijf clouds | 2 | 6 | #2, #29, #30, #31, #32, #33 |
| 04 Uitbreiding naar drie servers | 0 | 1 | #6 |
| 05 Beheerbaar en geverifieerd | 0 | 5 | #3, #34, #37, #39, #57 |
| 06 Reproduceerbare release | 0 | 1 | #35 |
| Acceptatie van een nieuw project | 0 | 4 | #41, #42, #43, #44 |
| Totaal | 5 | 35 | |

## Verificatie

Een alleen-lezen script herlas de bewerkte issuetekst en de actuele status van elke issue in de repository, vergeleek elk vinkje met de status van de issue en telde de open issues per fase. Resultaat op 8 december 2026: 40 van 40 sub-issues precies één keer vermeld, 0 vinkjes die niet met de status van hun issue overeenkomen, en aantallen open issues per fase gelijk aan de tabel hierboven.
