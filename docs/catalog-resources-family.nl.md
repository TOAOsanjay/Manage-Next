# Dienstencatalogus en middelen

[English](catalog-resources-family.md)

Dit overzicht vergelijkt de groep dienstencatalogus en middelen ([issue #21](https://github.com/TOAOsanjay/Manage-Next/issues/21)) met de [handelingeninventaris](operation-inventory.nl.md), niet met een menu.
Het koppelt elke vastgelegde handeling binnen scope aan een opgeleverde implementatie met lokaal bewijs of aan een gekoppeld delivery-issue, en legt de afweging vast voor gedeelde, domeinspecifieke en niet-goedgekeurde handelingen.
Alles hier is een fictieve oefening: er is geen actief platform, geen echt credential, geen klantgegevens, geen bronaccount en geen uitgaven betrokken, en er wordt geen verantwoordelijkheid van een benoemde diensteneigenaar toegekend.

## Vastgelegde scope

De private werkinventaris legt 50 handelingen vast onder de zeven delivery-rollen van deze groep: dienstencatalogus (2), resource-inspectie (17), resource-inventaris (3), opslagtoegang (4), opslagbeleid (10), capaciteitsbeleid (4) en capaciteitsuitvoer (10).
De afstemming op rijniveau met de handelingsidentificatoren uit de inventaris blijft privé; de onderstaande tekst koppelt elke handeling openbaar.
Bestemmingen zijn voorlopige classificaties uit de inventaris, geen goedgekeurd operationeel eigenaarschap.
"Opgeleverd" betekent een fictieve capability met lokale tests, nooit goedgekeurd live gedrag.

De twee opgeleverde leespaden draaien nu op beide backends: de Python-blokken `service_catalog.py` en `resources.py`, en de geïsoleerde Rust-addons `mn-service-catalog` en `mn-resources` (crate `addon-catalog-resources`) op de samengevoegde Phase-1-kern. De port verplaatst de implementatie, niet de goedkeuringsstatus; dezelfde tests getuigen voor beide.

### Dienstencatalogus

Het inspecteren van de gezondheid van beheerdiensten en het openen van een goedgekeurde beheerdienst zijn opgeleverd in `service_catalog.py` en de addon `mn-service-catalog` ([#78](https://github.com/TOAOsanjay/Manage-Next/issues/78)), getuigd door `tests/test_service_catalog.py` en `tests/test_catalog_resources_family.py`.
De catalogus leest de laatste gezondheidswaarde uit de eigen fictieve waarnemingsbron van de oplossing en neemt nooit contact met een dienst; **Onbekend** betekent geen bruikbare waarneming, niet een storing.
Openen is een bestuurde overdracht, geen proxy: een dienstgebonden bevestigingsformulier post alleen naar de catalogus, vereist een expliciete bevestiging en een opnieuw ingevoerd cataloguswachtwoord dat per aanvraag lokaal wordt geverifieerd, en geeft bij succes een `303` naar de exacte goedgekeurde loopback-bestemming zonder het formulier door te sturen of een bestemmingssessie te verlenen.
Elk openbesluit door een lezer van de oplossing wordt vastgelegd in een naastgelegen journaal (tijd, actor, `catalog.open:<dienst>`, geslaagd/mislukt) dat nooit credentials of bestemmings-URL's bevat; een niet-beschikbaar of ongeldig journaal blokkeert het openen. Bestemmingen zijn beperkt tot `http://127.0.0.1:<poort>/` met gewone padsegmenten — geen hostnamen, gebruikersinformatie, query's, fragmenten of gecodeerde paden.

### Resource-inspectie en waarneming

Het inspecteren van gefilterde resource-lijsten en resource-details is opgeleverd in `resources.py` en de addon `mn-resources` ([#77](https://github.com/TOAOsanjay/Manage-Next/issues/77), waarnemingsadapters in [#115](https://github.com/TOAOsanjay/Manage-Next/issues/115)), getuigd door `tests/test_resources.py` en `tests/test_catalog_resources_family.py`.
Het blok leest een oplossingsgebonden fictieve inventaris (nooit een actief platform) en projecteert alleen expliciet goedgekeurde velden; alleen resource-ID's uit het oplossingsmanifest zijn zichtbaar, en een vreemd of onbekend ID krijgt dezelfde eerlijke `404`.

Vier verdere handelingen zijn opgeleverd in een goedgekeurde, geminimaliseerde vorm die bewust niet de vorm van de vastgelegde bron is:

- Het inspecteren van resource-meetwaarden is opgeleverd als goedgekeurde CPU- en geheugenpercentages (gehele getallen) via de waarnemingscategorie `metrics`; dat is het capaciteitsbeeld van deze groep. Ruwe meetreeksen worden niet teruggegeven.
- Het inspecteren van diagnostische logs is opgeleverd als goedgekeurde diagnostische **codes** (`probe_failed`, `capacity_low`, `dependency_unavailable`, `restart_observed`, `ready`), nooit als ruwe logs of vrije tekst.
- Het inspecteren van resource-relaties is opgeleverd als de `depends_on`-lijst binnen scope; vreemde ID's worden vóór weergave verwijderd.
- Het inspecteren van de netwerkbeleidsmatrix is opgeleverd als een inkomend/uitgaand `restricted`/`not_restricted`-overzicht, niet als volledige matrix of workloaddetail.

Opslaginspectie is deels opgeleverd: middelen van het type opslag verschijnen in de inventarislijst en het detail met hun type, levenscyclus en vastgelegde gezondheid, maar detail over opslaggebruik/-capaciteit is niet opgeleverd.
Elke waarneming draagt een expliciete status — afwezig, verouderd (ouder dan 300 seconden in het scenario, waarden verborgen), afgekapt (lijsten tot 20 middelen, relatie-/diagnostieklijsten tot drie verschillende waarden) of niet beschikbaar (een mislukte bron, zonder adapterfouten te onthullen).

De overige resource-inspectie- en resource-inventarishandelingen zijn niet opgeleverd; ze hebben een goedgekeurde waarnemingsconnector nodig en blijven gesplitst in [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155) (met [#115](https://github.com/TOAOsanjay/Manage-Next/issues/115) voor het adaptercontract): firewallbeleid en -scope, recente netwerkweigeringen en live streams, netwerkflow en workloadverkeer, gezondheid en kosten van de infrastructuurvloot, vergelijking van objectinventaris, identificatie van weesmappen, invalidatie van de opslagcache, configuratieregisters en -relaties, capaciteitsaanbevelingen, feature flags, de oplossingsgebonden operationele cockpit en de achtergrondtaken voor opslag-/configuratiesampling. Verschillende hiervan zijn machineproducent- of achtergrondhandelingen, geen menselijke leeshandelingen.

### Opslagtoegang en opslagbeleid

Het bladeren door objectmetadata, het autoriseren van kortstondige uploads en het inspecteren of beslissen van opslagcapaciteitsaanvragen zijn niet opgeleverd; alle vier blijven gesplitst in [#98](https://github.com/TOAOsanjay/Manage-Next/issues/98), wat een goedgekeurde, door de oplossing geconfigureerde opslagadapter en een capaciteitsbeleid vereist vóór activering. Het beslissen van een capaciteitsaanvraag is een domeinspecifieke bevoegdheid.
De tien content-opslagboekhoudhandelingen (inspecteren, aanvragen, roster, accountresolutie, reserveren, afwikkelen, vrijgeven, vrijgeven per scope, importeren en synchroniseren) zijn evenmin opgeleverd; ze blijven in [#98](https://github.com/TOAOsanjay/Manage-Next/issues/98) (reserveren/afwikkelen ook [#132](https://github.com/TOAOsanjay/Manage-Next/issues/132), vrijgeven per scope ook [#73](https://github.com/TOAOsanjay/Manage-Next/issues/73)), elk afgeschermd door een goedgekeurd privacy-, quota-, verwijder- of migratiebeleid.

### Capaciteitsbeleid en capaciteitsuitvoer

Het inspecteren van de capaciteitsstatus, het pauzeren of hervatten van automatisch beleid, het beheren van capaciteitsvensters en het beheren van capaciteitsvoorstellen zijn niet opgeleverd; alle vier blijven gesplitst in [#99](https://github.com/TOAOsanjay/Manage-Next/issues/99). De drie muterende handelingen zijn domeinspecifiek: ze oefenen echte infrastructuurbevoegdheid uit die hier niet is goedgekeurd.
De tien capaciteitsuitvoerhandelingen (plan, executor-gezondheid, vrijgeven, opnieuw toevoegen, data-groeien, data-krimpen, infrastructuurprofiel, verkeerprofiel, evacueren en plaatsing herstellen) zijn niet opgeleverd en zijn domeinspecifiek; ze blijven gesplitst in [#180](https://github.com/TOAOsanjay/Manage-Next/issues/180) (executor-gezondheid ook [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155)). Geen van deze mag worden geïmplementeerd of ingeschakeld zonder goedgekeurde infrastructuurbevoegdheid; deze afstemming legt ze vast, autoriseert ze niet.

## Afwegingen

- **Afgeschermde waarneming.** De resource-inspectie- en resource-inventarishandelingen voorbij de vier goedgekeurde waarnemingscategorieën zijn machine-/connectorleeshandelingen, afgeschermd door [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155). Een opgeleverde fictieve waarneming is nooit die connectorgoedkeuring.
- **Domeinspecifieke bevoegdheid.** Opslagcapaciteitsbesluiten ([#98](https://github.com/TOAOsanjay/Manage-Next/issues/98)), mutaties van capaciteitsbeleid ([#99](https://github.com/TOAOsanjay/Manage-Next/issues/99)) en alle capaciteitsuitvoer ([#180](https://github.com/TOAOsanjay/Manage-Next/issues/180)) wijzigen echte infrastructuur of verlenen middelen; ze zijn vastgelegd als domeinspecifiek en niet opgeleverd.
- **Verschil in opgeleverde vorm.** Diagnostische logs zijn opgeleverd als goedgekeurde codes, relaties als de afhankelijkheidslijst binnen scope, netwerkbeleid als een restricted-overzicht en meetwaarden als gehele percentages. Deze geminimaliseerde vormen zijn de goedgekeurde vorm; de ruwe bronvormen (logs, volledige topologie, beleidsmatrix, meetreeksen) zijn niet opgeleverd en mogen niet uit het blok worden gereconstrueerd.
- **Groepsoverschrijdende rijen.** Aggregatie van operationele gezondheid/bronbeschikbaarheid en de oplossingsgebonden cockpit horen bij [dienstoperaties](https://github.com/TOAOsanjay/Manage-Next/issues/41); vlootkosten horen bij de financiële groep; connectorgoedkeuring bij [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155). Ze zijn hier met hun eigenaren vastgelegd, niet afgestemd als delivery van deze groep.
- **Vervallen handelingen.** Geen enkele handeling in dienstencatalogus of middelen is vervallen door het [besluit in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) (die twee rijen zijn toegangscontrolerijen); niets hier heractiveert een vervallen handeling.
- **Verantwoordelijkheid.** Er bestaat geen gedateerd acceptatieregister waarin een benoemde diensteneigenaar verantwoordelijkheid aanvaardt voor enige handeling. Dat bewijs blijft open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); dit overzicht vervangt dat niet.

## Lokaal bewezen acceptatiepad

`tests/test_catalog_resources_family.py` doorloopt het voorbeeldacceptatiepad van de groep end-to-end met fictieve gegevens in twee onafhankelijke oplossingsconfiguraties (gescheiden mappen, scopes, identiteiten, rechten en bestemmingen; Alpha in het Engels, Beta in het Nederlands), waarbij de opgeleverde blokken worden hergebruikt zonder een tweede opslag, en **zonder enig bronaccount**:

- **Geconfigureerde dienst, capaciteit, opslag en overdracht.** Een lezer somt de middelen binnen scope op en ziet de geconfigureerde dienst en het opslagvolume; het dienstdetail draagt goedgekeurde capaciteit (CPU- en geheugenpercentages) en het opslagdetail draagt zijn levenscyclus. De catalogusindex toont de gemelde gezondheid van de geconfigureerde dienst uit dezelfde gedeelde waarnemingsbron. Een opener beoordeelt de exacte loopback-bestemming, autoriseert vervolgens de overdracht met een expliciete bevestiging en een opnieuw ingevoerd wachtwoord, en ontvangt een `303` naar de goedgekeurde bestemming. Een aparte auditidentiteit leest daarna het openjournaal en ziet precies één `catalog.open:<dienst>`-succesrecord — nooit het wachtwoord of de bestemmings-URL.
- **Weigeringsvarianten.** Elke verlening heeft zijn weigering: een groepsoverschrijdende identiteit en een ontbrekende identiteit worden op beide blokken geweigerd (`403`, en `401` bij de catalogusgateway), een gewone lezer krijgt geen openbediening en een `403` op de beoordelingspagina, en een auditrecht bereikt noch de catalogus noch de middelen.
- **Fail-closed.** Een ontbrekende gedeelde waarnemingsbron maakt de resource-inventaris niet beschikbaar (`503`, nooit leeg-als-gezond), terwijl de catalogus de dienst nog steeds somt met de gezondheid **Onbekend** — een afwezige waarneming is geen storing.

Uitvoeren vanaf de projectroot met Python 3; geen pakketinstallatie, netwerktoegang of virtuele machine nodig:

```sh
python3 -m unittest discover -s tests -p test_catalog_resources_family.py -v
# Rust-backend (dezelfde toets, beweringen ongewijzigd):
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_catalog_resources_family.py
```

De blokcontracten zelf zijn gedocumenteerd in [service-catalog.nl.md](service-catalog.nl.md) en [platform-resources.nl.md](platform-resources.nl.md); de Rust-addon-workspace en de harness-adapter in [rust-spike.nl.md](rust-spike.nl.md). Addon-isolatie (kill/update/partition/malformed-manifest) voor de groep wordt getuigd door `tests/test_addon_isolation.py`.

## Resterende delivery

De zelfstandig opleverbare handelingen blijven gesplitst in gekoppelde issues; dit overzicht bundelt ze niet:

- [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155): goedgekeurde operationele waarnemingsconnectors (de resource-inspectie- en resource-inventarisleeshandelingen voorbij de vier goedgekeurde categorieën).
- [#98](https://github.com/TOAOsanjay/Manage-Next/issues/98): oplossingsgebonden opslagtoegang en opslagcapaciteitsaanvragen, en content-opslagboekhouding (ook [#132](https://github.com/TOAOsanjay/Manage-Next/issues/132), [#73](https://github.com/TOAOsanjay/Manage-Next/issues/73)).
- [#99](https://github.com/TOAOsanjay/Manage-Next/issues/99): veilig bestuur van capaciteitsbeleid, -vensters en -voorstellen.
- [#180](https://github.com/TOAOsanjay/Manage-Next/issues/180): afgeschermde capaciteitswijzigingsuitvoer (domeinspecifieke infrastructuurbevoegdheid).

## Beperkingen

Dit is een statische afstemming van vastgelegde handelingen, geen tracering van elke handeling die bestaat; de inventaris is onvolledig en niet-vastgelegde handelingen kunnen resteren.
Opgeleverde capabilities zijn fictief en lokaal getest, geen uitgerold gedrag; er werd geen platform, bronaccount of bestemmingsdienst benaderd en niets verliet de machine.
Het openjournaal is niet bestendig tegen manipulatie.
De Rust-addons worden beoordeeld door de ongewijzigde Python-acceptatiesuite via de harness-adapter; de productiesessiegateway die de per-aanvraag lokale wachtwoordverifier in een gehoste cluster levert, is werk voor een latere fase.
Er is geen productie-toegang, echte identiteit of uitgave gebruikt, en dit overzicht stelt geen benoemd eigenaarschap of beleidsgoedkeuring in.
De geaggregeerde aantallen in [operation-inventory.nl.md](operation-inventory.nl.md) zijn ongewijzigd.
