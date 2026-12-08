# Beheer begrensde partnerhandelingen

[English](partner-operations.md)

De lokale partnerwerkruimte beheert een begrensde partneroefening: beheerde ruimten, toegewezen middelen, schermen, operationele groepen, medewerkers en incidenten, bevoegde schermstatus, afstandsbediening van schermen, apparaatkoppeling en beoordeelde lokale dienstoverdracht. Alles is een **fictieve oefening**: fictieve organisaties, fictieve partneraccounts en een lokale apparaatadapter. Een vastgelegd commando is alleen een auditrecord — **er wordt nooit fysieke besturing geactiveerd**, er wordt geen apparaat via een netwerk benaderd en geen mandaat verleent echte bevoegdheid. Gebruik uitsluitend fictieve gegevens.

## Probeer twee onafhankelijke oplossingen

Voer dit uit vanuit de checkout in een interactieve terminal. Gebruik een nieuwe wegwerpwachtzin voor de Workshop-beoordelaar; hergebruik geen accountwachtwoord. Het Library-account in dit voorbeeld kan lezen maar geen wijzigingen vastleggen.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "partner-operations.json"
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
rust/target/debug/mn-partners "$demo/workshop/partner-operations.json"
PARTNERS_LANG=nl rust/target/debug/mn-partners "$demo/library/partner-operations.json"
rust/target/debug/mn-partners "$demo/workshop/partner-operations.json" \
  --display-command on room-hall --as ada --org north-org --reason 'Fictieve ochtendcontrole'
rust/target/debug/mn-partners "$demo/workshop/partner-operations.json" \
  --review-handoff shift-current approve --reason 'Fictieve beoordeling'
```

Workshop en Library houden onafhankelijke mandaten, toewijzingen, koppelingen, dienstoverdrachten en incidenten; geen van beide oplossingen toont de gegevens van de andere, en een account dat ontbreekt in `readers` wordt direct geweigerd. Elke wijziging toont eerst het effect, vereist dan het typen van `VASTLEGGEN` (`RECORD` in het Engels) en het opnieuw invoeren van de oplossingspecifieke beoordelingswachtzin. Een wijziging wordt geweigerd wanneer het journaal sinds de inspectatie is gegroeid; bekijk de werkruimte opnieuw en probeer het nog eens.

## Mandaten, scopes en bevoegdheidsklassen

Partnermandaten zijn gejournaalde bestuursrecords, geen credentials: ze zeggen welk fictief partneraccount mag handelen, in welke organisatie, met welke bevoegdheidsklasse en in welke ruimte.

- `--issue-grant ACCOUNT ROL --org ORG [--room RUIMTE] [--expires TIJDSTIP]` verleent een mandaat. `ROL` is precies één bevoegdheidsklasse: `operator` (werkruimtehandelingen: schermcommando's, dienstoverdrachten, incidenten), `pairing` (alleen apparaatkoppeling) of `physical` (alleen fysieke-besturingscommando's). Zonder `--room` is het mandaat organisatiebreed; met `--room` dekt het alleen die ruimte. `--expires` is een canoniek UTC-tijdstip strikt in de toekomst; een verlopen of ingetrokken mandaat staat niets toe. Eén actief mandaat per account en organisatie: trek het eerst in voordat u een nieuw verleent.
- `--revoke-grant ACCOUNT --org ORG` beëindigt het actieve mandaat onmiddellijk. Deze destructieve wijziging toont vooraf wat stopt met werken.
- Een begrensde handeling (`--as ACCOUNT --org ORG`) wordt geweigerd wanneer het account geen actief mandaat heeft, wanneer de klasse van het mandaat de handeling niet dekt, of wanneer een ruimtegebonden mandaat de doelruimte niet dekt. Bedieningsacties koppelen nooit apparaten; koppeling commandeert nooit schermen; en **fysieke besturing vereist de apart goedgekeurde `physical`-bevoegdheid** — zonder die bevoegdheid wordt er niets geactiveerd, ooit.

## Begrensde handelingen

- `--pair-device APPARAAT RUIMTE VERLOOPT --as ACCOUNT --org ORG` vraagt apparaatkoppeling aan met een begrensd venster; `--complete-pairing APPARAAT --as ACCOUNT --org ORG` voltooit die binnen het venster. Een verlopen venster wordt geweigerd en een gekoppeld apparaat koppelt nooit opnieuw.
- `--display-command on|off RUIMTE --as ACCOUNT --org ORG` commandeert elk gekoppeld scherm van de ruimte. Elk apparaatresultaat wordt eerlijk vastgelegd: een offline apparaat wordt als `unavailable` gejournaald, nooit als gesimuleerd succes, en de samenvatting meldt hoeveel doelen werden bereikt (gedeeltelijke storing).
- `--physical-command lock|unlock APPARAAT --as ACCOUNT --org ORG` legt een fysiek-besturingscommando vast voor een gekoppelde deur. Het commando wordt alleen vastgelegd; het blok activeert niets. Een offline apparaat wordt als `unavailable` vastgelegd.
- `--submit-handoff DIENST RUIMTE SAMENVATTING --as ACCOUNT --org ORG` dient een lokale dienstoverdracht in ter beoordeling; `--review-handoff DIENST approve|reject` legt het besluit van de beoordelaar vast. Alleen een wachtende overdracht kan worden beoordeeld, een goedgekeurde overdracht is definitief en een afgewezen overdracht kan als nieuwe cyclus opnieuw worden ingediend.
- `--open-incident INCIDENT RUIMTE SAMENVATTING --as ACCOUNT --org ORG` en `--close-incident INCIDENT --as ACCOUNT --org ORG` beheren incidenten binnen de scope van het mandaat. Een gesloten incident kan als nieuwe cyclus worden heropend.

## Werkruimtestructuur

- `--register-room ID NAAM` en `--register-group ID NAAM` registreren beheerde ruimten en operationele groepen. Toewijzingen en begrensde handelingen reiken alleen tot geregistreerde eenheden.
- `--assign ITEM SOORT DOEL NAAM` wijst een middel, scherm of medewerker (`SOORT` is `resource`, `display` of `staff`) toe aan een geregistreerde ruimte of groep; `--unassign ITEM` maakt het vrij. Een item kan slechts één actieve toewijzing hebben: een conflicterende toewijzing wordt geweigerd totdat het item is vrijgemaakt.

## Configureer een oplossing

Gebruik het [versie-1-toegangscontract voor oplossingen](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een aparte privémap per oplossing en een eigen `scope`-ID per oplossing. Configuratie is vertrouwde lokale invoer, geen manier om uzelf toegang te geven. Bescherm configuratie-, verifier-, journaal- en adapterbestanden met bestandssysteemrechten. Het commando toetst het huidige OS-account aan `readers`; `reviewers` kent een deelverzameling van die accounts eigen gezouten beoordelingswachtzin-verifiers toe, zoals hierboven gegenereerd. Kopieer geen credentials tussen oplossingen. Een leeg `reviewers`-object maakt de werkruimte alleen-lezen.

- Zet `mode` op `synthetic-test-only`. `events` is het journaal en `devices` de lokale apparaatadapter, beide aparte oplossingslokale relatieve paden. Het journaal is ook de toestandsopslag: bewerk of verwijder het niet om een mandaat of toewijzing te veranderen. Het is een operationele audittrail, geen tamper-proof opslag. De eerste geslaagde wijziging maakt het bestand aan in een bestaande map.
- De apparaatadapter bevat de fictieve apparaten: een platte array objecten met precies `id` (kleine-letteridentifier), `kind` (`display` of `door`) en `online` (boolean). De adapter bewerken simuleert dat een apparaat offline gaat; een ontbrekende of onjuiste adapter laat de apparaatgerelateerde oppervlakken gesloten falen in plaats van status te verzinnen.
- ID's beginnen met een kleine ASCII-letter, gebruiken kleine ASCII-letters, cijfers of koppeltekens en bevatten maximaal 64 tekens. Namen, samenvattingen en redenen worden letterlijk in het journaal vastgelegd (1-200 afdrukbare tekens).
- Elke wijziging draagt een reden en legt de oplossings-scope, UTC-tijd, actor, actie, uitkomst en de onderwerpvelden vast; begrensde handelingen leggen ook het partneraccount (`account`) vast namens wie ze handelen. Gebeurtenissen uit de scope van een andere oplossing maken het journaal onleesbaar: de werkruimte faalt gesloten in plaats van scopes te mengen.

Exitcode `0` betekent dat de werkruimte is getoond of dat een wijziging volledig is vastgelegd. `1` betekent dat toegang is geweigerd, dat het journaal of de adapter niet kon worden gebruikt, dat de wijziging conflicteerde of door een regel werd geweigerd, of dat een apparaatcommando is vastgelegd zonder elk doel te bereiken (de eerlijke uitkomsten staan in het journaal). `2` betekent ongeldige argumenten of configuratie.

## Reconciliatie met de inventaris van issue #135

Elke handeling uit [het delivery-issue](https://github.com/TOAOsanjay/Manage-Next/issues/135) koppelt aan de implementatie en het lokale bewijs (`tests/test_partner_operations.py` en `cargo test -p addon-partners`, beide gedraaid op de commit die in het pull request is vastgelegd):

- Beheerde ruimten en operationele groepen → `--register-room` / `--register-group`, werkruimteweergave (`test_conflicting_assignments_and_destructive_release`, `test_invalid_arguments_and_broken_storage_fail_closed`).
- Toegewezen middelen, schermen en medewerkers → `--assign` / `--unassign` met weigering van conflicterende toewijzing (`test_conflicting_assignments_and_destructive_release`).
- Partnermandaten met rollen per organisatie en ruimte → `--issue-grant` / `--revoke-grant`, mandaatscope, verval en intrekking (`test_governance_changes_need_confirmation_and_fresh_authentication`, `test_grant_lifecycle_bounds_and_revocation`, `test_scoped_actions_enforce_grants_authority_classes_and_room_scope`).
- Bevoegde schermstatus → de apparaatweergave van de werkruimte, koppelingsstatus plus lokale adapterstatus (`test_workspace_read_is_scoped_per_solution`).
- Apparaatkoppeling, gescheiden van bedieningsacties → `--pair-device` / `--complete-pairing` onder de `pairing`-bevoegdheid, met verlopen koppeling (`test_pairing_expiry_completion_and_reuse`).
- Afstandsbediening van schermen → `--display-command` onder de `operator`-bevoegdheid, met offline apparaten en gedeeltelijke storingen eerlijk vastgelegd (`test_display_command_reports_partial_failure_honestly`).
- Fysieke besturing alleen onder goedgekeurde bevoegdheid → `--physical-command` onder de `physical`-bevoegdheid; vastgelegd, nooit geactiveerd (`test_scoped_actions_enforce_grants_authority_classes_and_room_scope`, `test_offline_physical_device_is_recorded_as_unavailable`).
- Beoordeelde lokale dienstoverdracht → `--submit-handoff` / `--review-handoff` (`test_handoff_review_and_incident_lifecycle`).
- Incidenten binnen de scope → `--open-incident` / `--close-incident` (`test_handoff_review_and_incident_lifecycle`).
- Verse autorisatie voor gevoelige wijzigingen, destructieve bevestiging → de getypte `VASTLEGGEN`/`RECORD`-bevestiging plus de verse scrypt-beoordelingswachtzin bij elke wijziging (`test_governance_changes_need_confirmation_and_fresh_authentication`, `test_conflicting_update_is_refused`).
- Registratie en veilige standaardwaarden → de gejournaalde toestandsopslag met scope/tijd/actor/actie/uitkomst/reden per record; verlopen en ingetrokken mandaten staan niets toe; handelingen buiten scope, buiten de organisatie of met de verkeerde klasse worden geweigerd (`test_workspace_read_is_scoped_per_solution`, `test_scoped_actions_enforce_grants_authority_classes_and_room_scope`).

Beschikkingen voor handelingen die hier **niet** zijn opgeleverd:

- Het authenticeren van partneraccounts zelf (aanmelden, sessies) is domein-eigen: de identiteitsfamilie bezit dit onder [#14](https://github.com/TOAOsanjay/Manage-Next/issues/14) en [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130). Mandaten in dit blok zijn fictieve journaalrecords, nooit credentials.
- Echte apparaatintegratie, -detectie en fysieke activering zijn domein-eigen en blijven uitgeschakeld: het activeren van fysieke besturing vereist een goedgekeurd bevoegdheidsbeleid en een eigen delivery-issue; dit blok legt alleen commando's vast tegen een lokale adapter.
- Een achtergrondpurge van verlopen mandaten, koppelingen en overdrachten is niet opgeleverd; het verlopen wordt afgedwongen bij het lezen van de werkruimte en bij het plannen van een wijziging, de familiebrede grens die ook in [het identiteitsfamilie-record](identity-family.nl.md) staat.
- Relatiebeheer tussen organisaties voorbij deze werkruimte (ledenrelaties per oplossing) blijft bij het [ledenregister](memberships.nl.md) onder [#15](https://github.com/TOAOsanjay/Manage-Next/issues/15); geen enkele handeling van dit blok wijzigt lidmaatschappen.
- Geen enkele handeling uit de door beslissing afgeschafte set ([#61](https://github.com/TOAOsanjay/Manage-Next/issues/61)) is hier geïmplementeerd of ingeschakeld.

## Rust-addon

Dit blok is Rust-native: het is geboren aan de Rust-kant van de strangler fig als de geïsoleerde addon `rust/crates/addon-partners` (binary `mn-partners`, addon-id `partner-operations`); er bestaat geen Python-module. De zuivere getypeerde kern (`workspace`) heeft geen I/O en geen klok; het journaal (flock/atomische rename/fsync), scrypt-bevestiging en terminalceremonie-primitieven zitten in de crate, als zus van `addon-verification`. Hosted modus (`mn-partners serve`) ontsluit de alleen-lezen werkruimteweergave achter het identiteitscontract van de gateway; wijzigingen blijven op de terminal-CLI waar de bevestigingsceremonie leeft. De acceptatietests beoordelen de addon onder elke backendkeuze via de additieve harness-routering:

```sh
python3 tests/harness.py discover -s tests -p test_partner_operations.py                    # standaardbackend
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_partner_operations.py    # Rust-backend
cargo test -p addon-partners                                                               # zuivere kern + hosted contract
```
