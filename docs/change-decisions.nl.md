# Beoordeel en registreer fictieve wijzigingen

[English](change-decisions.md) | Nederlands

Beoordeel een voorstel en keur het goed of wijs het af. Reserveer na goedkeuring een tijdvak in UTC en leg vast of de oefening is geslaagd of mislukt. Beslis daarna apart of terugdraaien wordt goedgekeurd of afgewezen. Het register voert niets uit, start niets en draait niets terug. Een mislukte uitkomst blijft ook na een terugdraaibesluit zichtbaar.

## Probeer Workshop en Library lokaal

Kopieer beide voorbeelden naar een afgeschermde tijdelijke map. Geef je lokale account toegang in die kopie en maak **voor elke oplossing een andere wegwerpwachtzin** aan, niet je inlogwachtwoord. De voorbeelden in de repository bevatten geen aanmeldgegevens voor operators.

```sh
umask 077
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" <<'PY'
import getpass, hashlib, json, os, pwd, secrets, sys
from pathlib import Path

user = pwd.getpwuid(os.getuid()).pw_name
for site in ('workshop', 'library'):
    path = Path(sys.argv[1]) / site / 'changes.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    phrase = getpass.getpass(f'Nieuwe oefenwachtzin voor {site}: ')
    if not phrase or len(phrase) > 1024:
        raise SystemExit('Gebruik een niet-lege wachtzin van maximaal 1024 tekens.')
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
    data['readers'] = [user]
    data['operators'] = {user: {'grants': ['review', 'schedule', 'outcome', 'rollback'],
                               'credential': {'salt': salt.hex(), 'verifier': digest.hex()}}}
    path.chmod(0o600)
    path.write_text(json.dumps(data), encoding='utf-8')
PY
export CHANGES_LANG=nl
library="$demo/library/changes.json"
python3 changes.py "$library" list
CHANGES_LANG=en python3 changes.py "$demo/workshop/changes.json" show maintenance
python3 changes.py "$library" show maintenance
python3 changes.py "$library" approve maintenance --reason ready
python3 changes.py "$library" schedule maintenance --reason maintenance-window \
  --start 2099-01-01T10:00:00Z --end 2099-01-01T11:00:00Z
python3 changes.py "$library" fail maintenance --reason checks-failed
python3 changes.py "$library" approve-rollback maintenance --reason restore-baseline
python3 changes.py "$library" show maintenance
```

Beide oplossingen gebruiken `maintenance`, maar verwijzen daarmee naar verschillende voorstellen. Controleer bij elke schrijfactie het voorgenomen besluit, typ `BEVESTIG` (`CONFIRM` in het Engels) en voer de wachtzin voor die oplossing opnieuw in. Gebruik `--help` voor besluiten en redencodes. Vrije tekst wordt niet geaccepteerd als reden: notities, aanmeldgegevens en interne verwijzingen horen niet in het logboek.

Tijdvakken moeten in de toekomst beginnen, tellen hun begintijd mee en sluiten de eindtijd uit. Binnen een oplossing zijn overlappende tijdvakken voor hetzelfde doel niet toegestaan, ook als al een uitkomst is vastgelegd. Aangrenzende tijdvakken en overlap tussen verschillende doelen zijn toegestaan. Leg voor de oefening direct na het plannen een fictieve uitkomst vast; het register wacht niet op het tijdvak en controleert niet of iets is uitgevoerd. Elke stap kan hooguit één keer worden vastgelegd. Afwijzing sluit het voorstel af zonder het in te plannen. Goedkeuring voor terugdraaien verandert de uitvoeringsuitkomst niet en trekt de reservering niet in.

## Configureer een oplossing

- Gebruik het [toegangscontract versie 1](audit-log.nl.md), een afgeschermde map en een eigen `scope` per oplossing. Stel `mode` in op `synthetic-test-only`. In `readers` staan de exacte lokale accountnamen. In `operators` krijgen lezers een `credential` met een gezouten wachtzinverificatie en `grants`. `review` geeft recht op goedkeuring of afwijzing, `schedule` reserveert een tijdvak, `outcome` legt slagen of mislukken vast, en `rollback` legt de apart bevestigde keuze vast. Met alleen leesrechten zijn uitsluitend `list` en `show` mogelijk.
- `proposals` en `events` zijn afzonderlijke JSON-bestanden in de oplossingsmap. Het voorstelbestand bevat de overeenkomende `mode` en `scope` en een `proposals`-object. Elke sleutel en `target` is een ASCII-ID in kleine letters (eerst een letter, daarna letters, cijfers of koppeltekens; maximaal 64 tekens). Gebruik veilige tekst in `label.en` en `label.nl`. Andere voorstelvelden worden genegeerd. Laat voorstellen waarover is besloten en hun labels en doel ongewijzigd; gebruik bij herziening een nieuw voorstel-ID en behoud het origineel.
- Begin `events` met `[]`. Het register bewaart besluiten op volgorde met account, UTC-tijd, actie, uitkomst en de toegestane redencode. Alleen vastgelegde besluiten worden opgeslagen, inclusief mislukte oefenuitkomsten; afgewezen toegang of afgebroken pogingen zijn geen besluiten. Een ontbrekend, ongeldig of vreemd logboek is niet beschikbaar. Gebruik `show` voor redenen en tijdvakken. Een afzonderlijke [configuratie voor het auditlog](audit-log.nl.md) kan `events` naar `change-events.json` laten verwijzen voor de vier standaard auditvelden zonder redenen of voorsteltekst.
- Bescherm de configuratie, voorstellen en het logboek met bestandsrechten en back-ups. Wie de bestanden rechtstreeks kan wijzigen, kan de toepassingsrechten omzeilen; het logboek is niet bestand tegen manipulatie.

Afsluitcode `0` betekent geslaagd, `1` betekent niet beschikbaar, geweigerd of niet vastgelegd, en `2` betekent ongeldige argumenten of configuratie. Voer de fictieve CLI- en terminalcontroles uit met `python3 -m unittest discover -s tests -p test_changes.py -v`.
