# Bescherm partnerinhoudsinname

[English](partner-intake.md)

De partnerinname-werkruimte beheerst hoe fictieve partnerorganisaties inhoud aan één oplossing overdragen: welke apparaten zijn gekoppeld, naar welke bronnen een organisatie mag indienen, welke beschermde indienlinks openstaan, welke inhoud is ingenomen en in welke omkeerbare huur- of definitieve afwikkelingstoestand elk item zich bevindt. Bestemmingsspecifiek beleid — wat er stroomafwaarts met verwerkte inhoud gebeurt — blijft een oplossingsbeslissing en maakt nadrukkelijk **geen** deel uit van dit blok. Alles hier is een fictieve oefening: er is geen echte upload, geen partnercontact, geen externe opslag en geen echt credential bij betrokken. Gebruik uitsluitend fictieve organisaties en lokale inhoudsbestanden.

## Probeer twee onafhankelijke oplossingen

Voer dit uit vanuit de checkout in een interactieve terminal. Bouw de addon één keer (`cd rust && cargo build`) en gebruik daarna een nieuwe wegwerpwachtzin voor de Workshop-operator; hergebruik geen accountwachtwoord. Het Library-account in dit voorbeeld kan wel lezen maar geen beheerwijzigingen vastleggen.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "partner-intake.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    if name == "workshop":
        phrase = getpass.getpass("Nieuwe Workshop-operatorwachtzin: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Gebruik een niet-lege wachtzin van maximaal 1024 tekens.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["operators"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
intake=rust/target/debug/mn-partner-intake
"$intake" "$demo/workshop/partner-intake.json"
PARTNER_INTAKE_LANG=nl "$intake" "$demo/library/partner-intake.json"
"$intake" "$demo/workshop/partner-intake.json" \
  --pair-device cam-ada foto-vrienden --reason 'Fictieve apparaatregistratie'
"$intake" "$demo/workshop/partner-intake.json" \
  --issue-link link-archief foto-vrienden archief \
  --expires 2027-06-01T00:00:00Z --uses 2 --reason 'Fictief innamevenster'
```

Workshop en Library houden onafhankelijke apparaten, links, items en opslag; geen van beide oplossingen toont de organisaties van de ander, en een account dat ontbreekt in `readers` wordt meteen geweigerd. Elke beheerwijziging toont eerst het effect, en vereist dan het typen van `VASTLEGGEN` (`RECORD` in het Engels) en het opnieuw invoeren van de oplossings-specifieke operatorwachtzin. Een wijziging wordt geweigerd wanneer het logboek groeide sinds de inspectie; bekijk de werkruimte opnieuw en probeer het nog eens.

## Koppel apparaten en wijs bronnen toe

- `--pair-device APPARAAT ORGANISATIE` koppelt een apparaat aan een geconfigureerde partnerorganisatie. Een ingetrokken apparaat kan opnieuw worden gekoppeld; de nieuwe koppeling start een verse levenscyclus.
- `--revoke-device APPARAAT` beëindigt een koppeling onmiddellijk: inzendingen via het apparaat stoppen en de intrekking wordt met actor, tijdstip en reden in het logboek vastgelegd.
- Bronnen worden per indienlink toegewezen en moeten op de geconfigureerde toegestane lijst van de organisatie staan; een link voor een bron buiten die lijst wordt geweigerd.

## Bescherm indienlinks

- `--issue-link LINK ORGANISATIE BRON --expires TIJDSTIP [--uses N]` opent een begrensd innamevenster. Het verlooptijdstip is een canoniek UTC-tijdstip (`YYYY-MM-DDTHH:MM:SSZ`) strikt in de toekomst; het budget `N` is 1–100 en standaard 1 (eenmalig gebruik).
- Bij uitgifte wordt een willekeurige capaciteitstoken gegenereerd die **exact één keer** op de terminal wordt getoond; alleen de sha256-digest wordt in het logboek vastgelegd. Een verloren token is niet herstelbaar — geef een nieuwe link uit.
- `--revoke-link LINK` beëindigt het venster vroegtijdig; de capaciteit stopt meteen met werken. Link-ID's zijn definitief: een ingetrokken, verlopen of uitgeput ID wordt nooit opnieuw uitgegeven.
- Verloop, budget en intrekking worden afgedwongen bij het lezen van de werkruimte, bij het plannen van een inzending en bij het herspelen van het logboek.

## Neem inhoud in

`--submit LINK --device APPARAAT --capability TOKEN --content PAD` authenticeert met de capaciteitstoken — zonder terminalceremonie — en legt de inname vast als elke voorwaarde standhoudt:

- de link is uitgegeven, niet ingetrokken, niet verlopen en heeft budget over;
- de token komt overeen met de opgeslagen capaciteitsdigest van de link;
- het apparaat is momenteel gekoppeld en behoort tot de organisatie van de link (inname steekt nooit organisaties over);
- de inhoud is een gewoon bestand van maximaal 1 MiB; de sha256-digest is nieuw voor deze oplossing (dubbele inname wordt permanent geweigerd, ook na afstoting);
- de organisatie zit onder haar geconfigureerde opslagcapaciteit.

De lokale opslagadapter bewaart de bytes inhoud-geadresseerd onder de digest in de `storage`-map van de oplossing, atomair geschreven (tijdelijk bestand, fsync, hernoemen). Het item-ID is afgeleid van de digest (`item-` plus de eerste 12 hexadecimale tekens). Als de logboekregistratie niet landt (conflict of onbeschikbaar logboek), wordt de zojuist geschreven inhoud weer verwijderd: het logboek blijft de enige waarheid.

## Voorbereiden, verwerken, huren, afwijzen en afstoten

Items doorlopen een strikte volgorde, elke stap een beheerwijziging in het logboek: `--prepare` (alleen verse inname), `--process` (alleen voorbereid), `--rent` en `--return` (een omkeerbare toegangstoestand tussen verwerkt en verhuurd), `--reject` (een actief, niet-verhuurd item; de reden is het afwijzingsbericht en de toestand is definitief) en `--dispose` (elke toestand behalve verhuurd; opgeslagen inhoud wordt verwijderd en de capaciteit van de organisatie komt vrij). Een verhuurd item moet worden teruggegeven voordat het kan worden afgewezen of afgestoten; een afgestoten item is definitief.

## Configureer een oplossing

Gebruik het [versie-1-toegangscontract voor oplossingen](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een aparte privémat per oplossing en een eigen `scope`-ID per oplossing. Configuratie is vertrouwde lokale deployment-invoer, geen manier om jezelf toegang te geven. Bescherm configuratie-, verifier-, logboek- en opslagbestanden met bestandssysteemrechten. De opdracht controleert het huidige OS-account tegen `readers`; `operators` kent een deelverzameling van die accounts eigen gezouten wachtzin-verifiers toe, zoals hierboven gegenereerd. Kopieer geen credentials tussen oplossingen. Een leeg `operators`-object maakt beheerwijzigingen onmogelijk; de werkruimte blijft leesbaar en capaciteits-geauthenticeerde inzendingen blijven voor lezers werken.

- Zet `mode` op `synthetic-test-only`. `events` is het logboek en `storage` de inhoudsmap: aparte oplossingslokale relatieve paden, verschillend van elkaar en van de configuratie. Het logboek is ook de toestandsopslag: bewerk of verwijder het niet om een apparaat, link of item te veranderen. Het is een operationele audittrail, geen tamper-proof opslag. De eerste geslaagde wijziging maakt het logboek aan; de eerste inzending maakt de opslagmap aan.
- `organizations` mapt organisatie-ID's op `{"sources": [...], "capacity": N}`: een niet-lege toegestane lijst van bron-ID's en het maximum aantal items dat de organisatie tegelijk opgeslagen mag houden (afstoting maakt capaciteit vrij; afwijzing niet).
- Apparaat-, link-, organisatie-, bron- en item-ID's beginnen met een kleine ASCII-letter, gebruiken kleine ASCII-letters, cijfers of koppeltekens en bevatten maximaal 64 tekens.
- Elke wijziging draagt een reden van 1-200 afdrukbare tekens en legt oplossings-scope, UTC-tijdstip, actor, handeling en uitkomst vast. Gebeurtenissen uit de scope van een andere oplossing, of een onmogelijke geschiedenis (een inzending via een niet-gekoppeld apparaat, voorbij een budget of capaciteit), maken het logboek onleesbaar: de werkruimte faalt gesloten in plaats van scopes te mengen.

Exitcode `0` betekent dat de werkruimte is getoond of een wijziging is vastgelegd. `1` betekent dat toegang is geweigerd, het logboek of de opslag niet kon worden gebruikt, de wijziging conflicteerde, een capaciteit niet overeenkwam of niets is vastgelegd. `2` betekent ongeldige argumenten of configuratie.

## Levering en acceptatie

Dit blok is Rust-native op de samengevoegde kern: de geïsoleerde out-of-process addon `rust/crates/addon-partner-intake` (binary `mn-partner-intake`, addon-id `partner-intake`) draagt zijn logboek (flock/atomair hernoemen/fsync), scrypt-bevestiging en terminalceremonie in de crate, en de gedeelde kern blijft ongewijzigd op het additieve workspace-lid en de additieve harness-startlaag na. Hosted modus (`mn-partner-intake serve`) ontsluit de alleen-lezen werkruimtestatus achter het identiteitscontract van de gateway; wijzigingen blijven op de terminal-CLI. De acceptatietests draaien dezelfde binary bij elke backendkeuze:

```sh
python3 tests/harness.py discover -s tests -p test_partner_intake.py                     # standaardbackend
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_partner_intake.py     # expliciete rust-backend
```
