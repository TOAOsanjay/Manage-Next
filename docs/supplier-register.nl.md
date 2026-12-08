# Leveranciers bekijken en beoordelingsbesluiten vastleggen

[English](supplier-register.md) | Nederlands

Het lokale leveranciersregister toont de einddatum van het contract, aparte beoordelingsstatussen voor het contract en de verwerkersovereenkomst, en gekoppelde risico- en kostengegevens. Een beoordeling verlengt het contract **niet**, geeft geen toestemming voor verwerking en is geen juridische goedkeuring. Gebruik alleen fictieve gegevens. De opdracht neemt geen contact op met leveranciers of externe diensten.

## Probeer twee onafhankelijke oplossingen

Voer dit uit vanuit de checkout in een interactieve terminal. Kies een nieuwe tijdelijke wachtzin voor de Workshop-beoordelaar; hergebruik geen accountwachtwoord. Het Library-account in dit voorbeeld mag lezen, maar geen beoordelingen vastleggen.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "suppliers.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    if name == "workshop":
        phrase = getpass.getpass("Nieuwe Workshop-beoordelingswachtzin: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Geef een niet-lege wachtzin van maximaal 1024 tekens op.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["reviewers"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
SUPPLIERS_LANG=nl python3 suppliers.py "$demo/workshop/suppliers.json" --as-of 2026-07-07
python3 suppliers.py "$demo/library/suppliers.json" --as-of 2026-07-07
SUPPLIERS_LANG=nl python3 suppliers.py "$demo/workshop/suppliers.json" \
  --review practice-supplier contract reviewed --reason 'Fictief contract gecontroleerd'
python3 suppliers.py "$demo/workshop/suppliers.json" \
  --review practice-supplier processing follow-up --reason 'Synthetic follow-up needed'
```

Workshop toont een verlopen contract, een gemeten nulbedrag in EUR en andere kosten waarvoor geen meting bestaat. Library heeft eigen gegevens en een gemeten bedrag in USD, ook bij identieke opzoeksleutels. Controleer bij het vastleggen eerst de voorgestelde status en reden, typ `VASTLEGGEN` (`RECORD` in het Engels) en voer de beoordelingswachtzin van deze oplossing opnieuw in. Elke wijziging vereist beide stappen. Voer de leesopdracht opnieuw uit om het besluit te zien. `--as-of` bepaalt alleen de peildatum voor de einddatumcontrole, niet de beoordelingsgeschiedenis. Bij die controle loopt een contract tot en met de ingestelde einddatum; de standaardpeildatum is vandaag in UTC.

## Configureer een oplossing

Gebruik het [toegangscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een aparte afgeschermde map per oplossing en een unieke `scope`-ID per oplossing. Configuratie is vertrouwde invoer voor lokale uitrol, geen manier om jezelf toegang te geven. Beveilig de configuratie, verificatiegegevens, bronnen en het logboek met bestandsrechten. De opdracht controleert het huidige systeemaccount aan de hand van `readers`. In `reviewers` staan voor een deel van die accounts afzonderlijke, met salt beveiligde verificatiegegevens voor de wachtzin, zoals hierboven gegenereerd. Kopieer geen verificatiegegevens tussen oplossingen. Een leeg `reviewers`-object maakt het register alleen-lezen.

- Stel `mode` in op `synthetic-test-only`. `suppliers`, `risks`, `costs` en `review_events` zijn afzonderlijke relatieve paden binnen de oplossing. Elk bronbestand bevat `mode`, de overeenkomende `scope` en een `records`-object met ID's als sleutels. ID's beginnen met een kleine ASCII-letter, bestaan uit kleine ASCII-letters, cijfers of koppeltekens en tellen maximaal 64 tekens.
- Elke leverancier heeft `name`, documentreferenties `contract` en `processing`, een einddatum `expires` (`JJJJ-MM-DD`) en de bewijs-ID's `risk` en `cost`. Geef een gewijzigd document een nieuwe referentie-ID. Ook bij wijziging van de einddatum staat de contractbeoordeling weer open. Eerdere besluiten blijven in het logboek. Vervang bijgewerkte bronbestanden in één atomaire stap.
- Elk risico heeft een `title` en `owner`. Elke kostenmeting heeft `amount_minor` (een niet-negatief geheel getal), een `currency` van drie hoofdletters en de UTC-datums `period_start` (inbegrepen) en `period_end` (niet inbegrepen). Zet geen schattingen of voorspellingen in het meetbestand. Ontbreekt een kosten-ID in een geldige bron, dan zijn de kosten **niet gemeten**. Een ontbrekende, ongeldige of vreemde bron is **niet beschikbaar**. Geen van beide betekent nul.
- Bij de eerste geslaagde beoordeling wordt `review_events` aangemaakt in een bestaande map. De statussen zijn `pending`, `reviewed` en `follow-up`; geef een reden van 1–200 afdrukbare tekens op. Elk vastgelegd besluit bevat de oplossing, leverancier, documentversie, status, reden en de [auditlogvelden](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1). Het logboek bewaart ook de status: wijzig of verwijder het niet om een status aan te passen. Het is een operationeel controlespoor, geen manipulatiebestendige opslag. Ontbrekende of ongeldige risico- en kostengegevens worden onafhankelijk van de beoordelingsstatus gemeld.

Afsluitcode `0` betekent dat het register is getoond of een besluit is vastgelegd. `1` betekent dat toegang is geweigerd, het register of logboek niet bruikbaar was of geen besluit is vastgelegd. `2` betekent ongeldige argumenten of configuratie. Voer de fictieve acceptatietests voor de opdracht en terminal uit met `python3 -m unittest discover -s tests -p test_suppliers.py -v`.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag financiën, kosten en leveranciers](finance-family.nl.md).
