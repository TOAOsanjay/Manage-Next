# Addon-contract v2 en de stabiele kern (Fase 1, poort G3)

[English](addon-contract.md)

Fase 1 van het goedgekeurde Rust-herfundament legt het addon-contract vast en bouwt de stabiele kern die addons host. De harde regel: **een addon-update of -fout legt nooit de kern of een andere addon plat.** De kern importeert nooit addon-code — addons zijn out-of-proces childprocessen, uitsluitend via loopback-HTTP bereikbaar. De Python-acceptatiesuite blijft de rechter: de 21-testbaseline en de audit- en rapportsuites (`MN_BACKEND=rust`) slagen met ongewijzigde asserties.

## Wat kern is, wat een addon is

| Crate | Rol |
| --- | --- |
| `mn-cluster` | De hostende kern: oplossingsregister, addon-levenscyclus (pure toestandsmachine), updates met gereedheidspoort en auto-rollback, foutplafonds en quarantaine, het besluitenregister, en de out-of-proces-supervisor. De bootstrap-orkestratielagen komen bij poort G4 in deze crate. |
| `mn-gateway` | De kernrand en binary (`mn-gateway serve`): identiteitseigendom, addon-routing met de circuit breaker, eerlijke absent-antwoorden, en de operator-admin-API. |
| `mn-addon` | De addon-SDK: manifest v2 parse/validatie, het capability-model, de hosted adapter (host-token + geïnjecteerde-identiteit-authenticatie, health-routes, loopback serve-levenscyclus), en de gedeelde module `parity` met de launchersteiger voor het werkstation waarop elke blok-CLI is gebouwd (argparse-compatibel parsen, tweetalige cataloguskeuze, de tty-wachtwoordprompt met `getpass`-pariteit, de constant-time Basic-auth-gateway op loopback, en de bind / ready-regel / graceful-shutdown-levenscyclus). `addon-audit` en `addon-analytics` zijn op die steiger gebouwd, zodat er één launcherconventie is in plaats van een kopie per groep. |
| `addon-audit` | De auditlogfamilie: ongewijzigde pariteits-CLI plus een hosted modus (`mn audit serve`). |
| `addon-reports` | De groep rapportage- en bezorgadapters (Fase 2): pariteits-CLI (`mn-reports`) op het gevalideerde broncontract van handelingenexports, met de oplossingslokale Unix-socket-bezorgadapter; alleen CLI, synchroon, minimale rechten. |
| `addon-analytics` | De groep begrensde analyse (Fase 2): pure kernen voor het broncontract van handelingenexports, het vrijgavebeleid van fictieve totalen en de request-/renderpijplijn van analyse, plus de parity-launcher (`mn-analytics`) en een hosted modus (`mn-analytics serve`). |
| `addon-probe` | Contractconformiteitsprobe voor de isolatieacceptatie — acceptatieondersteuning, geen productfamilie. De risks-familie voegt zich bij de isolatiematrix bij poort G2. |
| `addon-verification` | De familie verificatiebesluiten en uitzonderingen (#123): het eerste schrijfblok — logboek (flock/atomisch/fsync), scrypt-bevestiging en de terminalceremonie leven in de crate; pariteits-CLI plus een alleen-lezen hosted modus (`mn-verification serve`). |
| `addon-signin` | De familie aanmeld- en herstelprocedures (#130): de ceremoniestatemachine (codes, TOTP, herstelcodes, ed25519-passkeys, tweede factoren, begrensde aanmelding, overdrachten, rolhints, één gedeelde snelheidslimiet) op een flock/atomische tijdgebonden toestandsopslag; ceremonie-launcher-CLI met onderhouds-subcommando's achter verse scrypt-authenticatie plus een hosted modus (`mn-signin serve`) waarvan de enige identiteitsgeautoriseerde route de toestandsmetadata-lezing is. |

## Manifest v2 (`addon.json`)

```json
{
  "id": "audit",
  "version": "0.1.0",
  "core_api": "^0.1",
  "name": { "en": "Audit log", "nl": "Auditlog" },
  "routes": ["/a/audit"],
  "grants": { "read": [] },
  "storage": [],
  "health": {},
  "resources": { "cpu_millis": 100, "mem_mib": 32, "port": 0 },
  "provides": [],
  "requires": { "core": ["solution-registry", "identity"] },
  "entry": ["mn", "audit"]
}
```

- `id`: lowercase slug; `version`: onafhankelijke semver; `core_api`: semver-bereik, gecontroleerd **bij installatie, nooit tijdens runtime** — incompatibele addons worden geweigerd vóór bind.
- `routes`: exact één mount, `/a/<id>` (Fase 1; de gateway stript het voorvoegsel vóór doorsturen).
- `grants`: exacte-namenlijsten per actie, vormgevalideerd; lezersautorisatie blijft de exacte `readers`-lijst van de oplossingsconfiguratie (de pariteitswaarheid). Actiegrants binden schrijffamilies bij G2.
- `storage`: oplossingsrelatieve begrensde paden; `..`, absolute paden en dubbele JSON-sleutels op elke diepte worden geweigerd.
- `health`: liveness `/healthz`, readiness `/readyz` (getoonde standaarden; `{}` accepteert ze).
- `resources`: cpu/geheugenbudget en de lokale poort (`0` = tijdelijk).
- `requires.core`: alleen kerndiensten — nooit de internals van een andere addon.
- `entry`: bundle-relatieve argv. De host start `entry… serve --config <oplossing> --port <poort>`; het uitvoerbare bestand moet bestaan vóór bind.

Een **bundle** is een versioned map: `addon.json` + het entry-uitvoerbare bestand (+ gedeelde data die de addon uit de projectroot leest). Een update is een nieuwe bundle; de host bewerkt nooit de bestanden van een draaiende instantie.

## Hosted HTTP-contract

- CLI: `<entry…> serve --config PAD --port N` (strikt; exit 2 bij argument-/configuratiefouten, exit 1 bij bindfout, exit 0 bij SIGINT/SIGTERM).
- De addon bindt uitsluitend 127.0.0.1 en print de vaste machine-geparseerde regel `Ready: http://127.0.0.1:<poort>/`.
- `GET /healthz` → 200 zolang het proces leeft; `GET /readyz` → 200 wanneer de adapter kan bedienen. Gereedheid betekent "kan bedienen": een ontbrekend databestand blijft een eerlijke 503 per request, precies zoals het pariteitscontract.
- Identiteit: de gateway authenticeert de operator (loopback Basic-auth, constant-time vergelijking, catalogusrealm), stript **alle** door de browser aangeleverde identiteitsheaders, en injecteert `X-Remote-User`. De addon accepteert die identiteit alleen achter het per spawn geldige `X-MN-Host-Token` (constant-time); zonder beide, 401. Daarna gelden de grants: een niet-lezer krijgt 403, alleen-lezen-addons beantwoorden niet-GET met 405 + `Allow: GET`.
- Optionele identiteit: `addon-analytics` authenticeert met `hosted::authenticate_optional`. Het host-token per spawn blijft verplicht en constant-time vergeleken (geen geldig token, geen blok — 401), maar de door de gateway geïnjecteerde identiteit mag ontbreken, omdat het alleen-lezen analysecontract een ontbrekende lezer beantwoordt met zijn eigen `403`, exact zoals de Python-WSGI-`create_app`. `addon-audit` behoudt `hosted::authenticate` en zijn 401.
- Antwoorden gaan ongewijzigd door de gateway (status, headers, body) — inclusief de eerlijke 503's van de addon.

## Foutsemantiek en de circuit breaker

- Addon down → zijn routes geven 503 met het tweetalige catalogusbericht dat de addon en de **echte** reden noemt (procesexit, gereedheidsfout, geweigerd manifest, quarantaine, breaker open, opstarten, nooit geïnstalleerd). Nooit een nep lege lijst. `/status` en `/admin/status` tonen dezelfde waarheid.
- De breaker telt **alleen transportfouten** (connect geweigerd, timeout, reset). Elk HTTP-antwoord van een levende addon is transportsucces en reset de foutreeks. Na `failure_threshold` opeenvolgende fouten opent hij voor `open_ms`; requests falen dan snel met de eerlijke breakerreden. Na de cooldown wordt één half-open probe toegelaten; succes sluit, fout heropent.
- Een runtime-crash wordt gereapt, vastgelegd als `exit`-besluit en absent getoond met de exitdetails. Geen auto-restartbeleid in Fase 1 (een restart-loop is een nieuw foutbeleid dat eigen bewijs nodig heeft).

## Updates, rollback, plafonds, quarantaine

1. De operator stageert een nieuwe bundle en roept `POST /admin/addons/<id>/update {"bundle": …}` aan.
2. De host valideert het manifest **vóór bind** (parse, id-match, `core_api`, entry aanwezig, versie verschilt). Weigeringen worden vastgelegd en de draaiende instantie blijft onaangeroerd.
3. De kandidaat start op een eigen poort; de host wacht op de ready-regel en `/readyz` 200 binnen `readiness_window_ms`.
4. Gereed → de routingtabel wisselt onder één write-lock (atomische swap); het oude proces krijgt SIGTERM en een gracevenster. Besluitrij: `update` / `succeeded`.
5. Niet gereed → de kandidaat wordt gekilld, de laatste goede versie blijft bedienen, besluitrij: `update` / `rolled-back` met de reden. Elke fout verhoogt de teller.
6. Bij `rollback_ceiling` fouten wordt het **updatepad** in quarantaine geplaatst: verdere updates worden geweigerd (409) en een `quarantine`-besluit wordt vastgelegd. De gezonde laatste goede versie blijft bedienen — quarantaine bevriest updates, niet het verkeer. Zonder laatste goede versie (mislukte installaties) blijft de addon absent.
7. `POST /admin/addons/<id>/unquarantine` is de menselijke uitgang: hij reset de teller en legt het besluit vast.

Elke rij belandt in het **besluitenregister** (`decisions`-pad uit het kernregister): append-only JSON, flock single-writer, tmp + fsync + rename + fsync(map). Elke rij draagt een bevroren voorsteldigest — sha256 over canonieke JSON van addon/kind/from/to/manifest-digest — plus de uitkomst en reden (het ops-decisions T1-patroon).

## Kernregister en admin-API

`mn-gateway serve --config CORE.json [--port N]` laadt het register (gevalideerd vóór bind, nooit herladen):

```json
{
  "version": 1,
  "users": ["workshop-reader", "catalog-reader", "operator"],
  "operators": ["operator"],
  "addons": [
    { "id": "audit", "bundle": "bundles/audit", "solution": "solutions/audit.json" }
  ],
  "decisions": "state/decisions.json",
  "tuning": { "failure_threshold": 3, "open_ms": 5000, "request_timeout_ms": 2000,
              "readiness_window_ms": 5000, "rollback_ceiling": 3, "shutdown_grace_ms": 2000 }
}
```

Wachtwoorden worden per gebruiker bij de tty ingevoerd (getpass-pariteit); `MN_GATEWAY_CREDENTIALS` is de test-only naad voor synthetische loopback-acceptatieruns. Paden resolven tegen de configuratiemap; het decisions-pad is begrensd (relatief, geen `..`).

Openbaar: `GET /healthz`, `GET /readyz`, `GET /status` (kern- + addontoestanden, geen geheimen), `/a/<id>/…` (geauthenticeerd). Alleen operator: `GET /admin/status`, `GET /admin/decisions`, `POST /admin/addons` (installatie), `POST /admin/addons/<id>/update`, `POST /admin/addons/<id>/unquarantine`. Een geweigerde installatie bij het opstarten wordt vastgelegd en absent getoond; de kern en de andere addons blijven bedienen.

## Acceptatie (poort G3)

```sh
(cd rust && cargo build --workspace && cargo test --workspace)
python3 -m unittest discover -s tests -p test_addon_isolation.py
```

`tests/test_addon_isolation.py` (additief; geen bestaande test gewijzigd) bewijst, met audit + probe als twee onafhankelijke foutdomeinen: identiteit/grants/geweigerde vervalste headers; kill -9 midden in een request → kern en de andere addon bedienen, gefaalde routes 503 met de echte reden en een `exit`-besluit; update met falende gereedheid → auto-rollback, laatste goede versie bedient, besluit vastgelegd; gezonde update → atomische swap, oud proces uitgefaseerd; partitie → breaker opent, eerlijk absent, half-open herstel; ongeldige manifesten (fout bereik, dubbele sleutels, padontsnapping, foute entry, vreemde mount) → geweigerd vóór bind, instantie ongewijzigd, geen proces gestart; weigering bij opstarten → kern bedient de rest; plafond → quarantaine → operator vrijgave. `cargo test` dekt de pure kernen (breaker, levenscyclus, register, manifest, besluitenregister) met vaste klokken.

Test-only naden (zussen van het gesanctioneerde `MN_FAULT_INJECT`-patroon): `MN_PROBE_READY_FILE` (gereedheid faalt zolang het bestand bestaat), `MN_PROBE_PARTITION_FILE` (geaccepteerde verbindingen stil gehouden — het lokale analogon van een default-deny-partitie), `MN_GATEWAY_CREDENTIALS`. `MN_TODAY_UTC=YYYY-MM-DD` (zet de UTC-kalenderdatum van het analyseblok vast — de naad die de acceptatierechter gebruikt voor de Python-injectie `create_app(config, clock=…)`).

## Grenzen (vastgelegd, niet verstopt)

- Alleen loopback-procesgrens: uid-scheiding en NetworkPolicy-partitie zijn clustervormen, bewezen bij G4 met de gecoördineerde VM. De SYN-drop (connect-timeout) partitievariant is niet bewijsbaar op loopback zonder root; de breaker behandelt elke transportfout identiek.
- Eén mount per addon-id; multi-instantieregisters komen met de portal. Addon-HTML-links zijn root-absoluut (pariteitscontract); mount-bewuste linkherschrijving is portalwerk — acceptatieclients zetten het mountvoorvoegsel erbij.
- Cookie/CSRF/step-up-sessies zijn poort G7 (D4); Fase 1 bezit identiteit via Basic-auth + injectie.
- Geen auto-restartbeleid; de risks-familie voegt zich bij de isolatiematrix bij G2.

Zie [het spikerecord](rust-spike.md) voor G0+G1 en [het auditblokcontract](audit-log.md) voor het ongewijzigde acceptatieoppervlak.
