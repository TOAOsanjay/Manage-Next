# Stem financiële gegevens en bewijsstukken af

[English](financial-reconciliation.md) | Nederlands

Vergelijk een lokaal pakket met **fictieve testgegevens** met het [grootboek](financial-reports.nl.md) van een oplossing. Bekijk overeenkomsten, leg een import met bewijsstukken vast of verklaar een import ongeldig zonder het oorspronkelijke besluit te wissen. Een overeenkomst betekent dat boekings-ID, UTC-tijdstip, categorie en bedrag in kleinste eenheden gelijk zijn. Dit bevestigt geen betaling, wijzigt het grootboek niet en verstuurt geen gegevens. Gebruik geen echte facturen, productiegegevens of actieve externe diensten.

## Probeer twee onafhankelijke oplossingen

Werk met privékopieën en vervang het voorbeeldaccount door je eigen lokale OS-account:

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path

for name in ("workshop", "library"):
    root = Path(sys.argv[1]) / name
    for file in ("finance.json", "reconciliation.json"):
        path = root / file
        config = json.loads(path.read_text(encoding="utf-8"))
        for grant in ("readers", "exporters", "reviewers", "importers", "correctors", "document_readers"):
            if grant in config:
                config[grant] = [sys.argv[2]]
        for supplier in config.get("suppliers", {}):
            config["suppliers"][supplier] = [sys.argv[2]]
        path.write_text(json.dumps(config), encoding="utf-8")
PY
workshop="$demo/workshop/reconciliation.json"
library="$demo/library/reconciliation.json"
FINANCE_LANG=nl python3 reconciliation.py "$library" --preview local-export
FINANCE_LANG=nl python3 reconciliation.py "$library" --import local-export --reason 'Komt overeen met het voorbeeldgrootboek'
FINANCE_LANG=nl python3 reconciliation.py "$library" --inspect local-export example-parts
FINANCE_LANG=nl python3 reconciliation.py "$library" --document local-export example-parts
FINANCE_LANG=nl python3 reconciliation.py "$library" --void local-export example-parts --reason 'Onjuist voorbeeldbewijsstuk'
python3 reconciliation.py "$workshop" --preview local-export
```

Zonder actie toont de opdracht zichtbare importen met hun actuele status. `--inspect` toont vastgelegde besluiten en redenen, zonder de inhoud van bewijsstukken. `--document` schrijft alleen het geselecteerde bewijsstuk naar standaarduitvoer, ook na ongeldigverklaring. Leid deze uitvoer alleen naar een toegestane bestemming om. Engels is de standaard; `FINANCE_LANG=nl` kiest Nederlandse hulp en meldingen. Neem de inhoud van bewijsstukken niet op in redenen.

## Configureer een oplossing

| Veld | Contract |
| --- | --- |
| `version`, `name`, `readers` | Contractversie `1`, de naam van de financiële oplossing en de lokale OS-accounts die mogen afstemmen. De gebruiker moet ook lezer zijn in de financiële configuratie. |
| `finance` | Relatief pad naar de financiële configuratie van de oplossing (versie 1). Het grootboek, het fictieve beleid, rechtsgebied, valuta en de categorieën uit die configuratie gelden. |
| `sources` | Koppeling van bronsleutels aan afzonderlijke pakketbestanden binnen de oplossing. Sleutels beginnen met een letter en bevatten alleen kleine ASCII-letters, cijfers of koppeltekens. Opdrachten nemen bronsleutels aan, geen bestandsnamen. |
| `suppliers` | Koppeling van leverancierssleutels aan deelverzamelingen van `readers`. Factuurkenmerken, besluiten en bewijsstukken zijn alleen zichtbaar voor toegestane leveranciers. Een algemeen financieel gegeven heeft geen leveranciersbeperking. |
| `importers`, `correctors`, `document_readers` | Afzonderlijke deelverzamelingen van `readers`. Elk recht geldt alleen voor de genoemde actie en verruimt het leveranciersbereik niet. Voor import moet elk gegeven in het bestand zichtbaar zijn. |
| `journal` | Apart bestand binnen de oplossing, in een bestaande privémap. Het eerste geslaagde besluit maakt het bestand aan. |

Een pakket bestaat uit UTF-8 JSON (maximaal 2 MiB) met `mode: synthetic-test-only`, `source`, `solution`, `jurisdiction`, `currency` en een niet-lege array `records`. Bron en bereik moeten overeenkomen met de configuratie. Elk gegeven bevat een `id` en `entry` (letters, cijfers, koppeltekens of underscores), een canoniek UTC-tijdstip `time` (`YYYY-MM-DDTHH:MM:SSZ`), een geconfigureerde `category`, een niet-negatief geheel bedrag `amount_minor` en een niet-leeg bewijsstuk `document` als platte tekst (maximaal 16.384 tekens). Gebruik `supplier: null` voor een algemeen gegeven of een geconfigureerde leverancierssleutel voor een kostenfactuur. Het factuur-ID is het factuurnummer van de leverancier; gebruik hetzelfde ID in alle bronnen. Publiceer complete bestanden door ze in één stap te vervangen. Een pakket kan geen pad, externe URL of dienst kiezen.

## Herstel na conflicten en onderbrekingen

- Bevat een pakket ongeldige, niet-toegestane, conflicterende of niet-overeenkomende nieuwe gegevens, dan wordt niets nieuws uit dat pakket geïmporteerd. Dezelfde import opnieuw uitvoeren levert geen tweede besluit op. Bevat een geldig pakket zowel identieke bestaande als nieuwe overeenkomende gegevens, dan worden alleen de nieuwe overeenkomsten vastgelegd.
- Een boeking kan één actieve import hebben. Een bron en ID die al voorkomen kun je niet opnieuw gebruiken met gewijzigde waarden of bewijsstukken. Hetzelfde factuur-ID van een leverancier kan ook niet via een tweede bron worden geïmporteerd, ook niet na ongeldigverklaring. Verklaar het origineel expliciet ongeldig en importeer zo nodig een vervanging met een eigen ID.
- Meldt de opdracht een schrijffout, controleer het resultaat of herhaal hetzelfde besluit. Herhaalde ongeldigverklaring met dezelfde reden voegt geen besluit toe. Bij een andere reden volgt een conflictmelding. Bewaar het logboek: verwijdering wist eerdere besluiten en maakt controle op dubbele imports onmogelijk.
- Bewaar configuratie, bronbestanden en logboek in vertrouwde privémappen waarvan de OS-rechten directe bestandstoegang afschermen. Het logboek bevat de privé-inhoud van bewijsstukken. Gebruik het alleen binnen dezelfde privéoplossing als [bron voor de auditweergave](audit-log.nl.md). Die toont tijdstip, gebruiker, actie en resultaat, maar geen bewijsstukken. Het logboek beschermt niet tegen manipulatie.

Afsluitcode `0` betekent geslaagd, inclusief een gelijkluidende herhaling of lege lijst met zichtbare gegevens. `1` betekent niet beschikbaar, geweigerd, niet gevonden, geen overeenkomst of een conflict. `2` betekent ongeldige argumenten of configuratie.

## Controleer lokaal

```sh
python3 -m unittest discover -s tests -p test_reconciliation.py -v
```

De tests gebruiken alleen fictieve bestanden, onafhankelijke oplossingen en lokale processen. Ze controleren beide talen, afgebakende besluiten, ongeldige gegevens, dubbele imports, gelijktijdige herhalingen en fouten vóór en na vervanging van het logboek.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag financiën, kosten en leveranciers](finance-family.nl.md).
