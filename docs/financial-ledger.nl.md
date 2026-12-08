# Beheer een grootboek met fictieve gegevens

[English](financial-ledger.md) | Nederlands

Bekijk het beginsaldo, boekingen, bronverwijzingen, tegenboekingen en periodebesluiten in één lokaal journaal. Gebruik **alleen fictieve testgegevens**. Dit commando kiest geen boekhoudbeleid, maakt geen verbinding met banken, voert geen betalingen uit en verstuurt geen gegevens.

## Stel een oplossing in

Begin met een privékopie van het voorbeeld `workshop`. Volg de [instructies voor financiële afstemming](financial-reconciliation.nl.md#probeer-twee-onafhankelijke-oplossingen) om je lokale OS-account toegang te geven tot de financiële configuratie, de afstemmingsconfiguratie en hun bron. Stel `ledger` in de kopie van `finance.json` in op een nieuw pad, bijvoorbeeld `managed-journal.json`. Laat de oude export intact. De beheerder kiest het beginsaldo; het commando leidt het niet af uit die export en neemt het niet over.

Sla dit op als `ledger-operator.json` naast `finance.json` en vervang `je-lokale-account` door het account waarmee je de commando’s uitvoert. Gebruik afzonderlijke oplossingsmappen en accounts waar scheiding nodig is.

```json
{
  "version": 1,
  "name": "Workshop",
  "finance": "finance.json",
  "reconciliation": "reconciliation.json",
  "readers": ["je-lokale-account"],
  "posters": ["je-lokale-account"],
  "synchronizers": ["je-lokale-account"],
  "reversers": ["je-lokale-account"],
  "closers": ["je-lokale-account"]
}
```

De naam moet overeenkomen met de financiële configuratie. Die configuratie bepaalt het fictieve toepassingsgebied, de valuta, de categorieën en de UTC-kalender (`anchor`, `period_days`). Een gebruiker moet in beide configuraties leesrecht hebben en bevoegd zijn voor de gevraagde wijziging. Elke bevoegdhedenlijst mag leeg zijn; laat `reconciliation` weg als je geen synchronisatiebron gebruikt. Voor synchronisatie zijn ook importrecht voor afstemming en toegang tot elke leverancier in het pakket nodig. Bescherm de configuratie en journaalmap met OS-rechten; het auditspoor is niet fraudebestendig voor iemand met rechtstreekse bestandstoegang.

## Boeken, inzien en corrigeren

Deze commando’s gebruiken de datums en de categorie uit het Workshop-voorbeeld. Sluit een periode pas af nadat die in UTC voorbij is. Stel `FINANCE_LANG=nl` in voor Nederlandstalige uitvoer; de optienamen blijven gelijk.

```sh
export FINANCE_LANG=nl
ledger="$demo/workshop/ledger-operator.json"
python3 ledger.py "$ledger" --open 5000 --reason 'Fictief beginsaldo'
python3 ledger.py "$ledger" --manual sample-cash 2026-07-06T09:00:00Z sales 1500 --reason 'Fictieve verkoop'
python3 ledger.py "$ledger" --sync local-export --reason 'Boek fictieve bronrecords'
python3 ledger.py "$ledger" --reverse sample-cash sample-correction 2026-07-06T10:00:00Z --confirm sample-cash --reason 'Corrigeer fictieve verkoop'
python3 ledger.py "$ledger" --close 2026-07-06 --confirm 2026-07-06 --reason 'Fictieve periode beoordeeld'
python3 ledger.py "$ledger"
python3 ledger.py "$ledger" --audit
```

- Leg het beginsaldo eenmalig vast op de ingestelde openingsdatum, in kleinste eenheden. Het mag negatief zijn en telt niet mee als inkomsten of uitgaven. Boekingen gebruiken niet-negatieve gehele bedragen in kleinste eenheden en unieke ID’s. Een tegenboeking voegt een tegengestelde mutatie toe met een eigen ID en een verwijzing naar het origineel. Het origineel blijft ongewijzigd. Boek tegen in een nog open periode, op of na het tijdstip van de oorspronkelijke boeking. Je kunt een tegenboeking niet tegenboeken en een boeking niet tweemaal tegenboeken.
- Synchronisatie gebruikt boekings-ID’s, tijdstippen, categorieën en bedragen uit het gekozen lokale pakket. Het journaal bewaart bron- en record-ID’s en een digitale vingerafdruk van het bewijs. Het neemt het document niet over en legt geen afstemmingsresultaat vast. Ongewijzigde records worden overgeslagen; een conflict blokkeert het hele pakket.
- Sluit steeds de eerstvolgende periode af. Het begin telt mee, het einde niet. Nieuwe boekingen mogen niet ingaan vóór de openingsdatum of binnen afgesloten perioden. [Financiële rapporten](financial-reports.nl.md) en [afstemming](financial-reconciliation.nl.md) lezen alleen afgesloten perioden uit een beheerd journaal. Bestaande externe financiële exports blijven werken.
- `--audit` toont een lijst met gebeurtenissen voor het [auditlogboek](audit-log.nl.md). Een wijziging vereist een reden en legt de gebruiker en het UTC-tijdstip vast. Is het wegschrijven niet bevestigd? Controleer het journaal en probeer het opnieuw met dezelfde argumenten en hetzelfde bronpakket. Een nieuwe poging verdubbelt een vastgelegd besluit niet. Afsluitcode `0` betekent geslaagd, `1` betekent geweigerd, niet beschikbaar of afgewezen en `2` betekent ongeldige opdrachtinstellingen of bevestiging.

Voer de lokale scenario’s uit met `python3 -m unittest discover -s tests -p test_ledger.py -v`.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag financiën, kosten en leveranciers](finance-family.nl.md).
