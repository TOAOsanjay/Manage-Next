# Beheer verificatiebesluiten en uitzonderingen

[English](verification-decisions.md) | Nederlands

Het lokale verificatieregister legt vast welke fictieve objecten op een besluit wachten, welk menselijk besluit is vastgelegd (goedgekeurd of geweigerd) en welke tijdelijke uitzonderingen een object in behandeling voorlopig toestaan. Een vastgelegde status is **geen** wettelijke certificering, geeft geen juridische bevoegdheid en verandert geen ander systeem. Wettelijke toepasselijkheid en maatregelverantwoordelijkheid moeten vóór activering worden bevestigd; tot die tijd blijft het blok een fictieve oefening. Gebruik uitsluitend fictieve gegevens. De opdracht neemt geen contact op met objecten, verifieerders of externe diensten.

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
    path = root / name / "verification.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    if name == "workshop":
        phrase = getpass.getpass("Nieuwe Workshop-beoordelingswachtzin: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Gebruik een niet-lege wachtzin van hoogstens 1024 tekens.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["reviewers"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
python3 verification.py "$demo/workshop/verification.json"
VERIFICATION_LANG=nl python3 verification.py "$demo/library/verification.json"
python3 verification.py "$demo/workshop/verification.json" \
  --approve ada-v --reason 'Fictieve bewijsbeoordeling'
python3 verification.py "$demo/workshop/verification.json" \
  --grant-exception carol-v --expires 2027-06-01T00:00:00Z --reason 'Fictieve interimtoestemming'
python3 verification.py "$demo/workshop/verification.json" \
  --revoke-exception carol-v --reason 'Fictieve toestemming ingetrokken'
```

Workshop en Library houden onafhankelijke objecten, besluiten en uitzonderingen; geen van beide oplossingen toont de namen van de andere, en een account dat niet in `readers` staat wordt meteen geweigerd. Elke wijziging toont eerst het effect en vereist dan het typen van `VASTLEGGEN` (`RECORD` in het Engels) en het opnieuw invoeren van de oplossings-specifieke beoordelingswachtzin. Een wijziging wordt geweigerd wanneer het logboek groeide sinds het werd bekeken; bekijk het register opnieuw en probeer het nog eens.

## Beslis en begrensd uitzonderingen

- `--register OBJECT NAAM` start een verificatieaanvraag in behandeling. Een geweigerd object kan opnieuw worden geregistreerd; de nieuwe aanvraag begint schoon en de oude uitzondering keert nooit terug. Een geverifieerd object is definitief in dit register.
- `--approve OBJECT` en `--deny OBJECT` leggen het bevoegde menselijke besluit voor een object in behandeling vast, met de beslissende actor, UTC-tijd en reden in het logboek. Alleen objecten in behandeling kunnen worden besloten.
- `--grant-exception OBJECT --expires TIJDSTIP` geeft een object in behandeling een tijdelijke toestemming. Het verlooptijdstip is een canoniek UTC-tijdstip (`YYYY-MM-DDTHH:MM:SSZ`) strikt in de toekomst. Eén actieve uitzondering per object: een nieuwe verlening wordt geweigerd zolang een niet-verlopen, niet-ingetrokken uitzondering loopt.
- `--revoke-exception OBJECT` beëindigt de actieve uitzondering vroegtijdig. Een verlopen uitzondering kan niet worden ingetrokken; die staat al niets toe.
- Het verlopen wordt afgedwongen bij het lezen van het register en bij het vastleggen van een wijziging: een verlopen uitzondering wordt als verlopen getoond en is nooit een actieve toestemming. Er is geen achtergrondopschoon; het logboek bewaart de geschiedenis.

## Configureer een oplossing

Gebruik het [toegangscontract versie 1 voor oplossingen](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een aparte privémap per oplossing en een eigen `scope`-ID per oplossing. Configuratie is vertrouwde lokale invoer, geen manier om jezelf toegang te geven. Bescherm configuratie-, verifier- en logboekbestanden met bestandssysteemrechten. De opdracht controleert het huidige OS-account tegen `readers`; `reviewers` koppelt een deelverzameling van die accounts aan aparte verzoutte beoordelingswachtzin-verifiers, zoals hierboven gegenereerd. Kopieer geen wachtwoorden tussen oplossingen. Een leeg `reviewers`-object maakt het register alleen-lezen.

- Zet `mode` op `synthetic-test-only`. `events` is een apart oplossingslokaal relatief pad. Het logboek is ook de toestandsopslag: bewerk of verwijder het niet om een besluit of uitzondering te wijzigen. Het is een operationele audittrail, geen tamper-proof opslag. De eerste geslaagde wijziging maakt het bestand aan in een bestaande map.
- Object-IDs beginnen met een kleine ASCII-letter, gebruiken kleine ASCII-letters, cijfers of koppeltekens en bevatten hoogstens 64 tekens. Objectnamen, redenen en verlooptijdstippen worden letterlijk in het logboek vastgelegd.
- Elke wijziging draagt een reden van 1-200 afdrukbare tekens en legt het oplossingsbereik, de UTC-tijd, actor, handeling, uitkomst en objectvelden vast. Gebeurtenissen uit het bereik van een andere oplossing maken het logboek onleesbaar: het register faalt veilig in plaats van bereiken te mengen.

Exitcode `0` betekent dat het register werd getoond of een wijziging werd vastgelegd. `1` betekent dat toegang werd geweigerd, het logboek niet kon worden gebruikt, de wijziging conflicteerde, een verlooptijdstip in het verleden lag of niets werd vastgelegd. `2` betekent ongeldige argumenten of configuratie.

## Rust-addon

Hetzelfde contract wordt geleverd door de geïsoleerde Rust-addon `rust/crates/addon-verification` (binary `mn-verification`, addon-ID `verification`): het eerste schrijfblok op de Rust-kern, met zijn logboekprimitieven (flock/atomische hernoeming/fsync), scrypt-bevestiging en terminalceremonie in de crate zelf. De gehoste modus (`mn-verification serve`) ontsluit de alleen-lezen registerweergave achter het identiteitscontract van de gateway; besluiten blijven op de terminal-CLI waar de bevestigingsceremonie leeft. De acceptatietests beoordelen beide implementaties ongewijzigd:

```sh
python3 -m unittest discover -s tests -p test_verification.py                          # Python-blok
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_verification.py     # Rust-addon
```
