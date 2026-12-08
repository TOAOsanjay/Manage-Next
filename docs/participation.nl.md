# Bescherm deelnameprocessen

[English](participation.md) | Nederlands

Beheer de synthetische uitnodigingen en deelname van een oplossing in één register, waarbij het toegangsrecht en de inhoud strikt gescheiden blijven: een **toegangslink** is een begrensd token dat precies één keer wordt getoond en in het logboek alleen als SHA-256-digest wordt vastgelegd, **berichten en inzendingen** van deelnemers blijven in door bestandsrechten beschermde oplossingslokale bestanden, en het logboek legt verwijzingen vast — nooit tokens, nooit inhoud. Toestemming sluit de poort voor deelname: zonder expliciet antwoord met toestemming blijven inzending en agendatoegang gesloten. Inhoud is standaard privé: een registerexport is geminimaliseerd en het toevoegen van privéinhoud vereist de getypte bevestiging en verse wachtzin van de organisator, net als het verwijderen van deelnemersgegevens.

Dit blok is alleen voor synthetische oefeningen ([#138](https://github.com/TOAOsanjay/Manage-Next/issues/138)). Deelnemers, uitnodigingen en berichten zijn fictief; herinneringen worden aan een oplossingslokale testontvanger overgedragen, nooit aan een live kanaal. Bezit van een toegangsrecht wordt als gevoelig behandeld: wie een token heeft, heeft toegang, dus tokens zijn oplossingsgebonden, vervallend, intrekbaar en verschijnen nooit in het logboek, exports of transcripts.

## Probeer het deelnameproces

Gebruik een tijdelijke map in een interactieve terminal. Kies een wegwerpwachtzin, geen accountwachtwoord.

```sh
demo=$(mktemp -d)
python3 - "$demo" <<'PY'
import getpass, hashlib, json, os, pwd, secrets, sys
from pathlib import Path

root = Path(sys.argv[1])
user = pwd.getpwuid(os.getuid()).pw_name
phrase = getpass.getpass("New demo exercise passphrase: ")
if not phrase or len(phrase) > 1024:
    raise SystemExit("Use a nonempty passphrase of at most 1024 characters.")
salt = secrets.token_bytes(16)
digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
(root / "participation-events.json").write_text("[]\n", encoding="utf-8")
submissions = root / "submissions"
submissions.mkdir(exist_ok=True)
os.chmod(submissions, 0o700)
config = {"version": 1, "name": "Demo", "mode": "synthetic-test-only",
          "scope": "synthetic-demo", "events": "participation-events.json",
          "readers": [user], "organizers": [user],
          "credentials": {user: {"salt": salt.hex(), "verifier": digest.hex()}},
          "endpoint": "receive.sock", "submissions": "submissions", "valid_days": 30}
path = root / "participation.json"
path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
path.chmod(0o600)
PY
python3 participation.py "$demo/participation.json" design \
  --greeting 'Synthetic welcome: a fictional workshop series, no real data.' \
  --reminder-days 3 --feedback on --calendar on
python3 participation.py "$demo/participation.json" invite workshop-one --days 7
python3 participation.py "$demo/participation.json" show
# Antwoord met het token dat de invite-opdracht één keer toonde:
# python3 participation.py "$demo/participation.json" respond --token TOKEN --consent \
#   --message 'Synthetic participant message.' --feedback 'Synthetic feedback.'
# python3 participation.py "$demo/participation.json" submit --token TOKEN --text 'Synthetic entry.'
# python3 participation.py "$demo/participation.json" calendar --token TOKEN
# python3 participation.py "$demo/participation.json" rights --token TOKEN
```

`remind DEELNEMER` draagt één JSON-regel over — `version`, `kind` (`participation-reminder`), `scope`, `participant`, `idempotency_key`, `time` — aan de oplossingslokale Unix-socket op `endpoint` en vereist de `OK`-bevestiging; een ontvanger bevestigt één bericht per idempotency-sleutel, zodat een poging opnieuw na een verloren bevestiging niet dubbel bezorgt. Een ontbrekende, geweigerde of niet-bevestigende ontvanger is een eerlijke mislukking: er wordt geen herinneringsgebeurtenis vastgelegd. `import --source BESTAND` geeft uitnodigingen in bulk uit vanuit een oplossingslokaal JSON-array van `{"participant": …, "days": …}`-regels, alles-of-niets; elk token wordt één keer getoond, op volgorde. `export` drukt het geminimaliseerde register als JSON af; `export --content` voegt de privé deelnemerstekst toe achter de `EXPORTEREN`-ceremonie (`EXPORT` met `PARTICIPATION_LANG=en`). `revoke DEELNEMER` maakt het toegangsrecht ongeldig; `erase DEELNEMER` verwijdert alle opgeslagen deelnemersinhoud achter de `VERWIJDEREN`-ceremonie en houdt alleen het inhoudsvrije controlespoor over. `rights --token TOKEN` is het eigen gegevensrecht van de deelnemer: het drukt precies het vastgelegde record en de inhoud van die deelnemer af, en niets van iemand anders.

## Configureer een oplossing

- Gebruik het [toegangscontract versie 1](audit-log.nl.md#auditblokcontract-versie-1), een aparte privémap en een eigen `scope` voor elke oplossing. Zet `mode` op `synthetic-test-only`. De configuratie heeft precies de velden `version`, `name`, `mode`, `scope`, `events`, `readers`, `organizers`, `credentials`, `endpoint`, `submissions` en `valid_days`; onbekende of dubbele sleutels worden geweigerd.
- Rechten zijn exacte OS-accountnamen en het ene recht impliceert het andere niet: `readers` inspecteren (`show`), `organizers` configureren het ontwerp, geven uitnodigingen uit en importeren ze, exporteren, herinneren, trekken in en verwijderen. Elke organisator heeft een `credentials`-regel nodig: een gezouten scrypt-verifier (32 hex salt, 128 hex verifier), nooit een wachtzin. Kopieer geen credentials tussen oplossingen.
- Deelnemersopdrachten (`respond`, `submit`, `calendar`, `rights`) worden alleen door het capability-token begrensd — het token *is* de afgebakende autorisatie; bezit is gevoelig. Tokens zijn 64 hex-tekens, worden één keer getoond bij uitgifte en worden alleen als SHA-256-digest opgeslagen. Een ingetrokken, verwijderd, verlopen of vreemd token wordt met dezelfde boodschap geweigerd als een onbekend token, zodat een weigering nooit bevestigt dat een link ooit bestond.
- `events` is het oplossingslokale logboek; maak het aan als `[]` en gebruik opdrachten in plaats van het te bewerken. Het logboek legt geslaagde handelingen vast met scope, tijd, actor, handeling, uitkomst en gegevens. Het bevat nooit tokens, wachtzinnen, berichttekst of inzendingen — een antwoord legt toestemming en inhoudsvlaggen vast, een inzending legt de digest en het aantal tekens vast. Bescherm en back-up het logboek; het is niet manipulatiebestendig. Een ontbrekend, ongeldig of vreemd logboek is niet beschikbaar, niet een leeg register.
- `submissions` is de oplossingslokale map voor privé deelnemersinhoud: per deelnemer één `0700`-map met `message.json`, `feedback.json` en genummerde inzendingbestanden, elk `0600`, elk met `version`, `scope`, `participant`, `time`, `kind` en `text`. `endpoint` is de oplossingslokale Unix-socket van de herinneringsontvanger; die moet binnen de oplossingsmap blijven. `valid_days` (1–365) begrent hoe ver een uitnodiging mag vervallen; `--as-of` verschuift alleen de classificatie van verval en herinneringsvenster voor inzage — vastgelegde gebeurtenissen dragen altijd de echte tijd, en de organisatiewijzigingen (`design`, `invite`, `import`, `revoke`, `erase`) accepteren het nooit.
- Het uitnodigingsontwerp (`design --greeting … --reminder-days N [--feedback on|off] [--calendar on|off] [--retention-days N]`) sluit de poort voor uitgifte: geen ontwerp, geen uitnodigingen. Feedback en agendatoegang zijn per oplossing opt-in; een antwoord met feedback wordt geweigerd zolang het ontwerp er niet om vraagt, en agendatoegang wordt geweigerd zolang het ontwerp die niet biedt. Herinneringen zijn begrensd tot één per deelnemer per `reminder_days`-venster.

De uitrolbeheerder beheert configuratie en bestandstoegang; deze controles isoleren geen gebruikers die die bestanden rechtstreeks kunnen wijzigen.

Afsluitcode `0` betekent succes, `1` betekent geweigerd, verlopen, dubbel, snelheidslimiet, niet beschikbaar, niet bevestigd of niet vastgelegd, en `2` betekent ongeldige argumenten of configuratie. Voer de synthetische CLI-, terminal- en registercontroles uit met:

```sh
python3 -m unittest discover -s tests -p test_participation.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_participation.py -v
(cd rust && cargo test -p addon-participation)
```

Hetzelfde acceptatiebestand beoordeelt het Python-blok en de Rust-addon (`rust/crates/addon-participation`, binary `mn-participation`); de Rust-bouw heeft eerst `cargo build --workspace` in `rust/` nodig.
