# Lees financiële rapporten en beoordeel gegevens voor belastingvoorbereiding

[English](financial-reports.md) | Nederlands

Dit lokale commando toont inkomsten, uitgaven en het nettobedrag voor de laatst afgesloten UTC-periode. Het toont ook interne gegevens voor belastingvoorbereiding op basis van een ingestelde selectie van categorieën. De bedragen komen **uitsluitend uit fictieve testgegevens**. Ze zijn geen verschuldigde belasting, aangifte of juridisch advies. Interne beoordeling is geen beleidsgoedkeuring. Productiegebruik vereist afzonderlijke goedkeuring van de eigenaar van het domeinbeleid voor het betreffende rechtsgebied en wordt door dit commando niet ondersteund.

Gebruik [financiële afstemming](financial-reconciliation.nl.md) om fictieve brongegevens met het grootboek te vergelijken en bewijsstukken in te zien.
Gebruik het [grootboek met fictieve gegevens](financial-ledger.nl.md) om boekingen vast te leggen en periodes af te sluiten in plaats van een externe financiële export aan te leveren.

## Probeer twee onafhankelijke oplossingen

Kopieer de voorbeelden naar een privémap en geef je huidige lokale account toegang tot de kopieën:

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path

for name in ("workshop", "library"):
    path = Path(sys.argv[1]) / name / "finance.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    for grant in ("readers", "exporters", "reviewers"):
        config[grant] = [sys.argv[2]]
    path.write_text(json.dumps(config), encoding="utf-8")
PY
FINANCE_LANG=nl python3 finance.py "$demo/workshop/finance.json" --as-of 2026-07-07
python3 finance.py "$demo/library/finance.json" --as-of 2026-07-13
FINANCE_LANG=nl python3 finance.py "$demo/workshop/finance.json" --as-of 2026-07-07 --mark-reviewed
FINANCE_LANG=nl python3 finance.py "$demo/workshop/finance.json" --as-of 2026-07-07 --export
```

Workshop rapporteert netto 6.500 kleinste valuta-eenheden in EUR voor één dag. De testgrondslag is 7.500 omdat het testbeleid huur uitsluit. Library rapporteert een gemeten nul voor één week onder een ander testrechtsgebied en met een andere valuta. Met `FINANCE_LANG=nl` kies je Nederlandstalige hulp en meldingen; Engels is de standaard. De veldnamen en waarden van de JSON-uitvoer zijn taalonafhankelijk.

## Stel een oplossing in

Het commando gebruikt het [toegangscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1) en de [perioderegels van de operationele rapporten](operational-reports.nl.md). Een datum op een periodegrens selecteert de zojuist afgesloten periode. Anders kiest het commando de laatst afgesloten periode. Het begin telt mee en het einde niet; beide vallen om middernacht UTC. Zonder `--as-of` gebruikt het commando de huidige UTC-datum.

| Veld | Waarde |
| --- | --- |
| `version`, `name`, `readers` | `1`, de naam van de oplossing en de toegestane lokale OS-accounts. |
| `exporters`, `reviewers` | Afzonderlijke selecties uit `readers` voor `--export` en `--mark-reviewed`. Een lege lijst schakelt de handeling uit. |
| `ledger` | Pad naar een afzonderlijke JSON-export binnen de oplossing, relatief ten opzichte van het configuratiebestand. |
| `anchor`, `period_days` | Begin van de eerste periode (`YYYY-MM-DD`) en een positief geheel aantal UTC-dagen per periode. |
| `categories` | Koppeling van categoriesleutels met kleine letters aan `income` of `expense`. |
| `policy` | `mode: synthetic-test-only`, `id` beginnend met `test-`, `jurisdiction` beginnend met `TEST-`, een `currency` van drie hoofdletters en een niet-lege selectie `basis_categories`. Er wordt geen echt belastingbeleid meegeleverd. |
| `review_events` | Pad naar een afzonderlijk JSON-auditlogboek binnen de oplossing, in een bestaande map. De eerste beoordeling maakt het aan. |

Geef `mode`, `solution`, `jurisdiction` en `currency` op in het grootboek; die moeten overeenkomen met de configuratie. Geef de inbegrepen `coverage_start` en uitgesloten `coverage_end` op als UTC-tijdstippen (`YYYY-MM-DDTHH:MM:SSZ`). De `entries`-lijst heeft één object per boeking: een unieke `id` (ASCII-letters, cijfers, koppeltekens of underscores), UTC-tijdstip `time` binnen de dekking, ingestelde `category` en niet-negatief geheel bedrag `amount_minor`. Publiceer volledige exports door bestanden atomair te vervangen. Voor het nettobedrag worden uitgaven afgetrokken van inkomsten; voor de testgrondslag gebeurt dezelfde aftrekking binnen alleen de ingestelde testcategorieën. Er vindt geen afronding, valutaomrekening of berekening van belastingtarieven plaats.

## Exporteer en beoordeel

Een volledig gedekte periode kan een gemeten nul opleveren. Ontbrekende, onvolledige of ongeldige gegevens leveren geen bedragen, export of beoordeling op. Met exportrecht schrijft `--export` alleen periode- en beleidsgrenzen, gebruiksbeperkingen, totalen en de interne beoordelingsstatus naar standaarduitvoer. Bronregels, boekings-ID’s, lokale paden en auditgeschiedenis blijven buiten de export. Stuur de standaarduitvoer alleen door naar een bestemming met de juiste toegangsrechten; het commando stuurt zelf niets naar een ontvanger of externe dienst.

Elke periode begint als concept. `--mark-reviewed` legt de beoordeling vast van precies de geselecteerde boekingen en de configuratie waarmee is gerekend. Wijzigen boekingen binnen de periode of wijzigt het gebruikte rekenbeleid, dan moet de nieuwe versie worden beoordeeld. Een herhaalde beoordeling van dezelfde versie voegt geen dubbele gebeurtenis toe. Het lokale logboek is de bron van de status. Het gebruikt de velden `time`, `actor`, `action` en `outcome` van de auditviewer, aangevuld met informatie over het bereik en de versie voor herleidbaarheid. Bewaar het bij de oplossing; verwijderen wist de beoordelingsgeschiedenis. Beoordelen doet geen aangifte, geeft geen toestemming voor een betaling en keurt het beleid niet goed.

Gebruik vertrouwde privémappen voor configuratie, grootboek en logboek. Gebruik afzonderlijke oplossingen en serviceaccounts waar isolatie nodig is; lokale OS-rechten moeten rechtstreekse bestandstoegang afschermen. Het logboek is een operationeel auditspoor, geen fraudebestendige opslag. De testmarkering anonimiseert klantgegevens niet en maakt ze niet fictief.

Afsluitcode `0` betekent dat de gevraagde actie is gelukt. `1` betekent dat toegang is geweigerd, bruikbare brongegevens ontbreken of de beoordelingsstatus niet kon worden gelezen of geschreven. `2` betekent ongeldige argumenten of configuratie, of geen afgesloten periode.

## Controleer lokaal

```sh
python3 -m unittest discover -s tests -p test_finance.py -v
```

De tests voeren het werkelijke commando in beide talen uit op privékopieën van de fictieve voorbeelden. Ze gebruiken geen extern account, betaling, aangifte of actieve dienst.
