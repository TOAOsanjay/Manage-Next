# Lees financiële rapporten en leg een handmatige aangifte- of betaalstatus vast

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
    for grant in ("readers", "exporters", "reviewers", "assertion_reporters"):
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
| `assertion_reporters` | Afzonderlijke selectie uit `readers` voor `--record-assertion`. Een ontbrekende of lege lijst schakelt de handeling uit. |
| `ledger` | Pad naar een afzonderlijke JSON-export binnen de oplossing, relatief ten opzichte van het configuratiebestand. |
| `anchor`, `period_days` | Begin van de eerste periode (`YYYY-MM-DD`) en een positief geheel aantal UTC-dagen per periode. |
| `categories` | Koppeling van categoriesleutels met kleine letters aan `income` of `expense`. |
| `policy` | `mode: synthetic-test-only`, `id` beginnend met `test-`, `jurisdiction` beginnend met `TEST-`, een `currency` van drie hoofdletters en een niet-lege selectie `basis_categories`. Er wordt geen echt belastingbeleid meegeleverd. |
| `policy_approval` | Pad naar een afzonderlijk JSON-bestand binnen de oplossing, beheerd door de beheerder. `solution` (de `name` uit de configuratie), `anchor`, `period_days`, `categories` en het volledige `policy` moeten overeenkomen. Het commando maakt geen goedkeuringen aan. |
| `review_events` | Pad naar het JSON-auditlogboek binnen de oplossing, in een bestaande map. De eerste beoordeling of handmatige melding maakt het aan. |

Geef `mode`, `solution`, `jurisdiction` en `currency` op in het grootboek; die moeten overeenkomen met de configuratie. Geef de inbegrepen `coverage_start` en uitgesloten `coverage_end` op als UTC-tijdstippen (`YYYY-MM-DDTHH:MM:SSZ`). De `entries`-lijst heeft één object per boeking: een unieke `id` (ASCII-letters, cijfers, koppeltekens of underscores), UTC-tijdstip `time` binnen de dekking, ingestelde `category` en niet-negatief geheel bedrag `amount_minor`. Publiceer volledige exports door bestanden atomair te vervangen. Voor het nettobedrag worden uitgaven afgetrokken van inkomsten; voor de testgrondslag gebeurt dezelfde aftrekking binnen alleen de ingestelde testcategorieën. Er vindt geen afronding, valutaomrekening of berekening van belastingtarieven plaats.

De twee voorbeelden bevatten goedgekeurde instellingen voor **uitsluitend fictieve rechtsgebieden**. Geldig testbeleid alleen is niet voldoende: ontbrekende, onleesbare of afwijkende goedkeuring blokkeert voorbereiding, export, beoordeling en handmatige melding. Laat gebruikers die alleen mogen melden niet naar de goedkeuringsbestanden schrijven.

## Exporteer en beoordeel

Een volledig gedekte periode kan een gemeten nul opleveren. Ontbrekende, onvolledige of ongeldige gegevens leveren geen bedragen, export, beoordeling of melding op. Met exportrecht schrijft `--export` periode- en beleidsgrenzen, gebruiksbeperkingen, totalen, de interne beoordelingsstatus en de meest recente handmatig gemelde aangifte- en betaalstatus naar standaarduitvoer. Bronregels, boekings-ID’s, bewijsverwijzingen, lokale paden en auditgeschiedenis blijven buiten de export. Stuur de standaarduitvoer alleen door naar een bestemming met de juiste toegangsrechten; het commando stuurt zelf niets naar een ontvanger of externe dienst.

Elke periode begint als concept. `--mark-reviewed` legt de beoordeling vast van precies de geselecteerde boekingen en de configuratie waarmee is gerekend. Wijzigen boekingen binnen de periode of wijzigt het gebruikte rekenbeleid, dan moet de nieuwe versie worden beoordeeld. Een herhaalde beoordeling van dezelfde versie voegt geen dubbele gebeurtenis toe. Het lokale logboek is de bron van de status. Het gebruikt de velden `time`, `actor`, `action` en `outcome` van de auditviewer, aangevuld met informatie over het bereik en de versie voor herleidbaarheid. Bewaar het bij de oplossing; verwijderen wist de beoordelingsgeschiedenis. Beoordelen doet geen aangifte, geeft geen toestemming voor een betaling en keurt het beleid niet goed.

## Leg een handmatige melding vast

1. Lees het rapport voor de gewenste afgesloten periode. Gebruik het versiekenmerk op de regel `Aangifte` of `Betaling`, of lees `manual_assertions.filing.update_token` of `manual_assertions.payment.update_token` uit een bevoegde export.
2. Meld `filed` (ingediend) of `not-filed` (niet ingediend) voor aangifte, of `paid` (betaald) of `not-paid` (niet betaald) voor betaling. Bijvoorbeeld met het aangifteversiekenmerk van Workshop uit stap 1:

   ```sh
   FINANCE_LANG=nl python3 finance.py "$demo/workshop/finance.json" --as-of 2026-07-07 \
     --record-assertion filed --expect-assertion "$filing_token" --evidence test-filing-receipt
   ```

De bewijsverwijzing begint met `test-`, gevolgd door 1–80 ASCII-letters, cijfers, koppeltekens of underscores. Het is een kenmerk dat de melder opgeeft, geen bijlage, URL of bewijs dat iets is gebeurd. Het commando raadpleegt geen externe bron en verifieert de melding niet onafhankelijk. Geen melding (`reported_status: null`) betekent niet dat iemand heeft gemeld dat er geen aangifte of betaling was. `independently_verified` is altijd `false`; het rapport en de interne beoordeling veranderen dat niet.

Een melding hoort bij de exacte rapportversie en staat los van de interne beoordeling en het andere type melding. Als het rapport of de gekozen melding sinds het lezen is gewijzigd, wordt niets vastgelegd. Lees het huidige rapport voordat je beslist of je het opnieuw probeert. Correcties voegen een gebeurtenis toe aan het auditlogboek en wissen de eerdere melding niet. Het logboek bevat het account van de melder, het beleid, de periode, de rapportversie en de bewijsverwijzing, met de bestaande actie- en resultaatvelden van de auditviewer.

Gebruik vertrouwde privémappen voor configuratie, grootboek en logboek. Gebruik afzonderlijke oplossingen en serviceaccounts waar isolatie nodig is; lokale OS-rechten moeten rechtstreekse bestandstoegang afschermen. Het logboek is een operationeel auditspoor, geen fraudebestendige opslag. De testmarkering anonimiseert klantgegevens niet en maakt ze niet fictief.

Afsluitcode `0` betekent dat de gevraagde actie is gelukt. `1` betekent dat toegang is geweigerd, bruikbare brongegevens of de logboekstatus niet beschikbaar waren of een wijziging in conflict kwam. `2` betekent ongeldige argumenten of configuratie, ontbrekende of afwijkende goedkeuring, ontbrekende bewijsverwijzing of versiekenmerk, of geen afgesloten periode.

## Controleer lokaal

```sh
python3 -m unittest discover -s tests -p test_finance.py -v
```

De tests voeren het werkelijke commando in beide talen uit op privékopieën van de fictieve voorbeelden. Ze gebruiken geen extern account, betaling, aangifte of actieve dienst.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag financiën, kosten en leveranciers](finance-family.nl.md).
