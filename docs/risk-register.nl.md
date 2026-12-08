# Een risicoregister bekijken en bijhouden

Nederlands | [English](risk-register.md)

Bekijk de risico's van een oplossing, open een risico en volg de ingestelde bewijskoppelingen. Leg wijzigingen in de details vast of herbeoordeel het risico afzonderlijk. Een risico waarvoor **geen besluit van de risicoverantwoordelijke is vastgelegd** is niet geaccepteerd. Een verlopen of niet meer geldige acceptatie blijft zichtbaar in de details en het logboek; een onbeschikbare bewijsbron staat daar los van.

Dit register is alleen bedoeld voor fictieve oefeningen. Wijs formele risico- en maatregelverantwoordelijken buiten het register aan. Registratie is geen goedkeuring door de maatregelverantwoordelijke. Bij acceptatie legt de medewerker een kenmerk van een fictief besluit van de risicoverantwoordelijke vast; het register verifieert het besluit niet, wijst geen verantwoordelijke aan en certificeert geen maatregel.

## Probeer twee onafhankelijke oplossingen

Werk in een interactieve terminal met een tijdelijke kopie. Kies een tijdelijke wachtzin voor Workshop, geen accountwachtwoord. Library geeft alleen leesrechten.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" <<'PY'
import getpass, hashlib, json, os, pwd, secrets, sys
from pathlib import Path

root = Path(sys.argv[1])
user = pwd.getpwuid(os.getuid()).pw_name
for name in ("workshop", "library"):
    path = root / name / "risks.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    if name == "workshop":
        phrase = getpass.getpass("Nieuwe wachtzin voor de Workshop-oefening: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Gebruik een niet-lege wachtzin van maximaal 1024 tekens.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["editors"] = [user]
        config["acceptors"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
export RISKS_LANG=nl
python3 risks.py "$demo/workshop/risks.json" list
python3 risks.py "$demo/library/risks.json" show delivery

today=$(date -u +%F)
python3 risks.py "$demo/workshop/risks.json" update delivery --link observations:delivery-trial \
  --description 'Een fictieve levering kan de training vertragen.'
python3 risks.py "$demo/workshop/risks.json" reassess delivery --level high \
  --review-on "$today" --reason 'Fictief leveringspatroon beoordeeld'
python3 risks.py "$demo/workshop/risks.json" accept delivery --until "$today" \
  --decision oefenbesluit-1 --reason 'Fictief besluit van de risicoverantwoordelijke voor de oefening'
python3 risks.py "$demo/workshop/risks.json" show delivery
```

Beide oplossingen gebruiken `delivery`, maar tonen verschillende risico's en koppelingen. Controleer het voorstel, typ `ACCEPTEREN` (`ACCEPT` in het Engels) en voer de acceptatiewachtzin van die oplossing opnieuw in. Voor elke acceptatie zijn beide stappen vereist. Als het logboek intussen verandert, open je het risico opnieuw en herhaal je de handeling.

Gebruik `RISKS_LANG=nl python3 risks.py --help` voor alle opdrachten, waaronder `add`. Acceptaties zijn geldig tot en met de einddatum in UTC. De volgende herbeoordelingsdatum staat daar los van: acceptatie verschuift die datum niet. Na een wijziging of herbeoordeling geldt de vorige acceptatie niet meer, maar die blijft wel bewaard. Met `--as-of JJJJ-MM-DD` vóór `list` of `show` toets je de huidige gegevens op een andere datum; de optie reconstrueert geen historische stand en werkt niet bij wijzigingen.

## Configureer een oplossing

- Gebruik het [toegangscontract versie 1](audit-log.nl.md#auditblokcontract-versie-1), een eigen afgeschermde map en een afzonderlijke `scope` per oplossing. Stel `mode` in op `synthetic-test-only`. `readers` bevat exacte accountnamen van het besturingssysteem. `editors` mag registreren, details wijzigen en herbeoordelen; `acceptors` mag acceptatie vastleggen en koppelt accounts aan gezouten verificatiewaarden, zoals hierboven gegenereerd. Voor beide rechten is een vermelding in `readers` nodig. Geen van beide rechten geeft ook het andere. Deel wachtzinnen niet tussen oplossingen. De beheerder beheert configuratie en bestandsrechten; deze controles houden gebruikers die de bestanden zelf kunnen aanpassen niet tegen.
- `max_acceptance_days` is een positief geheel getal, inclusief de dag van vastlegging. `events` is het pad naar een logboek binnen de oplossing. Begin een nieuw logboek met `[]` en gebruik daarna de opdrachten in plaats van het bestand te bewerken. Het logboek bewaart de risicogegevens en geslaagde handelingen samen; elke gebeurtenis bevat de oplossing, het risico, `time`, `actor`, `action` en `outcome`. Bescherm het logboek en maak back-ups; het is niet bestand tegen manipulatie. Een ontbrekend, ongeldig of vreemd logboek is onbeschikbaar, geen leeg register.
- `sources` koppelt bron-ID's aan relatieve JSON-paden binnen de oplossing. Elke bron bevat `mode`, de bijbehorende `scope` en een object `records` met bewijs-ID's. Elk record bevat `label` en een HTTPS-`url` zonder inloggegevens. Risico-, bron- en bewijs-ID's gebruiken kleine ASCII-letters, cijfers en koppeltekens, beginnen met een letter en zijn hoogstens 64 tekens lang. Geef bij het toevoegen of vervangen per koppeling `--link BRON:ID` op of verwijder ze met `--clear-links`. Een ontbrekend bewijskenmerk is iets anders dan een onbeschikbare bron. Het register toont koppelingen, maar opent of verifieert ze niet.

Afsluitcode `0` betekent geslaagd, `1` betekent geweigerd, onbeschikbaar of niet vastgelegd, en `2` betekent ongeldige argumenten of configuratie. Voer de fictieve CLI- en terminalcontroles uit met `python3 -m unittest discover -s tests -p test_risks.py -v`.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag beveiligingsbeleid, risico en audit](security-family.nl.md).
