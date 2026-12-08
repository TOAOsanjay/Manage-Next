# Beheer oplossingsonboarding

[English](solution-onboarding.md) | Nederlands

Deze tool beheert het geconfigureerde onboardingproces van één oplossing over fictieve stappen: `list` en `show` rapporteren eerlijke voortgang met revisienummers, `next` toont welke stappen nu kunnen worden opgepakt, `advance` legt de expliciete voltooiing of een eerlijke mislukking van één stap vast, en `skip` legt een overslag vast onder de goedgekeurde overslagregels. Controles van vereisten worden bij elke schrijfactie afgedwongen, herpogingen behouden alle eerdere voortgang, en afronding is altijd expliciet - niets voltooit een stap impliciet. Voortgangsindicatoren beslissen nooit verificatie of publicatie: die besluiten horen bij hun eigen registers en het onboardingjournaal kent geen veld waarin een oordeel zou kunnen staan. Dit blok is rechtstreeks opgeleverd als geïsoleerde Rust-addon (`rust/crates/addon-onboarding`, binair `mn-onboarding`); er bestaat geen Python-module, dus de acceptatiesuite `tests/test_solution_onboarding.py` is het contract en beoordeelt het binair op elke backend via de commandomap van de harness.

## Zet de oefening op

Kopieer `solution-onboarding.json` en `onboarding-journal.json` uit `examples/workshop` en `examples/library` naar aparte privémappen. Elk paar gebruikt het [oplossingscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1) uitgebreid met de velden `journal`, `mode`, `scope` en `operators`, een eigen `scope` en een journaal met fictieve voortgang. Het journaal moet naast het manifest liggen en bij de scope passen; deel het niet tussen oplossingen.

Zet in elk gekopieerd manifest de lokale OS-accountnamen in `readers`. Geef in `operators` elk voortstuwend account de `advance`-machtiging en een eigen `credential`-object. Volg de [lokale publicatieoefening](publications.nl.md#oefenen-met-fictieve-inhoud) om een verifier met een wegwerpwachtzin te genereren. Lezers zonder machtiging kunnen alleen lijst en detail bekijken. Zet `SOLUTION_ONBOARDING_LANG=nl` voor Nederlands.

Het proces zelf is goedgekeurd beleidsgegeven in het manifest - het blok kent geen ingebouwd proces:

```json
"onboarding": {
  "scope": "workshop",
  "approval": "synthetic-test-only",
  "steps": [
    {"id": "0b1c2d3e4f5a60718293a4b5c6d7e8f1", "name": "Inventory the services of this solution",
     "requires": [], "sensitive": false, "skippable": false},
    {"id": "1c2d3e4f5a60718293a4b5c6d7e8f1a2", "name": "Prepare the synthetic accounts",
     "requires": ["0b1c2d3e4f5a60718293a4b5c6d7e8f1"], "sensitive": false, "skippable": false}
  ]
}
```

De plan-`scope` moet bij de oplossing passen en `approval` moet `synthetic-test-only` zijn. Stappen (1-64) hebben een uniek id van 32 kleine hexadecimale tekens, een weergavenaam, `requires` met andere stappen uit hetzelfde plan (acyclisch, geen zelfverwijzing) en de twee besturingsvlaggen: `sensitive` stappen worden alleen voltooid achter een getypte bevestiging en verse wachtzinauthenticatie, en alleen `skippable` stappen mogen worden overgeslagen. Een geconfigureerd maar ongeldig plan maakt de hele oplossingsconfiguratie ongeldig; zonder plan blijft het register gesloten - er wordt niets gevolgd of opgepakt. Het bevestigen van producteigenaarschap en het toepasselijke beleid vóór het inschakelen van gevoelige stappen is een dienstenbesluit; in deze oefening is het expliciet goedgekeurde plan de synthetische belichaming daarvan, en elke gevoelige schrijfactie bevestigt het interactief opnieuw.

Het journaal legt voortgang per stap vast onder de stap-ids van het plan: pogingen (`outcome` `completed` of `failed`, met reden) en goedgekeurde overlagen (met reden). Mislukte pogingen mogen zich herhalen - dat is het herpoogspoor - en niets mag volgen op een voltooide poging of een overslag. Het register is append-only onder een exclusieve directorylock met atomische, modusbehoudende schrijfacties.

Alleen vertrouwde oefenaccounts mogen bestandssysteentoegang hebben. Gebruik voor meerdere Unix-accounts een privé setgid-map met een oplossingsgroep, groeps-schrijf- en zoektoegang en een journaal dat door die groep leesbaar is (bijvoorbeeld map `2770`, bestand `0660`). Lokale OS-identiteit en herauthenticatie via de terminal zijn oefengrenzen, geen productieauthenticatie of bescherming tegen accounts met directe schrijftoegang. Leg geen gevulde manifests of journalen vast in git.

## Volg de voortgang

Zet `solution` op het pad van een gekopieerd manifest. Elk schrijfdoel is vastgezet als `ID:REVISIE`, met de revisie die `list`, `show` of `next` zojuist rapporteerde (`0` voor een stap zonder gebeurtenissen), en vereist een `--reason` die het journaal voor audit vastlegt.

```sh
mn-onboarding "$solution" list
mn-onboarding "$solution" show "$id"
mn-onboarding "$solution" next
# Leg een eerlijke mislukking vast (herpoogbaar, zonder ceremonie):
mn-onboarding "$solution" advance "$id:1" --outcome failed --reason "Batch verlopen; herpoging."
# Rond een stap expliciet af; gevoelige stappen vragen BEVESTIG (CONFIRM in het Engels) plus de wachtzin:
mn-onboarding "$solution" advance "$id:2" --outcome completed --reason "Afgerond op synthetisch bewijs."
# Sla alleen over onder een goedgekeurde overslagregel, altijd achter bevestiging en verse authenticatie:
mn-onboarding "$solution" skip "$id:0" --reason "De groep kent het product."
```

Een vereiste is vervuld wanneer die stap is voltooid of overgeslagen onder een goedgekeurde regel; schrijfacties op een stap met onvolledige vereisten worden geweigerd. Het voltooien van een stap meldt dat verificatie en publicatie aparte besluiten blijven - een voltooide onboardingstap is voortgang, nooit een goedkeuring. Uitkomsten zijn onderscheiden: `voortgang vastgelegd`, `mislukking vastgelegd` (eerdere voortgang behouden; herhaal wanneer gereed), `goedgekeurd overslaan vastgelegd`, `ongewijzigd` (reeds in de beoogde staat - een veilige no-op), `gewijzigd sinds inspectie` (verouderde revisie, of de configuratie of het plan veranderde tijdens het bevestigen - bekijk opnieuw) en weigeringen (`de vereisten zijn onvolledig`, `het overslaan van deze stap is niet goedgekeurd`, `de stap is reeds afgerond`, `geen dergelijke stap in deze oplossing`). Exit `0` betekent dat de beoogde staat is vastgelegd of reeds bereikt was; `1` betekent geweigerd, afgewezen of niet beschikbaar; `2` betekent ongeldige argumenten of oplossingsconfiguratie.

Als het journaal ontbreekt, corrupt is, een vreemde scope draagt of een stap buiten het goedgekeurde plan, meldt elk commando dat het register niet beschikbaar is en wordt niets geschreven. Een mislukte schrijfactie laat het journaal ongemoeid: herstel de situatie en herhaal hetzelfde commando op dezelfde revisie. `show` rapporteert staat, vlaggen, vereisten met hun staten en het vastgelegde spoor met redenen, maar nooit credentials, wachtzinnen of actorsidentiteiten buiten wat het privéjournaal voor audit bewaart.

## Handelingen en grenzen

| Handeling | Oplevering | Bewijs |
| --- | --- | --- |
| Voortgang inzien (`list`, `show`) | `mn-onboarding` CLI, `rust/crates/addon-onboarding` | `tests/test_solution_onboarding.py::test_inspection_is_scoped_and_bilingual` |
| Beschikbaarheidsoverzicht (`next`), niet-destructief | `plan::selection` | `test_next_requires_grant_and_never_writes` |
| Begrensde toegang, isolatie tussen oplossingen | readers + scope-gecontroleerd journaal | `test_inspection_is_scoped_and_bilingual`, `test_advance_requires_grant_confirmation_and_fresh_auth` |
| Controles van vereisten, onvolledige vereisten geweigerd | `plan::prerequisites_met` | `test_prerequisites_explicit_completion_and_approved_skips` |
| Expliciete afronding, nooit impliciet | `plan::decide_advance` | `test_prerequisites_explicit_completion_and_approved_skips` |
| Gevoelige stappen achter bevestiging + verse authenticatie | `confirm::confirm_and_authenticate` | `test_advance_requires_grant_confirmation_and_fresh_auth` |
| Goedgekeurde overslagregels, geweigerd overslaan | `plan::decide_skip`, plan-`skippable` | `test_prerequisites_explicit_completion_and_approved_skips`, `test_retry_preserves_progress_and_terminal_states` |
| Herpogingen, voortgang behouden bij fouten | append-only spoor van mislukte pogingen | `test_retry_preserves_progress_and_terminal_states` |
| Verouderde staat, gelijktijdige bevestiging | revisievastzetting + herladen onder de lock | `test_stale_state_and_concurrent_confirmation` |
| Niet beschikbaar register, afhankelijkheidsfout | strikte validatie + atomische schrijfactie | `test_inspection_is_scoped_and_bilingual`, `test_retry_preserves_progress_and_terminal_states` |
| Verificatie/publicatie blijven gescheiden | exact gebeurtenisschema; alleen `--outcome completed|failed` | `test_inspection_is_scoped_and_bilingual`, `test_advance_requires_grant_confirmation_and_fresh_auth` |

Beschikkingen voor aangrenzende handelingen: het daadwerkelijk uitvoeren van provisioningstappen hoort bij de turnkey-bootstrap en de providerlevenscyclus ([#2](https://github.com/TOAOsanjay/Manage-Next/issues/2), [#29](https://github.com/TOAOsanjay/Manage-Next/issues/29)-[#33](https://github.com/TOAOsanjay/Manage-Next/issues/33)) en het per-service keuzeproces van het ontwerprapport, niet bij dit voortgangsregister; verificatiebesluiten en uitzonderingen blijven opgeleverd door het verificatieblok ([#123](https://github.com/TOAOsanjay/Manage-Next/issues/123)); publicatiebesluiten blijven opgeleverd door `publications.py` en `release_notes.py`; credentialwaarden worden hier nooit vastgelegd - veilige credentialintake en kluisopslag zijn het secret-management-spoor van het ontwerprapport; het bevestigen van producteigenaarschap en beleidstoepassing is een dienstenbesluit vastgelegd in het goedgekeurde plan (domain-only). Geen enkele handeling is door deze oplevering vervallen verklaard.

Verifieer lokaal met `( cd rust && cargo build && cargo test -p addon-onboarding )` en `python3 -m unittest discover -s tests -p test_solution_onboarding.py -v` (dezelfde suite draait ook via de adapter: `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_solution_onboarding.py -v`).
