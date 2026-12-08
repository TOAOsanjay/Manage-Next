# Rust-herfundament spike (poorten G0 + G1)

[English](rust-spike.md)

Dit is de begrensde eerste spike van het goedgekeurde TOAO Rust-herfundamentontwerp: hij bewijst het addon-patroon op het kleinste volledige contract voordat er een familie wordt geport. De Python-acceptatiesuite blijft de rechter — asserties, catalogi, voorbeelden en doccontracten zijn ongewijzigd; alleen de startlaag past zich aan. Fase 2 van het herfundament is onderweg: groepen worden nu naar eigen geïsoleerde addons geport, de rapportage- en analysegroep onder hen in `addon-reports` en `addon-analytics`; dit document blijft het G0+G1-spikerecord.

## Wat er in de workspace staat

De Cargo-workspace staat in `rust/`, naast de Python-boom (de mapnaam `manage-next/` uit het ontwerp is al in gebruik door het dev-launcherbestand):

| Crate | Rol |
| --- | --- |
| `mn-core` | Gedeelde contractprimitieven: cataloguslader, oplossingconfiguratie v1-validatie en padbegrenzing, `string.Template`-substitutie, HTML-escape, catalogusformattering, querygrammatica, canonieke UTC, JSON-projectieformaat, antwoordheaders, tty-wachtwoordinvoer |
| `mn-addon` | Addon-SDK: manifestcontract v2 (parse/validatie, `core_api`-bereikcontrole bij installatie), het capability/beschikbaarheidsmodel, de hosted adapter (Fase 1), en de gedeelde `parity`-launchersteiger waarop elke blok-CLI is gebouwd |
| `addon-analytics` | Fase 2: de addon voor begrensde analyse — pure getypte kernen (broncontract van handelingenexports, vrijgavebeleid van fictieve totalen, request-/renderpijplijn) plus de parity-launcher en hosted adapter; bouwt haar eigen binary `mn-analytics` (een aparte binary per addon, zodat het bijwerken van analyse de rapportage- of audit-addon nooit opnieuw uitrolt) |
| `addon-audit` | De auditlog-addon: pure getypte kern (snapshotvalidatie, selectie, stabiele ordening, content-geadresseerde groepen, paginering, tweetalige rendering) plus de CLI/HTTP-adapter; bouwt de multi-call binary `mn` |
| `addon-reports` | Fase 2: de addon voor rapportage- en bezorgadapters — pure getypte kern (strenge datum-/dekkingsvalidatie, padbegrenzing, veilig falende bronlezingen, bezorg-draadformaat) plus de CLI-adapter (`mn-reports`); de Unix-socket-berichtenadapter blijft synchroon en met minimale rechten |
| `mn-cluster` | Fase 1: de hostende kern — register, levenscyclus, updates met gereedheidspoort en auto-rollback, plafonds/quarantaine, besluitenregister, out-of-proces-supervisor |
| `mn-gateway` | Fase 1: de kernrand en binary — identiteit, addon-routing met de circuit breaker, eerlijk absent, operator-admin-API |
| `addon-probe` | Fase 1: contractconformiteitsprobe voor de isolatieacceptatie (acceptatieondersteuning, geen productfamilie) |
| `addon-catalog-resources` | Fase 2: de groep dienstencatalogus en middelen ([#21](https://github.com/TOAOsanjay/Manage-Next/issues/21)) als twee geïsoleerde addons — `mn-resources` (alleen-lezen resource-inspectie uit oplossingsgebonden waarnemingen) en `mn-service-catalog` (dienstgezondheid + geauditeerde loopback-overdracht). Pure kernen (begrensde synthetische-JSON-lezing, veldprojectie en waarnemingsstatussen; bestemmings-/formulier-/tokengrammatica; flock-journaal) plus een gedeelde CLI/gehoste adapter. Voegt het `mn-core`-journaal (flock + atomische replace) en test-seamprimitieven toe |

De toolchain is vastgezet in `rust/rust-toolchain.toml`; `Cargo.lock` is meegecommit. Het flock- + atomic-replace-journaalprimitief kwam mee met de dienstencatalogusoverdracht (Fase 2); fsync-crashconsistentie en scrypt-bevestiging komen mee met het volgende schrijfblok (poort G2).

## Lokaal bouwen en verifiëren

Vanaf de projectroot (geen GitHub Actions; alle controles zijn lokaal):

```sh
(cd rust && cargo build && cargo test)
python3 -m unittest discover -s tests -p test_auditlog.py            # Python-backend (standaard)
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_auditlog.py   # Rust-backend
python3 -m unittest discover -s tests -p test_reports.py              # Python-backend (standaard)
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reports.py     # Rust-backend (CLI_BLOCKS-remap)
python3 -m unittest discover -s tests -p test_analytics.py            # Python-backend (standaard)
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_analytics.py   # Rust-backend
python3 -m unittest discover -s tests -p test_reporting_family.py     # Python-backend (standaard)
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reporting_family.py   # Rust-backend
```

`cargo test` dekt de pure kernen met vaste snapshots, exports en tijdstempels, inclusief byte-pariteitsmatrices gegenereerd uit de echte Python-blokken (`rust/crates/addon-audit/tests/fixtures/`, en 77 analysefixtures in `rust/crates/addon-analytics/tests/fixtures/` vergeleken op status, content type en body byte voor byte).

## De harness-adapter

`tests/harness.py` is additief. Met `MN_BACKEND=rust` bedient hij de `create_app`/`local_login` van het auditblok vanuit de Rust-binary (`MN_RUST_BIN`, standaard `rust/target/debug/mn`): de configuratie wordt gevalideerd door de binary zelf, de launcher draait onder een PTY waarbij het wachtwoord bij de prompt wordt ingevoerd, en de gereed-URL wordt geparseerd — de eigen HTTP-requests van de test beoordelen Rust dan end-to-end (Basic-auth, vervalste identiteitsheaders, HTML-bytes, JSON, statussen, beide talen). Elk ander `auditlog`-primitief wordt opnieuw geëxporteerd uit de echte Python-module, zodat niet-geporte blokken hun exacte semantiek behouden; draai andere families op de standaardbackend tot ze porten. Geporte CLI-blokken worden bij de `subprocess.Popen`-naad omgezet (`CLI_BLOCKS`, momenteel het rapportblok): een ongewijzigde test die `[sys.executable, <blok>.py, …]` start, beoordeelt in plaats daarvan de Rust multi-call binary, waarbij `MN_ROOT` wordt geïnjecteerd zodat de gedeelde catalogi vanuit elke werkmap gevonden worden.

De groep dienstencatalogus en middelen (Fase 2) overbrugt op dezelfde manier, maar via het gehoste contract in plaats van een PTY: hun tests roepen `create_app(config)` in-proces aan, dus de proxy geeft een forwarder terug die `mn-resources serve`/`mn-service-catalog serve` start achter een per-start hosttoken en elk WSGI-environ als HTTP-aanvraag doorgeeft — `REMOTE_USER` wordt de geïnjecteerde identiteit, de per-aanvraag lokale wachtwoordverifier van de gateway wordt als oordeel doorgegeven, en een actieve `unittest.mock.patch`-fout wordt vertaald naar een test-only seam-header (alleen gehonoreerd onder `MN_TEST_SEAMS=1`). Beweringen, catalogi en voorbeelden blijven onaangeraakt.

De stdlib-unittest-runner heeft geen pre-import-hook onder `python3 -m`, dus de additieve runner is de startnaad voor de Rust-backend; `python3 -m unittest discover ...` blijft de standaardbackendopdracht.

Het analyseblok heeft geen test in CLI-vorm: zijn rechter importeert `create_app` en roept de teruggegeven WSGI-app in-proces aan, met een geïnjecteerde klok en een per-request identiteit. De harness proxyt `analytics.create_app` daarom naar één gestarte hosted `mn-analytics` per aanroep en speelt de rol van de kern — hij houdt het host-token per spawn vast, verwijdert elke door de client meegegeven identiteitsheader, injecteert de gateway-identiteit en laat een afwezige identiteit afwezig, zodat de eigen `403` van het blok is wat de rechter ziet. Headernamen worden hersteld naar de contractspelling (hyper schrijft ze in kleine letters) en de reason phrase komt uit de statuscode, omdat de WSGI-asserts beide vastleggen. De geïnjecteerde klok reist mee als de alleen-voor-tests-naad `MN_TODAY_UTC`.

## Addon-contractvoorbereiding (Fase 1 legt het contract vast)

- **Manifest v2** (`addon.json`, zie `rust/crates/addon-audit/addon.json`): id, semver-versie, `core_api`-bereik, tweetalige naam, mounts, grants met exacte namen, begrensde opslagpaden, health-endpoints, resourcebudget, geleverde poorten, core-only-vereisten. Dubbele sleutels en padontsnappingen worden geweigerd; `core_api` wordt bij installatie gecontroleerd, nooit tijdens runtime.
- **Capability-bewust UI-contract**: elke installatie exposeert `InstallCapabilities` (nodes, control planes, geïnstalleerde addons, basisdiensten, kernel/eBPF, CPU/geheugen). Een feature declareert een `FeatureRequirement`; de pure evaluatie geeft beschikbaarheid of concrete redenen, elk met een upgradepad (nodes toevoegen, control plane uitbreiden, een addon/basisdienst installeren, eBPF-capabele kernel, grotere VPS). De manage-app grijst niet-beschikbare features uit met de reden en het upgradepad — nooit een nep lege staat. Het model is nu committed en getest; live installatie-introspectie (Fase 1) en de tweetalige UI-rendering (Fase 3) zijn later werk.

### Magere 1-VPS-keepers voor de bootstrapfase

Vastgelegd voor Fase 1 (committed richting tenzij gemarkeerd): één statische binary met een mager releaseprofiel (staat vandaag al in de workspace); `current_thread`-tokio voor kleine addons; luie/on-demand addon-installatie; single-replica workloads en afgestelde resourcebudgetten op 1 control plane; K3s embedded etcd met behouden uitbreidingspad; lichte/optionele basisdiensten op 1 VPS met Retina optioneel op eBPF-capabele kernels (anders eerlijk `absent`). Speculatief tot meting bij G8: SQLite/Kine ultramager datastore (single-writer-afweging tegen uitbreidingsquorum), zram/swap op kleine VPS, exacte request/limit-waarden.

## Grenzen van deze spike

- De CLI-cases van de suite hardcoden het Python-launcherpad; het rapportblok wordt bij de `subprocess.Popen`-naad geremapd, zodat `tests/test_reports.py` Rust ongewijzigd beoordeelt, en de Rust-CLI-pariteit van de analyse-launcher (help, argument-/configuratiefouten, exitcodes 0/1/2, PTY-aanmelding, Ctrl+C exit 0, beide talen) wordt bewezen met directe vergelijkingsruns die bij het poortbewijs zijn vastgelegd.
- De drie `unittest.mock.patch`-bewakingen in `tests/test_analytics.py` (op `analytics.operation_counts`, `analytics.LocalAggregateAdapter.read` en `audience_analytics.solution_path`) worden inert onder de Rust-backend, omdat de gepatchte Python-functies niet meer op het requestpad liggen. Dezelfde invarianten worden opnieuw bewezen in `cargo test`: autorisatie gaat vooraf aan elke bronlezing, en een verlopen bewaarvenster leest helemaal geen totalenbron.
- De Rust-ports behouden het JSON-bestandsacceptatiecontract; geen enkele onderlaag verhuisde naar Postgres (dat blijft een door een trigger gebonden contractwijziging). Mount-bewuste link-herschrijving blijft werk voor de portalfase: de links van de analysepagina zijn root-absoluut, zoals het pariteitscontract vereist.
- Addon-isolatieacceptatie (kill/update/partitie/ongeldig manifest) is poort G3, niet deze spike; Fase 1 bewijst hem — zie [het addon-contract](addon-contract.md).
- Dependency-vendoring en `cargo-deny` zijn release-engineeringwerk (Fase 4); builds halen het vastgezette register één keer op, testruns zijn offline.
- Geen deployment, geen VM, geen productietoegang.

Zie [het auditblokcontract](audit-log.md) voor het ongewijzigde acceptatieoppervlak en [het addon-contract](addon-contract.md) voor de Fase-1-kern.