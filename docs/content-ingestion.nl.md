# Bescherm begrensde inhoudsinname

[English](content-ingestion.md)

Het lokale innameregister beheert begrensde inhoudsinname voor één oplossing: kortdurende clientkoppeling en intrekking, hervatbare begrensde uploads met innamevalidatie en quarantaine, bewaakte mappen met automatische-starttoestemming, goedgekeurde externe imports en de activeringspoort voor integraties. Alles is een fictieve oefening: er wordt geen watcherproces, live apparaat, echte upload of netwerkdoel benaderd, en een lokaal afrondingsontvangstbewijs bewijst **alleen lokale afronding — nooit dat inhoud elders is bewaard**. Optionele integratiereferenties blijven uitgeschakeld tot het beleid is goedgekeurd; het inschakelen van een integratie legt de beleidsverwijzing vast, nooit een referentie.

## Probeer twee onafhankelijke oplossingen

Voer dit uit vanuit de checkout in een interactieve terminal. Gebruik een nieuwe wegwerpwachtzin voor de Workshop-beheerder; hergebruik geen accountwachtwoord.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "ingestion.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    config["operators"] = {user: "custodian"}
    if name == "workshop":
        phrase = getpass.getpass("Nieuwe Workshop-beheerderswachtzin: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Gebruik een niet-lege wachtzin van maximaal 1024 tekens.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["custodians"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
python3 ingestion.py "$demo/workshop/ingestion.json"
INGESTION_LANG=nl python3 ingestion.py "$demo/library/ingestion.json"
python3 ingestion.py "$demo/workshop/ingestion.json" \
  --pair client-demo --expires 2027-06-01T00:00:00Z --reason 'Fictieve koppeling'
```

Workshop en Library houden onafhankelijke koppelingen, uploads, watches en imports; geen van beide oplossingen toont de status van de andere, een account dat ontbreekt in `readers` wordt direct geweigerd, en gebeurtenissen uit een vreemde scope maken het logboek onleesbaar in plaats van scopes te mengen.

## Rollen en ceremonies

`operators` kent elk account exact één rol toe. **Beheerdershandelingen** verplaatsen vertrouwensgrenzen — `--pair`, `--revoke-pairing`, `--release`, `--dispose`, `--import` en `--enable-integration` — en tonen eerst het effect, vereisen dan het typen van `INNAME` (`INGEST` in het Engels) en het opnieuw invoeren van de oplossingspecifieke beheerderswachtzin. **Innamehandelingen** verplaatsen inhoud — uploads (`--begin`, `--send`, `--complete`, `--abort`, `--disconnect`) en bewaakte mappen (`--watch-add`, `--watch-assign`, `--watch-start`, `--watch-pause`, `--watch-remove`, `--watch-autostart`) — en vereisen geen ceremonie, maar uploadhandelingen vereisen het lokale referentiebestand van de gekoppelde client. Een wijziging wordt geweigerd wanneer het logboek groeide sinds de inspectie; bekijk de status opnieuw en probeer het nog eens.

## Koppeling, intrekking en lokaal ontkoppelen

`--pair CLIENT --expires TIJDSTIP` geeft een kortdurende koppeling uit: het token wordt één keer gegenereerd en naar het oplossingslokale referentiebestand `storage/clients/<client>.json` (modus 0600) geschreven; het logboek legt alleen de sha256-digest vast, nooit het token. Het verlopen wordt afgedwongen bij het lezen van de status en bij het plannen van een wijziging: een verlopen koppeling machtigt niets en kan niet worden ingetrokken. `--revoke-pairing CLIENT` is de intrekking aan de serverzijde. `--disconnect CLIENT` wist alleen het lokale referentiebestand — **lokaal ontkoppelen is geen intrekking aan de serverzijde**: de koppeling blijft actief (getoond als `lokale referentie gewist`) tot een beheerder haar intrekt.

## Begrensde hervatbare uploads, innamevalidatie en quarantaine

`--begin UPLOAD --client CLIENT --destination BESTEMMING --chunks N` start een upload naar een goedgekeurde bestemming, begrensd door het geconfigureerde `max_chunks`. `--send UPLOAD --client CLIENT --chunk N --file PAD [--digest HEX]` ontvangt één fictieve chunk per aanroep: het bestand moet in de oplossingsmap liggen, niet leeg zijn en `max_chunk_bytes` respecteren. Verzendingen zijn dubbelingsveilig: dezelfde chunk met dezelfde inhoud is een no-op, dezelfde chunk met andere inhoud wordt geweigerd, en elke CLI-aanroep is een vers proces, zodat een latere aanroep hervat vanuit het logboek — dat is het herstel na herstart. Een opgegeven `--digest` die niet overeenkomt met de chunkinhoud laat de innamevalidatie falen en **plaatst de upload in quarantaine**; een upload in quarantaine accepteert niets tot een beheerder haar vrijgeeft (chunks blijven hervatbaar) of verwijdert (definitief). `--complete` vereist elke opgegeven chunk, schrijft het afrondingsontvangstbewijs (`storage/<bestemming>/<upload>.json`) via een tijdelijk bestand met fsync en atomische hernoeming, en legt de gecombineerde digest vast (sha256 over de geordende chunkdigests); een geblokkeerd ontvangstbewijs is een eerlijke mislukking en verandert geen status. `--abort` breekt een lopende upload af; een afgebroken of verwijderde ID kan opnieuw beginnen, een afgeronde ID is definitief.

## Bewaakte mappen, imports en de integratiepoort

Bewaakte mappen zijn vastgelegde status voor de lokale innameclient — er draait geen watcher. `--watch-add`/`--watch-assign` binden een map aan een goedgekeurde bestemming (een bestemming buiten scope of zonder goedkeuring wordt geweigerd), `--watch-start`/`--watch-pause`/`--watch-remove` beheren de levenscyclus, en het starten van een lopende watch is een dubbelingsveilige no-op. `--watch-autostart` vereist expliciete `--consent`-tekst, één keer vastgelegd. `--import ITEM --target DOEL --destination BESTEMMING` legt een externe import alleen vast voor doelen op de goedgekeurde `targets`-lijst van de oplossing — een niet-goedgekeurd netwerkdoel wordt geweigerd en niets benadert het netwerk. `--enable-integration NAAM` wordt geweigerd zolang de oplossing geen `integration_policy`-verwijzing draagt; mét die verwijzing legt de beheerdersceremonie de verwijzing vast — er bestaat nergens in dit blok een invoer voor referenties.

## Configureer een oplossing

Gebruik het [versie-1 oplossingscontract](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een aparte privémap per oplossing en een eigen `scope`-ID per oplossing. Configuratie is vertrouwde lokale deploymentinvoer, geen manier om jezelf toegang te geven. Naast de gedeelde velden: `operators` (account → `ingester`/`custodian`, een deelverzameling van `readers`), `custodians` (een deelverzameling van `readers` met elk een eigen gezouten scrypt-verifier zoals hierboven gegenereerd), `destinations` (virtuele paden van 1–4 kleine-lettercomponenten, nooit de gereserveerde `clients`-component), `targets` (goedgekeurde `https://`-importdoelen), `limits` (`max_chunks` 1–10000, `max_chunk_bytes` 1–67108864), `storage` (een aparte oplossingslokale relatieve map voor clientreferenties en ontvangstbewijzen) en de optionele `integration_policy`-verwijzing. Het logboek is zowel toestandsopslag als audittrail: bewerk of verwijder het niet om een koppeling, upload of watch te veranderen. Elke wijziging draagt een reden van 1–200 afdrukbare tekens en legt scope, UTC-tijd, actor, handeling en uitkomst vast.

Exitcode `0` betekent dat de status werd getoond, een wijziging werd vastgelegd, of een dubbel verzoek een no-op was. `1` betekent dat toegang werd geweigerd, het logboek of een artifact niet kon worden gebruikt, innamevalidatie een upload in quarantaine plaatste, of de wijziging conflictte. `2` betekent ongeldige argumenten of configuratie.

## Rust-addon

Hetzelfde contract wordt geleverd door de geïsoleerde Rust-addon `rust/crates/addon-ingestion` (binair `mn-ingestion`, addon-id `ingestion`): het tweede schrijfblok op de Rust-kern, met logboek (flock/atomische hernoeming/fsync), scrypt-bevestiging en terminalceremonie in de crate, precies zoals `addon-verification`; hun promotie naar `mn-core` blijft een G2-poortbeoordeling zodat parallelle ports niet conflicteren op de gedeelde kern. Hosted modus (`mn-ingestion serve`) ontsluit de alleen-lezen status achter het identiteitscontract van de gateway; wijzigingen blijven op de terminal-CLI waar de bevestigingsceremonie leeft. De acceptatietests beoordelen beide implementaties ongewijzigd:

```sh
python3 -m unittest discover -s tests -p test_content_ingestion.py                      # Python-blok
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_content_ingestion.py # Rust-addon
```
