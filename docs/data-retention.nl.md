# Pas goedgekeurde gegevensbewaring toe

[English](data-retention.md) | Nederlands

Deze tool past het goedgekeurde bewaarbeleid van één oplossing toe op haar fictieve analyse-, communicatie- en financiële gegevens met begrensde, controleerbare levenscyclushandelingen: `preview` toont een begrensde, niet-destructieve selectie van gegevens die voor afvoer in aanmerking komen, en `dispose` verwijdert de gekozen payloads onomkeerbaar na een getypte bevestiging en verse wachtzinauthenticatie. Het blok kent zelf geen bewaartermijnen; elke termijn komt uit het expliciet goedgekeurde beleid in het oplossingsmanifest, en beleidseigenaren en juridische toepasselijkheid blijven beslissingen voor de dienst. Het raakt nooit naburige oplossingen of externe opslag. Dit blok is direct als geïsoleerde Rust-addon opgeleverd (`rust/crates/addon-retention`, binair `mn-retention`); de acceptatiejudge is de Python-suite `tests/test_data_retention.py`.

## Zet de oefening op

Kopieer `data-retention.json`, `retention-journal.json` en `retention-store.json` uit `examples/workshop` en `examples/library` naar aparte privémapjes. Elk drietal gebruikt het [oplossingscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1) uitgebreid met de velden `journal`, `store`, `mode`, `scope` en `operators`, een eigen `scope` en een journal plus payloadopslag gevuld met fictieve gegevens. Journal en store moeten naast het manifest staan en bij zijn scope horen; deel ze niet tussen oplossingen.

Zet in elk gekopieerd manifest de lokale OS-accountnamen in `readers`. Geef in `operators` elk afvoerend account het recht `dispose` en een eigen `credential`-object. Volg de [lokale publicatieoefening](publications.nl.md#oefenen-met-fictieve-inhoud) om een verifier met een wegwerpwachtzin te genereren. Lezers zonder het recht kunnen alleen opsommen en inzien. Stel `DATA_RETENTION_LANG=nl` in voor Nederlands.

Preview en afvoer vereisen een goedgekeurd bewaarbeleid in het manifest:

```json
"retention": {
  "scope": "workshop",
  "approval": "synthetic-test-only",
  "schedule": {"analytics": 30, "communications": 60, "financial": 90},
  "holds": ["3d4e5f60718293a4b5c6d7e8f0a1b2c3"]
}
```

De policy-`scope` moet overeenkomen met de oplossing, `approval` moet `synthetic-test-only` zijn, elk `schedule`-onderdeel moet een positief geheel aantal dagen zijn voor precies de drie categorieën, en `holds` somt de IDs van gegevens onder een juridische bewaarplicht op. Een gegeven is verlopen zodra het `closed_at`-tijdstip plus het aantal dagen van zijn categorie is verstreken; gegevens met de vlag `required` (financiële gegevens die de dienst moet bewaren) komen nooit in aanmerking; gegevens onder een bewaarplicht worden geweigerd. Zonder geldig beleid wordt elke preview en afvoer geweigerd terwijl inzien beschikbaar blijft. Een geconfigureerd maar ongeldig beleid maakt de hele oplossingsconfiguratie ongeldig. Het workshop-voorbeeld draagt een goedgekeurd beleid met één gegevensitem onder bewaarplicht; het library-voorbeeld heeft er bewust geen.

Alleen vertrouwde oefenaccounts mogen bestandssysteemtoegang hebben. Gebruik voor meerdere Unix-accounts een privé setgid-map met een oplossings-specifieke groep, groeps-schrijf- en zoektoegang, en een journal en store die door die groep leesbaar zijn (bijvoorbeeld map `2770`, bestanden `0660`). Updates vervangen beide bestanden atomisch en behouden hun bestandsrechten. Lokale OS-identiteit en terminal-herauthenticatie zijn oefengrenzen, geen productieauthenticatie of bescherming tegen accounts met directe schrijftoegang. Commit geen gevulde manifesten, journals of stores.

## Bekijk en voer gegevens af

Zet `solution` op het pad van een gekopieerd manifest. Elk `dispose`-doel wordt vastgezet als `ID:REVISIE`, met de revisie die `list`, `show` of `preview` zojuist rapporteerde, en vereist een `--reason` die het journal voor audit vastlegt. Bevestig elke afvoer door `BEVESTIG` (`CONFIRM` in het Engels) te typen en voer daarna de oefenwachtzin in bij de verborgen prompt.

```sh
mn-retention "$solution" list
mn-retention "$solution" show "$id"
# Begrensde, niet-destructieve preview: oudste verlopen gegevens eerst, maximaal --limit (1..100, standaard 25).
mn-retention "$solution" preview --limit 10
# Afvoer: onomkeerbaar, alleen onder het goedgekeurde beleid, begrensd op 100 doelen per commando.
mn-retention "$solution" dispose "$id:1" --reason "Bewaartermijn verstreken; maak capaciteit vrij."
```

Afvoer is tweefasig en crash-consistent: het journal legt eerst een duurzaam voornemen vast (`pending`), daarna worden de payloads in één atomische schrijfactie uit de store verwijderd, en tenslotte legt het journal de voltooiing vast (`disposed`). Als de payloadopslag niet beschikbaar is, rapporteert het commando de doelen als onvoltooid en eindigt het met `1`; het voornemen blijft duurzaam vastgelegd en herhaling van hetzelfde commando op de gerapporteerde revisie voltooit de afvoer precies één keer. Een voltooide afvoer herhalen is een veilige no-op (`unchanged`).

Een bulkcommando bevestigt één keer en beoordeelt daarna elk doel onafhankelijk, zodat deelresultaten accuraat worden gerapporteerd: elk doel eindigt als `disposed` (afgevoerd), `unfinished` (de payloadopslag faalde; herhaal om te voltooien), `unchanged` (reeds afgevoerd), `changed` (de revisie klopt niet meer - bekijk opnieuw), of geweigerd (`no such record`, `legal hold`, `required record preserved`, `retention period not elapsed`). Exit `0` betekent dat elk doel zijn bedoelde staat bereikte of al had; exit `1` betekent dat minstens één doel werd geweigerd, onvoltooid bleef of opnieuw bekeken moet worden; `2` betekent ongeldige argumenten of oplossingsconfiguratie. Als de staat, revisie of configuratie verandert terwijl je bevestigt - inclusief een aan het beleid toegevoegde bewaarplicht - wordt de actie na herauthenticatie geweigerd.

`show` rapporteert staat, categorie, afsluittijdstip, vereist-vlag, opgegeven omvang en vastgelegde acties met redenen, maar nooit payload-inhoud, andere operatoridentiteiten dan het vastgelegde auditspoor, of credentials. Het privéjournal behoudt actoridentiteiten en redenen, maar nooit wachtzinnen of payloads.

## Handelingen en grenzen

| Handeling | Oplevering | Bewijs |
| --- | --- | --- |
| Gegevens inzien (`list`, `show`) | `mn-retention` CLI, `rust/crates/addon-retention` | `tests/test_data_retention.py::test_inspection_is_scoped_and_bilingual` |
| Begrensde niet-destructieve preview | `preview --limit` | `test_preview_requires_grant_and_policy_and_is_bounded` |
| Afvoer onder het goedgekeurde beleid met bevestiging + verse authenticatie | `dispose ID:REVISIE --reason` | `test_dispose_requires_grant_confirmation_and_fresh_auth`, `test_disposal_honors_schedule_holds_and_required_records` |
| Verloopgrenzen per categorieschema | `plan::due` | `rust`-unittests + `test_disposal_honors_schedule_holds_and_required_records` |
| Juridische bewaarplichten nageleefd (beleidsgegevens, hercontroleerd onder de lock) | `plan::plan`, `cli::dispose` | `test_disposal_honors_schedule_holds_and_required_records`, `test_concurrent_confirmation_refuses_stale_state` |
| Vereiste financiële gegevens behouden | intake-vlag `required` | `test_disposal_honors_schedule_holds_and_required_records` |
| Afhankelijkheidsfalen + idempotent voltooien | tweefasig voornemen/voltooiing | `test_dependency_failure_keeps_a_durable_intent_and_retry_finishes` |
| Cross-scope-isolatie | scope-gecontroleerde journal en store | `test_inspection_is_scoped_and_bilingual` |

Beschikkingen voor aangrenzende handelingen: grenzen voor achtergrondarchivering horen bij [#161](https://github.com/TOAOsanjay/Manage-Next/issues/161); bewaartermijnen en bewaarplichten voor het auditlog horen bij [#50](https://github.com/TOAOsanjay/Manage-Next/issues/50); het veilig inplannen van accountverwijdering hoort bij [#52](https://github.com/TOAOsanjay/Manage-Next/issues/52); bewaartermijnen voor ondersteuning blijven opgeleverd in `support_retention.py` ([#93](https://github.com/TOAOsanjay/Manage-Next/issues/93)); het kiezen van bewaartermijnen, bewaarplichten en juridische toepasselijkheid is een dienstwaardig dienstbesluit dat in het goedgekeurde beleid wordt vastgelegd, niet in code (domain-only). Er zijn door deze oplevering geen handelingen buiten gebruik gesteld.

Verifieer lokaal met `( cd rust && cargo build && cargo test -p addon-retention )` en `python3 -m unittest discover -s tests -p test_data_retention.py -v` (dezelfde suite draait ook via de adapter: `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_data_retention.py -v`).
