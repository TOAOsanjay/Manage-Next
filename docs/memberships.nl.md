# Beheer lidmaatschappen en relaties

[English](memberships.md) | Nederlands

Het lokale lidmaatschapsregister legt vast wie lid is van een oplossing, welke rol die persoon heeft en welke relaties leden koppelen aan partnerorganisaties. Een vastgelegd lidmaatschap is **geen** echt account, geeft geen juridische bevoegdheid en verandert geen ander systeem. Verwijdering is omkeerbaar: het ID kan worden hergebruikt en begint een nieuw lidmaatschap; permanente verwijdering is een apart beheerst proces. Gebruik uitsluitend fictieve gegevens. De opdracht neemt geen contact op met leden, organisaties of externe diensten.

## Probeer twee onafhankelijke oplossingen

Voer dit uit vanuit de checkout in een interactieve terminal. Gebruik een nieuwe wegwerp-wachtzin voor de Workshop-beoordelaar; hergebruik geen accountwachtwoord. Het Library-account in dit voorbeeld kan lezen maar geen wijzigingen vastleggen.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "memberships.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    if name == "workshop":
        phrase = getpass.getpass("Nieuwe Workshop-beoordelingswachtzin: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Gebruik een niet-lege wachtzin van maximaal 1024 tekens.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["reviewers"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
python3 memberships.py "$demo/workshop/memberships.json"
MEMBERSHIPS_LANG=nl python3 memberships.py "$demo/library/memberships.json"
python3 memberships.py "$demo/workshop/memberships.json" \
  --set-role ada-w viewer --reason 'Synthetic rotation'
python3 memberships.py "$demo/workshop/memberships.json" \
  --remove-member bob-w --reason 'Synthetic offboarding'
MEMBERSHIPS_LANG=nl python3 memberships.py "$demo/workshop/memberships.json" \
  --add bob-w 'Bob Reused' viewer --reason 'Fictief hergebruik'
```

Workshop en Library houden onafhankelijke leden en relaties; geen van beide oplossingen toont de namen van de ander, en een account dat ontbreekt in `readers` wordt meteen geweigerd. Elke wijziging toont eerst een voorbeeld van het gevolg en vereist daarna het typen van `VASTLEGGEN` (`RECORD` in het Engels) en het opnieuw invoeren van de oplossings-specifieke beoordelingswachtzin. Het verwijderen van een lid beëindigt diens actieve relaties in dezelfde atomische stap. Hergebruik van een verwijderd lid-ID begint een nieuw lidmaatschap met een nieuw aanvangsmoment en de gevraagde rol; de oude rol en de beëindigde relaties keren nooit terug.

## Configureer een oplossing

Gebruik het [toegangscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een aparte afgeschermde map per oplossing en een unieke `scope`-ID per oplossing. Configuratie is vertrouwde invoer voor lokale uitrol, geen manier om jezelf toegang te geven. Beveilig de configuratie, verificatiegegevens en logboekbestanden met bestandsrechten. De opdracht controleert het huidige systeemaccount aan de hand van `readers`. In `reviewers` staan voor een deel van die accounts afzonderlijke, met salt beveiligde verificatiegegevens voor de wachtzin, zoals hierboven gegenereerd. Kopieer geen verificatiegegevens tussen oplossingen. Een leeg `reviewers`-object maakt het register alleen-lezen.

- Zet `mode` op `synthetic-test-only`. `events` is een apart oplossingslokaal relatief pad. Het logboek bewaart ook de toestand: wijzig of verwijder het niet om een lidmaatschap aan te passen. Het is een operationeel controlespoor, geen manipulatiebestendige opslag. Bij de eerste geslaagde wijziging wordt het bestand aangemaakt in een bestaande map.
- IDs van leden en relaties beginnen met een kleine ASCII-letter, gebruiken kleine ASCII-letters, cijfers of koppeltekens en bevatten maximaal 64 tekens. Relatie-IDs worden nooit hergebruikt, ook niet nadat de relatie eindigt. Lid-IDs mogen alleen na verwijdering worden hergebruikt; het hergebruik begint een nieuw lidmaatschap.
- Rollen zijn `administrator`, `editor` en `viewer`; relatiesoorten zijn `partner`, `client` en `community`. Namen van leden en organisaties zijn afdrukbare tekst van 1-200 tekens.
- Elke wijziging draagt een reden van 1-200 afdrukbare tekens en legt de oplossing-scope, UTC-tijd, actor, handeling, uitkomst en de betrokken IDs vast, boven op de [auditlogvelden](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1). Een wijziging wordt geweigerd wanneer het logboek sinds de inzage is gegroeid; bekijk het opnieuw en probeer het nog eens.

Exitcode `0` betekent dat het register is getoond of dat een wijziging is vastgelegd. `1` betekent dat toegang is geweigerd, het logboek niet kon worden gebruikt, de wijziging conflicteerde of niets is vastgelegd. `2` betekent ongeldige argumenten of configuratie. Voer de synthetische CLI- en terminalacceptatietests uit met `python3 -m unittest discover -s tests -p test_memberships.py -v`.
