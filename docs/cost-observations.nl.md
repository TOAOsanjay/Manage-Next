# Bekijk kostenwaarnemingen en beheer budgetten

[English](cost-observations.md) | Nederlands

Vergelijk met dit lokale commando gemeten kosten en een voorspelling voor de hele periode met een budget. Een gemeten nul is een getal; een niet-beschikbaar bedrag is dat niet. Tel de voorspelling niet op bij het gemeten bedrag. Het commando toont waarschuwingen, maar verstuurt geen meldingen, stopt geen uitgaven en maakt geen verbinding met een leverancier.

Alleen fictieve gegevens en fictief beleid worden ondersteund. De export vermeldt dezelfde oplossing, hetzelfde boekhoudbeleid en rechtsgebied en dezelfde valuta als het [financiële rapport](financial-reports.nl.md), maar wijzigt dit niet en maakt geen boekingen aan. Voor operationeel gebruik moet de diensteigenaar het kostenbeleid goedkeuren en moet voor de bestemming goedgekeurd boekhoudbeleid gelden. Dit commando legt die goedkeuringen niet vast en vervangt ze niet.

## Probeer twee onafhankelijke oplossingen

Gebruik privékopieën en geef je lokale account toegang:

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path

for name in ("workshop", "library"):
    path = Path(sys.argv[1]) / name / "finance.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config.update(readers=[sys.argv[2]], exporters=[sys.argv[2]], reviewers=[])
    config["costs"]["budget_editors"] = [sys.argv[2]]
    path.write_text(json.dumps(config), encoding="utf-8")
PY
python3 costs.py "$demo/workshop/finance.json" --period-start 2026-07-06 --set-budget 4000 80
python3 costs.py "$demo/workshop/finance.json" --period-start 2026-07-06 --as-of 2026-07-07
python3 costs.py "$demo/workshop/finance.json" --period-start 2026-07-06 --as-of 2026-07-07 --export
COSTS_LANG=nl python3 costs.py "$demo/library/finance.json" --period-start 2026-07-06 --as-of 2026-07-13
```

Workshop meldt 3.500 kleine valuta-eenheden in EUR bij een drempel van 3.200; de voorspelling bereikt de grens van 4.000. Library meldt voor de eigen week een gemeten nul in USD en een verouderde voorspelling. Stel `COSTS_LANG=nl` in voor Nederlandse hulp en berichten. De JSON is taalonafhankelijk.

## Stel een oplossing in

Voeg `costs` toe aan de [financiële configuratie](financial-reports.nl.md). Gebruik dezelfde `readers`, `exporters`, `anchor`, `period_days` en fictieve `policy`. `--period-start` moet op of na de eerste periode vallen en samenvallen met het begin van een ingestelde periode. De start telt mee en het einde niet, beide om middernacht UTC. De gekozen periode kan open zijn of nog moeten beginnen. De peildatum dient om de actualiteit te bepalen, niet om historische budgetversies op te vragen.

| Veld in `costs` | Waarde |
| --- | --- |
| `source` | Pad naar een afzonderlijke JSON-momentopname binnen de oplossing. |
| `budget_events` | Pad naar een afzonderlijk JSON-auditlog in een bestaande map binnen de oplossing. De eerste budgetwijziging maakt het aan. |
| `budget_editors` | Deelverzameling van `readers` die budgetten mogen instellen. Een lege lijst schakelt wijzigingen uit. |
| `max_age_days` | Niet-negatief geheel aantal UTC-kalenderdagen. Een waarneming van precies deze leeftijd is nog bruikbaar. |

Een momentopname vermeldt `mode: synthetic-test-only` en de overeenkomende `solution`, `policy_id`, `jurisdiction` en `currency`. Gebruik `periods` met maximaal één rij per periode. Elke rij bevat `period_start` en `period_end` als UTC-tijdstempels (`YYYY-MM-DDTHH:MM:SSZ`) en aparte velden `measured` en `forecast`. Elk veld is `null` of een object met `observed_at` en een niet-negatief geheel `amount_minor`. De meting geeft de kosten voor die periode weer op het brontijdstip; dat tijdstip kan niet vóór de periode vallen. De voorspelling schat de hele periode en mag vóór de start zijn gepubliceerd. Publiceer momentopnamen door bestanden atomair te vervangen. Het commando rekent geen valuta om.

Een ontbrekende momentopname, periode of waarneming geldt als ontbrekend. Een bron met een latere UTC-datum dan `--as-of` is niet beschikbaar; een oudere bron is verouderd zodra de leeftijd hoger is dan `max_age_days`. Een ongeldige of niet-overeenkomende momentopname levert geen van beide bedragen op. De export bewaart de status en gebruikt `null` voor niet-beschikbare bedragen; bij een geldige momentopname kan de andere waarneming wel bruikbaar zijn. `--as-of` gebruikt standaard de UTC-datum van vandaag.

## Wijzig of exporteer een budget

`--set-budget LIMIT_MINOR WARNING_PERCENT` stelt een positieve gehele grens in kleine valuta-eenheden en een geheel percentage van 1 tot 100 in. Het commando vergelijkt iedere beschikbare waarneming apart: het bereiken van de budgetgrens gaat voor het bereiken van de waarschuwingsdrempel. Bij een niet-beschikbaar bedrag of niet-ingesteld budget volgt geen beoordeling. Dezelfde grens en drempel opnieuw instellen levert geen wijziging op. Het auditlog bevat per wijziging het lokale account, de UTC-tijd, handeling, uitkomst, afbakening en beide nieuwe waarden; de laatste gebeurtenis voor de periode bepaalt het huidige budget. Het log is compatibel met het [auditlog](audit-log.nl.md), maar niet bestand tegen manipulatie. Gebruik vertrouwde configuratie en beperk rechtstreekse bestandstoegang met rechten van het besturingssysteem.

`--export` vereist het exportrecht van de oplossing. Het commando schrijft alleen de afbakening, periode, peildatum, gebruiksbeperkingen, het huidige budget en de twee waarnemingen met hun waarschuwingsstatus. Het geeft geen paden, accountnamen, bronmomentopname of budgetgeschiedenis prijs en verstuurt niets extern. Gebruik alleen een toegestane fictieve bestemming.

Afsluitcode `0` betekent dat de gevraagde handeling gelukt is, ook als het rapport expliciet niet-beschikbare gegevens toont. `1` betekent dat toegang is geweigerd of dat het budgetauditlog niet kon worden gelezen of geschreven. `2` betekent ongeldige argumenten, configuratie of periode.

```sh
python3 -m unittest discover -s tests -p test_costs.py -v
```

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag financiën, kosten en leveranciers](finance-family.nl.md).
