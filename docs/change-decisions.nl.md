# Beheer fictieve wijzigingsdossiers

[English](change-decisions.md) | Nederlands

Open een dossier, voeg notities en koppelingen toe en keur de voorgestelde wijziging goed of wijs die af. Reserveer na goedkeuring een tijdvak in UTC en leg de fictieve uitkomst van de oefening vast. Leg een evaluatie na uitvoering vast voordat je het dossier afsluit. Het register voert niets uit, start niets en draait niets terug. Een ingepland tijdvak geeft geen toestemming voor uitvoering.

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
    data['operators'] = {user: {'grants': ['dossier', 'review', 'schedule', 'outcome', 'rollback', 'post-review', 'close'],
                               'credential': {'salt': salt.hex(), 'verifier': digest.hex()}}}
    path.chmod(0o600)
    path.write_text(json.dumps(data), encoding='utf-8')
PY
export CHANGES_LANG=nl
library="$demo/library/changes.json"
python3 changes.py "$library" list
CHANGES_LANG=en python3 changes.py "$demo/workshop/changes.json" show maintenance
python3 changes.py "$library" create index-refresh --target catalog-index \
  --label-en 'Refresh the catalog index' --label-nl 'Ververs de catalogusindex'
python3 changes.py "$library" note index-refresh --text 'Oefening: vergelijk de testrecords vóór en na'
python3 changes.py "$library" link index-refresh --url https://example.invalid/library/exercise-plan
python3 changes.py "$library" check-window index-refresh \
  --start 2099-01-01T10:00:00Z --end 2099-01-01T11:00:00Z
python3 changes.py "$library" approve index-refresh --reason ready
python3 changes.py "$library" schedule index-refresh --reason maintenance-window \
  --start 2099-01-01T10:00:00Z --end 2099-01-01T11:00:00Z
python3 changes.py "$library" fail index-refresh --reason checks-failed
python3 changes.py "$library" approve-rollback index-refresh --reason restore-baseline
python3 changes.py "$library" post-review index-refresh --summary 'Een catalogusrecord ontbrak in de oefening; vul de testset aan'
python3 changes.py "$library" close index-refresh
python3 changes.py "$library" show index-refresh
```

Beide oplossingen gebruiken `maintenance`, maar verwijzen daarmee naar verschillende meegeleverde voorstellen. Een ID is uniek binnen een oplossing, ook voor meegeleverde en afgesloten dossiers. Controleer bij elke schrijfactie het voorbeeld, typ `BEVESTIG` (`CONFIRM` in het Engels) en voer de wachtzin voor die oplossing opnieuw in. Gebruik `--help` voor opdrachten en redencodes. Labels, notities en evaluatiesamenvattingen bestaan uit één regel van maximaal 240 afdrukbare tekens. Koppelingen moeten absolute HTTPS-URL’s zonder aanmeldgegevens zijn, van maximaal 240 tekens. Het register slaat koppelingen op als tekst en opent of controleert ze niet. Gebruik alleen fictieve inhoud; voer geen aanmeldgegevens, privéverwijzingen of gevoelige tekst in velden of opdrachtargumenten in.

Tijdvakken moeten in de toekomst beginnen, tellen hun begintijd mee en sluiten de eindtijd uit. `check-window` meldt overlap voor dat doel binnen dezelfde oplossing zonder een tijdvak te reserveren. `schedule` controleert opnieuw bij het opslaan. Aangrenzende tijdvakken en overlap tussen verschillende doelen zijn toegestaan. Een vastgelegde reservering blijft staan na evaluatie of afsluiting.

Voor de oefening kun je direct na het plannen vastleggen of de uitkomst geslaagd of mislukt is. Het register wacht niet op het tijdvak en controleert niet of iets is uitgevoerd. Als een mens over terugdraaien moet beslissen, leg dat besluit dan vast na de uitkomst en vóór de evaluatie na uitvoering. Het besluit draait niets terug en verandert de vastgelegde uitkomst niet. Leg je bevindingen vast met `post-review`; het register bewaart het account, tijdstip en de samenvatting, maar kan niet onafhankelijk verifiëren dat de evaluatie heeft plaatsgevonden. Voor `close` is die evaluatie verplicht. Afwijzing beëindigt een voorstel zonder tijdvak of evaluatie; afgewezen en afgesloten dossiers zijn alleen-lezen.

## Configureer een oplossing

- Gebruik het [toegangscontract versie 1](audit-log.nl.md), een afgeschermde map en een eigen `scope` per oplossing. Stel `mode` in op `synthetic-test-only`. In `readers` staan de exacte lokale accountnamen. In `operators` krijgen lezers een `credential` met een gezouten wachtzinverificatie en `grants`. Met `dossier` maak je dossiers aan en voeg je notities en koppelingen toe; `review` staat goedkeuren of afwijzen toe; `schedule` reserveert een tijdvak; `outcome` legt slagen of mislukken vast; `rollback` legt de apart bevestigde keuze vast; `post-review` legt evaluatiebevindingen vast; `close` sluit een geëvalueerd dossier af. Een lezer zonder verdere rechten kan `list`, `show` en `check-window` gebruiken.
- `proposals` en `events` zijn afzonderlijke JSON-bestanden in de oplossingsmap. Het bestand met meegeleverde voorstellen bevat de overeenkomende `mode` en `scope` en een `proposals`-object. ID’s en doelen beginnen met een kleine ASCII-letter, gevolgd door kleine ASCII-letters, cijfers of koppeltekens (maximaal 64 tekens). Geef zowel `label.en` als `label.nl` op. Andere velden van meegeleverde voorstellen worden genegeerd. Zodra een dossier logboekregels heeft, moet je het meegeleverde ID, de labels en het doel ongewijzigd laten. Gebruik voor een herzien voorstel een nieuw ID en behoud het origineel. `create` schrijft naar het logboek, niet naar het bestand met meegeleverde voorstellen.
- Begin `events` met `[]`. Het register bewaart elke vastgelegde handeling met account, UTC-tijd, actie en uitkomst; een geweigerde, afgebroken of mislukte schrijfactie voegt niets toe. Een ontbrekend, ongeldig of vreemd logboek is niet beschikbaar. Gebruik `show` voor dossierinhoud en geschiedenis. Een afzonderlijke [configuratie voor het auditlog](audit-log.nl.md) kan `events` naar `change-events.json` laten verwijzen voor de vier standaard auditvelden zonder labels, notities, koppelingen, redencodes of evaluatiesamenvattingen.
- Bescherm de configuratie, voorstellen en het logboek met bestandsrechten en back-ups. Wie de bestanden rechtstreeks kan wijzigen, kan de toepassingsrechten omzeilen; het logboek is niet bestand tegen manipulatie.

Afsluitcode `0` betekent geslaagd, `1` betekent niet beschikbaar, geweigerd of niet vastgelegd, en `2` betekent ongeldige argumenten of configuratie. Voer de fictieve CLI- en terminalcontroles uit met `python3 -m unittest discover -s tests -p test_changes.py -v`.
