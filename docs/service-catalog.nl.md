# Dienstgezondheid bekijken en een beheerdienst openen

[English](service-catalog.md) | Nederlands

De catalogus toont de laatste gezondheidswaarde uit een fictieve momentopname. **Onbekend** betekent dat er geen bruikbare waarneming is, niet dat er een storing is. De catalogus raadplegen maakt geen verbinding met een dienst. Een lezer kan de gezondheid bekijken; wie een dienst mag openen, kan ook de exacte bestemming beoordelen en toestemming vragen om erheen te gaan.

## De bibliotheekoplossing uitproberen

Kopieer het voorbeeld zodat de registratie buiten de checkout blijft:

```sh
sample=$(mktemp -d)
cp -r examples/library "$sample/library"
python3 resources.py "$sample/library/resources.json" --user catalog-reader --port 18781
```

Laat deze fictieve beheerdienst draaien. Gebruik in een tweede terminal dezelfde voorbeeldmap en start de catalogus:

```sh
CATALOG_LANG=nl python3 service_catalog.py "$sample/library/service-catalog.json" --user catalog-operator --port 0
```

Kies voor de twee starters verschillende tijdelijke wachtwoorden. Meld je aan op het getoonde catalogusadres. Kies **Toegang tot Bibliotheekindex beoordelen**, controleer het adres, vink de bevestiging aan en voer je **cataloguswachtwoord** opnieuw in. Het huidige tabblad verlaat de catalogus. Meld je apart aan bij de middelenweergave als `catalog-reader` met het **wachtwoord van de bestemming**. Er wordt niets op het beheerde platform uitgevoerd. Met **English** wijzig je de catalogustaal; `CATALOG_LANG=en` wijzigt ook de taal van de starter.

Start de catalogus als `catalog-reader` om alleen te lezen: de optie om te openen ontbreekt en rechtstreeks naar de beoordelingspagina gaan wordt geweigerd. Gebruik voor de onafhankelijke werkplaatsoplossing `examples/workshop`, `workshop-operator`, `workshop-reader` en bestemmingspoort `18782`. Kies bij een bezette poort een andere vrije loopbackpoort en pas het gekopieerde manifest daarop aan; keur geen onbekend luisterend proces goed.

## Rust-addon

Dit blok wordt ook opgeleverd als een geïsoleerde Rust-addon, `mn-service-catalog` (crate `addon-catalog-resources`), op de samengevoegde Phase-1-kern — dezelfde bestuurde overdracht, hetzelfde journaal en dezelfde bestemmingsafbakening, beoordeeld door dezelfde tests. Bouw met `(cd rust && cargo build)`; draai de acceptatiesuite ertegen met `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_service_catalog.py` (beweringen ongewijzigd). De zelfstandige starter-pariteit is `mn-service-catalog CONFIG --user NAAM [--port POORT]`; de gehoste addon (`mn-service-catalog serve --config CONFIG --port PORT`) wordt door de core-gateway gestart. In een gehost cluster wordt de per-aanvraag lokale wachtwoordverifier geleverd door de sessiegateway (werk voor een latere fase); de acceptatietoets levert die via de loopback-gateway, zodat een overdracht nooit zonder verifier opent. Zie [rust-spike.nl.md](rust-spike.nl.md) en het [groepsverslag](catalog-resources-family.nl.md).

## Configuratie en vertrouwensgrens

- Het manifest (versie 1) koppelt `readers`, een relatief pad naar de momentopname `health` en een verzameling `services` aan één oplossing. Elke dienst-ID heeft de weergavenamen `en` en `nl`, één exacte `destination` en `openers` uit de lezers van die oplossing. Met een lege lijst `openers` is de dienst alleen te bekijken. Herstart de catalogus na wijzigingen aan rechten of bestemmingen.
- Alleen het veld `health` van de bijbehorende dienst telt (`healthy`, `degraded`, `unhealthy`). Ontbrekende, onleesbare of ongeldige momentopnamen, ontbrekende diensten en onbekende waarden leveren **Onbekend** op. Waarnemingen kunnen geen diensten toevoegen of rechten of adressen wijzigen. Gezondheid verleent geen toegang en garandeert geen bereikbaarheid.
- Alleen `http://127.0.0.1:POORT/` met een optioneel eenvoudig pad wordt ondersteund: poort 1024–65535 en padsegmenten met ASCII-letters, cijfers, koppeltekens of underscores. Geen hostnamen, gebruikersgegevens, query's, fragmenten of gecodeerde paden. Gebruik een aparte poort onder beheer van de goedgekeurde fictieve bestemming. De catalogus stuurt geen verkeer door als proxy, sluit geen inhoud in en kan zelf niet worden ingesloten. De bestemming is verantwoordelijk voor eigen toegangscontrole, doorverwijzingen en insluitbeleid; stel geen omleidingsdienst of onvertrouwd luisterend proces in.
- De vertrouwde gateway levert `REMOTE_USER` en de aanvraaggebonden verifier `manage_next.reauthenticate`. Het dienstgebonden bevestigingsformulier verstuurt gegevens alleen naar de catalogus. Na goedkeuring verwijst een 303 naar de ingestelde URL, zonder het formulier door te sturen of toegang tot een bestemmingssessie te verlenen.
- Het bestand `catalog-openings.json` naast het manifest moet beginnen als `[]`. Voor POST-aanvragen van een oplossingslezer voor een bekende dienst registreert het UTC-tijd, gebruiker, `catalog.open:<dienst-ID>` en `success` of `failed`, nooit wachtwoorden of bestemmingsadressen. Succes registreert toestemming om door te gaan, niet dat de bestemming is bereikt. Een onbeschikbaar of ongeldig register verhindert openen. Houd de map privé; bekijk de registratie met `python3 auditlog.py "$sample/library/catalog-audit.json" --user catalog-auditor --port 0` (werkplaats: `workshop-auditor`). Een VM, externe gezondheidscontrole of productie-identiteit is niet nodig.
