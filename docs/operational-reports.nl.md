# Operationele rapporten lezen en plannen

[English](operational-reports.md) | Nederlands

Het rapport gebruikt de laatst volledig afgesloten periode in de UTC-kalender van de oplossing. Het toont de periode, de export die voor de berekening is gebruikt en, als de export de hele periode dekt, het totale aantal handelingen en hoeveel daarvan mislukten. Nul is een telling, geen ontbrekende waarde.

## Probeer twee onafhankelijke oplossingen

Kopieer vanuit de projectmap de fictieve voorbeeldgegevens naar een lokale tijdelijke map en geef je eigen account leesrecht voor de kopieën:

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path

for name in ("workshop", "library"):
    path = Path(sys.argv[1]) / name / "report.json"
    solution = json.loads(path.read_text(encoding="utf-8"))
    solution["readers"] = [sys.argv[2]]
    path.write_text(json.dumps(solution), encoding="utf-8")
PY
python3 reports.py "$demo/workshop/report.json" --as-of 2026-07-07
REPORTS_LANG=nl python3 reports.py "$demo/library/report.json" --as-of 2026-07-13
```

Workshop rapporteert twee handelingen, waarvan één mislukt, over één dag. Library rapporteert nul handelingen over één week. Geen van beide verstuurt het rapport. Gebruik `REPORTS_LANG=nl` voor Nederlandstalige hulp en uitvoer; standaard is de taal Engels.

## Configureer een oplossing

Deze versie gebruikt [hetzelfde oplossingscontract](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1) voor `version` (1), `name`, `readers` en een bron binnen de oplossingsmap. Het leesrecht komt overeen met het echte lokale account van het besturingssysteem, niet met een omgevingsvariabele of een opgegeven gebruikersnaam.

| Veld | Waarde |
| --- | --- |
| `operations` | Pad naar een aparte UTF-8-JSON-export binnen de oplossingsmap, relatief aan het manifest. |
| `anchor` | Begindatum van de eerste periode in `JJJJ-MM-DD`. |
| `period_days` | Positief geheel aantal UTC-dagen per periode. |
| `delivery` | `null` om bezorging uit te schakelen, of een Unix-streamsocketpad relatief aan en binnen de oplossingsmap. |

Een export bevat `coverage_start` en `coverage_end` in UTC (`JJJJ-MM-DDTHH:MM:SSZ`) en een array `operations`. Gebruik een volledige export, geen steekproef uit het auditlog. Lever één record per handeling met het UTC-tijdstip `time` en de uitkomst `outcome` (`success` of `failed`). Bij zowel de dekking als de rapportageperiode telt het begin mee en het einde niet. Het totaal telt alle records in de periode; het aantal mislukte handelingen telt alleen records met `outcome: failed`. Bij een ontbrekende export of onvolledige dekking zijn er geen tellingen. Een onleesbare of ongeldige export geeft een bronfout, ook zonder tellingen.

Gebruik voor scheiding per oplossing een eigen map en serviceaccount. Het commando controleert leesrechten, maar kan directe bestandstoegang niet beperken. Stel daarvoor rechten in op het besturingssysteem en laat alleen vertrouwde lokale beheerders het manifest, de exportmap en de socket van de ontvanger beheren. Vervang exportbestanden atomair bij publicatie.

## Verken trends in handelingen

Start `python3 analytics.py examples/workshop/analytics.test.json --user workshop-analyst` en kies een tijdelijk wachtwoord wanneer daarom wordt gevraagd. Open het getoonde lokale adres, meld je aan met die gegevens, klik op **Nederlands** en vul bij **Peildatum (UTC)** `2026-07-08` in. Van de zes handelingen mislukten er drie; open **Toon dagtrend** om te zien op welke dag dat gebeurde. Kies daarna `2026-07-10`: één dag is afgeschermd, de andere heeft een bekende nul en er verschijnen geen periodetotalen. Bij wisselen van taal blijft de peildatum behouden. Met `ANALYTICS_LANG=nl` start je direct in het Nederlands.

Start voor een onafhankelijke weekkalender `python3 analytics.py examples/library/analytics.test.json --user catalog-analyst --port 0` en kies `2026-07-13`. De eigen export dekt zeven dagen zonder handelingen. Een ontbrekende of ongeldige export of onvolledige dekking levert nooit tellingen op. De pagina vermeldt de export en legt uit hoe records worden geteld.

Het analysemanifest gebruikt `operations`, `anchor` en `period_days` zoals hierboven, maar heeft eigen leesrechten (`readers`) en vereist `minimum_group_size` in plaats van `delivery`. De voorbeelddrempels gelden **alleen voor deze fictieve tests**. Er is geen standaardwaarde voor productie. Gebruik een goedgekeurde drempel voor deze oplossing en teleenheid (handelingsrecords, niet unieke personen). Is het aantal geslaagde of mislukte handelingen op een dag groter dan nul maar kleiner dan de drempel, dan blijven beide tellingen en het dagtotaal verborgen. Zodra één dag is afgeschermd, blijven ook de periodetotalen verborgen. Lezers kunnen de drempel niet wijzigen, geen overlappende periodes kiezen en geen individuele records opvragen.

Draai per oplossing één instantie achter een vertrouwde gateway die `REMOTE_USER` invult; vertrouw nooit op identiteitsheaders van clients. Houd exports, configuratie en onafgeschermde rapporten buiten bereik van lezers die alleen analyses mogen inzien. De lokale starter is bedoeld voor vertrouwde operators, niet als identiteitsprovider voor productie.

### Bekijk fictieve doelgroep en bezoeken

Dezelfde gekozen UTC-periode toont ook unieke personen in de doelgroep en externe bezoeken, los van de trends in geregistreerde handelingen. Lokale testexports leveren per telling en periode één volledig totaal. De bezoekexport vermeldt ook het aantal unieke bezoekers, zodat herhaalbezoeken een kleine groep niet over de drempel tillen. Alleen een volledige nul verschijnt als `0`; bij onvolledige, verlopen, ongeldige of afgeschermde resultaten staat er tekst. Een niet-beschikbare telling verbergt geen andere telling.

Schakel dit in met `synthetic_aggregates`: zet `mode` op `synthetic-test-only`, verwijs met `audience` en `visits` naar afzonderlijke lokale bestanden van de oplossing en stel `minimum_group_size` (minimaal 2) en `retention_days` (minimaal 1) expliciet in. Koppel elk bestand via `scope` aan de unieke `name` van de oplossing en geef het zijn eigen `metric` (`audience` of `visits`). In de map `periods` is de UTC-begindatum de sleutel; de waarde bevat de exclusieve einddatum `end`, de niet-negatieve telling `count` en, alleen voor bezoeken, `contributors`. De hele periode moet binnen de bewaartermijn vallen, gemeten vanaf de huidige UTC-datum en niet vanaf de gekozen datum. Dit is een leesgrens, geen bestandsverwijdering; houd testbestanden privé.

Workshop en Library hebben onafhankelijke testbestanden, kalenders en grenzen. De gedateerde testgegevens verlopen uiteindelijk: de lokale analysetests gebruiken een vaste klok om positieve, nul-, afgeschermde en verlopen resultaten te controleren. Er is geen verzameling, live-adapter of privacybeleid voor productie.

## Plan en bezorg rapporten

Voer dagelijks `python3 /pad/naar/reports.py /pad/naar/report.json --scheduled` uit via een bestaande planner op de host, onder een account met leesrecht. Op een host die UTC gebruikt, draait `15 0 * * *` bijvoorbeeld om 00:15 UTC. Plan dit na publicatie van de export. Alleen op de dag waarop een periode sluit wordt een rapport gemaakt; op andere dagen meldt het commando dat er niets gepland staat. Zonder `--scheduled` is de laatst afgesloten periode elke dag op te vragen. Gebruik `--as-of` met een eerdere sluitingsdatum om een gemiste periode alsnog te draaien; het commando haalt deze niet automatisch in.

Bezorging vereist zowel een socketpad in het manifest als `--deliver` bij het aanroepen van het commando, ook bij een geplande uitvoering. Het commando stuurt één UTF-8-JSON-rapport afgesloten met een regeleinde, met `version`, `solution`, `period_start`, `period_end`, `source`, `state`, `total_operations` en `failed_operations`. De statussen zijn `available`, `incomplete`, `missing` en `failed`; de tellingen hebben de waarde `null` tenzij ze beschikbaar zijn. De ontvanger bevestigt de acceptatie met `OK` gevolgd door een regeleinde. Dit commando benadert geen provider. Een ontbrekende bevestiging bewijst niet dat het rapport niet is aangekomen. Het commando probeert niet opnieuw; een ontvanger die dubbele rapporten moet herkennen kan de oplossing (binnen het eigen bereik) en beide periodegrenzen gebruiken.

Afsluitcode `0` betekent dat het rapport beschikbaar is en de eventueel gevraagde bezorging is bevestigd, of dat een geplande uitvoering is overgeslagen. `1` betekent dat toegang is geweigerd, dat er geen tellingen zijn, of dat gevraagde bezorging is uitgeschakeld of niet bevestigd. `2` betekent ongeldige argumenten of configuratie, of geen afgesloten periode bij een expliciete uitvoering.

## Controleer lokaal

```sh
python3 -m unittest discover -s tests -p test_reports.py -v
```

De tests voeren het commando uit in het Engels en Nederlands, controleren twee onafhankelijke planningen en exports, en sturen alleen naar een tijdelijke lokale testontvanger.

Voor het acceptatiepad van de hele groep, de Rust-addons die dit blok en de analysepagina nu ook bedienen, en de bestemming van elke vastgelegde handeling, zie [het groepsverslag rapportage](reporting-family.nl.md).
