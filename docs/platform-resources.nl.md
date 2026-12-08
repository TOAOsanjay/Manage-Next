# Bekijk platformmiddelen

[English](platform-resources.md) | Nederlands

Open de lijst en kies een middel om het type, de levenscyclus en de vastgelegde gezondheid te bekijken. Afhankelijk van wat de oplossing heeft goedgekeurd, tonen de details ook relaties, diagnostiek, meetwaarden en een samenvatting van het waargenomen netwerkbeleid. De twee voorbeeldoplossingen zijn fictief. Deze weergave maakt geen verbinding met een platform, voert geen controles uit en wijzigt geen middelen of beleid.

## Start een van de oplossingen

Voer vanuit de projectmap één of beide opdrachten uit in aparte terminals:

```sh
python3 resources.py examples/workshop/resources.json --user workshop-reader
python3 resources.py examples/library/resources.json --user catalog-reader --port 8081
```

Kies bij elke vraag een tijdelijk lokaal wachtwoord en meld je aan op het getoonde adres. Gebruik geen echt wachtwoord opnieuw en stel de loopbackserver niet beschikbaar via een proxy of tunnel. Gebruik `--port 0` voor een vrije poort en Ctrl+C om te stoppen. Stel `RESOURCES_LANG=nl` in voor Nederlandstalige hulp, vragen en de startpagina. De taallink houdt het gekozen middel geopend.

## Oplossingscontract (versie 1)

Elke oplossing gebruikt de bestaande versie, naam, leestoegang en mapgrens van de [auditbouwsteen](audit-log.nl.md), met deze velden:

| Veld | Waarde |
| --- | --- |
| `adapter` | `synthetic-json`, de inventarisadapter. |
| `inventory` | Relatief pad naar een apart UTF-8-JSON-bestand in de oplossingsmap (maximaal 256 KiB). |
| `resource_ids` | Lijst met openbare ID’s binnen het toegestane bereik, zonder dubbele waarden. Gebruik 1–63 kleine ASCII-letters, cijfers of koppeltekens; begin met een letter of cijfer. |
| `observations` | Optioneel object met waarnemingscategorieën als sleutels. Elke goedgekeurde categorie vereist een `adapter`, een relatief `source`-pad in dezelfde oplossingsmap en een niet-lege lijst `fields`. Weggelaten categorieën worden niet gelezen of getoond. |

De inventaris gebruikt middel-ID’s als sleutels. Alleen ID’s uit het manifest zijn zichtbaar. De lijst toont het ID en `kind` (`service` of `storage`); de details voegen `lifecycle` (`active` of `inactive`) en `health` (`healthy`, `degraded` of `unhealthy`) toe. Verplaats bestaande `diagnostics` uit de inventaris naar een goedgekeurde diagnostiekbron; de inventaris verleent geen toegang meer tot dat veld.

| Categorie | Adapter | Velden die je kunt goedkeuren |
| --- | --- | --- |
| `relationships` | `synthetic-relationships` | `depends_on`: lijst met openbare middel-ID’s; alleen ID’s binnen het toegestane bereik van dezelfde oplossing zijn zichtbaar. |
| `diagnostics` | `synthetic-diagnostics` | `codes`: lijst met `probe_failed`, `capacity_low`, `dependency_unavailable`, `restart_observed` of `ready`. |
| `metrics` | `synthetic-metrics` | `cpu_percent`, `memory_percent`: gehele percentages van 0 tot 100. |
| `network_policy` | `synthetic-network-policy` | `ingress`, `egress`: `restricted` of `not_restricted` zoals vastgelegd in het voorbeeld, geen connectiviteitscontrole. |

Elke adapter leest een lokaal UTF-8-JSON-object met middel-ID’s als sleutels (maximaal 256 KiB). Een bron met meetwaarden kan bijvoorbeeld `{"workshop-queue":{"age_seconds":25,"cpu_percent":42}}` bevatten. `age_seconds` is de leeftijd in gehele, niet-negatieve seconden ten tijde van de inspectie in het fictieve scenario, niet de leeftijd van het lokale bestand of een live meting. De detail-API geeft elke goedgekeurde categorie terug als object met `state` en, wanneer bruikbaar, de goedgekeurde waarden. Relaties met ID’s buiten het toegestane bereik, onbekende diagnostische codes en niet-goedgekeurde velden worden weggelaten voordat resultaten worden getoond of ingekort. Ruwe logs, vrije tekst, beleidsregels, aanmeldgegevens en configuratie blijven buiten de uitvoer. Gebruik geen geheimen of gevoelige namen als openbare ID’s.

Plaats voor integratie `resources.create_app(config_path)` achter een vertrouwde gateway die TLS en authenticatie afhandelt en WSGI `REMOTE_USER` instelt. Geef alleen vertrouwde beheerders schrijfrechten op het manifest en de map van de momentopname; geef de app alleen leesrechten. Elk verzoek vereist leestoegang tot de oplossing. Waarnemingsbronnen worden alleen gelezen bij details van een bestaand middel binnen het toegestane bereik. Headers verlenen geen toegang. HTML (`GET /`) en JSON (`GET /api/resources`) ondersteunen `?resource=<id>` voor details en `?lang=nl` voor Nederlandstalige interfaceberichten. Andere methoden worden geweigerd.

- **Afwezig:** er zijn geen middelen binnen het toegestane bereik, of er zijn geen goedgekeurde waarden vastgelegd voor de categorie. Een onbekend middel of een middel buiten het bereik levert dezelfde `404` op.
- **Verouderd:** een goedgekeurde waarneming is in het scenario ouder dan 300 seconden. De waarden worden niet getoond, ook niet als de lijst anders onvolledig zou zijn.
- **Onvolledig:** de inventaris toont maximaal 20 toegestane middelen. Relaties en diagnostiek tonen maximaal drie verschillende goedgekeurde waarden in de vastgelegde volgorde. Een middel buiten de inventarislimiet kun je nog openen via het openbare ID.
- **Niet beschikbaar:** een ontbrekende, onleesbare, ongeldige of te grote inventaris geeft `503`. Als een waarnemingsbron faalt of een goedgekeurde waarde ongeldig is, is alleen die categorie niet beschikbaar. Geen van beide antwoorden geeft adapterfouten prijs.

## Rust-addon

Dit blok wordt ook opgeleverd als een geïsoleerde Rust-addon, `mn-resources` (crate `addon-catalog-resources`), op de samengevoegde Phase-1-kern — hetzelfde contract, dezelfde projectie en statussen, beoordeeld door dezelfde tests. Bouw met `(cd rust && cargo build)`; draai de acceptatiesuite ertegen met `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_resources.py` (beweringen ongewijzigd). De zelfstandige starter-pariteit is `mn-resources CONFIG --user NAAM [--port POORT]`; de gehoste addon (`mn-resources serve --config CONFIG --port PORT`) wordt door de core-gateway gestart. Zie [rust-spike.nl.md](rust-spike.nl.md) en het [groepsverslag](catalog-resources-family.nl.md).

## Lokaal toetsen

```sh
python3 -m unittest discover -s tests -p test_resources.py -v
```

De tests toetsen beide oplossingen en talen, weigering tussen oplossingen, beperking tot toegestane velden, onvolledige resultaten en adapterfalen zonder externe diensten. Het groepsoverschrijdende pad (geconfigureerde dienst, capaciteit, opslag en overdracht) wordt getuigd door `tests/test_catalog_resources_family.py`.
