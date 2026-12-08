# Groep rapportage en analyse

[English](reporting-family.md)

Dit verslag stemt de groep rapportage en analyse ([issue #20](https://github.com/TOAOsanjay/Manage-Next/issues/20)) af op de [handelingeninventaris](operation-inventory.nl.md), niet op een menu, met de adapterverbindingshandelingen ([issue #128](https://github.com/TOAOsanjay/Manage-Next/issues/128)) als afstemmingsronde. Het koppelt elke vastgelegde handeling binnen scope aan een opgeleverde implementatie met lokaal bewijs of aan een gekoppelde opleverissue, en legt bestemmingen vast voor handelingen van andere groepen, domeinspecifieke en niet-goedgekeurde handelingen. Alles hier is een fictieve oefening: er is geen live bron, echte ontvanger, externe verzending, productietoegang of uitgave bij betrokken en er wordt geen benoemde verantwoordelijkheid van een service-eigenaar toegekend.

## Vastgelegde scope

De afstemming per regel met de handelingsidentificaties uit de inventaris blijft privé; de proza hieronder koppelt elke handeling openbaar. Bestemmingen zijn voorlopige classificaties uit de inventaris, geen goedgekeurd operationeel eigenaarschap. "Opgeleverd" betekent een synthetische functie met lokale tests, nooit goedgekeurd live gedrag. De vier opleverissues van deze groep zijn het periodieke operationele rapport ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)), begrensde geaggregeerde analyse ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111)), doelgroep- en bezoekanalyse ([#154](https://github.com/TOAOsanjay/Manage-Next/issues/154)) en de rapportage-/bezorgadapterverbinding ([#128](https://github.com/TOAOsanjay/Manage-Next/issues/128)).

## Periodieke operationele rapporten uit goedgekeurde bronnen

Het reproduceren van de laatst volledig afgesloten UTC-periode uit fictieve handelingenregistraties, het benoemen van de berekeningsbron, het tellen van totalen en mislukkingen alleen bij volledige gevalideerde dekking, het onderscheiden van een bekende nul van ontbrekende, onvolledige of mislukte gegevens, het binden van geplande runs aan exacte periodegrenzen zodat een grensrun niet stilzwijgend herhaalt, en het weigeren van een onafgemaakte periode zijn opgeleverd in `reports.py` op het broncontract in `reporting.py` ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)), aangetoond door `tests/test_reports.py` in twee onafhankelijke oplossingen (Workshop dagelijks, Library wekelijks).
Een goedgekeurde bron is elk blok of operatorproces dat een volledige export — `coverage_start`, `coverage_end` en één record per handeling met UTC-`time` en `outcome` — publiceert als een apart oplossingslokaal JSON-bestand, gepubliceerd via atomische vervanging; het rapport valideert dubbele sleutels, dekkingsbegrenzing en de outcome-woordenschat vóór elke telling, en een ongeldig record laat de hele bron falen in plaats van te degraderen naar een nul.
Begrensde toegang wordt afgedwongen vóór rendering en vóór bezorging: het leesrecht komt overeen met het echte lokale besturingssysteemaccount, nooit een omgevingsvariabele of door de aanroeper opgegeven naam, en een geweigerde run rendert niets en neemt contact op met geen enkele ontvanger (`test_denial_does_not_render_or_deliver_and_env_cannot_grant_access`).
Live brondekking wordt niet bewezen door de synthetische exports en is niet opgeleverd; het blijft domeinspecifiek tot er een goedgekeurde connector bestaat voor het bronsysteem, in lijn met de connector-goedkeuringsbestemming die de monitoringgroep vastlegde.

## Optionele berichtenadapter: bezorgrouting en integriteit

Bezorging blijft uitgeschakeld tot expliciete goedkeuring en configuratie (`"delivery": null` is de meegeleverde standaard): een niet-geconfigureerde oplossing toont `Bezorging: uitgeschakeld` en neemt contact op met geen enkele ontvanger, en `--deliver` op een niet-geconfigureerde oplossing eindigt met een niet-nul code zonder te versturen.
Eenmaal geconfigureerd is routing beperkt tot een relatieve Unix-stream-socket binnen de oplossingsmap: absolute paden, `..`-traversal en symlink-ontsnappingen worden geweigerd, en een geweigerde route is een eerlijke `Bezorging: niet bevestigd`, nooit een stille drop (`test_delivery_cannot_follow_a_socket_outside_solution`).
Een verzending is één JSON-regel — versie, oplossingsnaam, exacte periodegrenzen, benoemde bron, bronstatus en de tellingen (of expliciete nullen) — en vereist de `OK`-bevestiging van de ontvanger binnen drie seconden; een `NO`, een timeout of een verbroken verbinding meldt een storing en eindigt met een niet-nul code (`test_only_opted_in_solution_contacts_local_receiver`).
Dubbele verzendingen worden lokaal getest: elke grensrun biedt het rapport opnieuw aan en elke verzending heeft zijn eigen verse bevestiging nodig, zodat een herhaalde run nooit als tweemaal bezorgd kan tellen zonder dat de ontvanger tweemaal instemt.
Opgeleverd in `messaging.py` samen met `reports.py` ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)); externe berichtenproviders (mail, chat, SMS) zijn deze adapter niet en blijven niet-goedgekeurd onder de providerissues van de communicatiegroep ([#81](https://github.com/TOAOsanjay/Manage-Next/issues/81), [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165)).

## Opslaggrens voor persoonlijke checkliststatus

De grens is als volgt vastgelegd: de periodieke-rapportconnector en zijn berichtenadapter leggen **helemaal geen persoonlijke status** vast. De rapportrun is een staatloos lezen van de export van de oplossing; de enige schrijfactie is de ene bevestigde JSON-regel die aan de socket van de ontvanger zelf wordt overhandigd.
Persoonlijke checklist-achtige status — per-account gelezen/ongelezen-markeringen op bezorgde berichten — leeft uitsluitend in het meldingeninboxblok (`notifications.py`, [#101](https://github.com/TOAOsanjay/Manage-Next/issues/101)), per oplossing vastgelegd als één snapshotbestand geschreven onder een mapvergrendeling met atomische vervanging, alleen benaderd via het door de gateway geauthenticeerde account en geïsoleerd tussen accounts en oplossingen; de lokale getuigen zijn `tests/test_notifications.py` en de cross-oplossing-weigeringsveeg in `tests/test_monitoring_family.py`, en de groepsafstemming is het [verslag monitoring en incidenten](monitoring-family.nl.md).
De rapportagegroep introduceert geen tweede persoonlijke opslag, geen per-gebruiker-rapportstatus en geen cross-oplossing-lezen van persoonlijke markeringen.

## Begrensde analyse (opgeleverde buren)

Interactieve geaggregeerde trends op hetzelfde broncontract, met autorisatie vóór aggregatie, benoemde bronnen, afgeschermde kleine groepen en de doelgroep-/bezoekadaptergrens zijn opgeleverd in `analytics.py` en `audience_analytics.py` ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111), [#154](https://github.com/TOAOsanjay/Manage-Next/issues/154)), aangetoond door `tests/test_analytics.py`; de drempels en retentie in de voorbeelden zijn alleen synthetische testwaarden, nooit productiestandaarden.

## Rust-pariteitsport (implementatiebewijs van deze afstemming)

Het rapportage- en bezorgadapterblok is geport naar Rust als de geïsoleerde crate `addon-reports` (`rust/crates/addon-reports/`, eigen binary `mn-reports`): pure getypte kern (strenge datum- en dekkingsvalidatie, begrensde oplossingspaden, veilig falende bronlezingen) plus de CLI- en Unix-socket-bezorgadapters, minimaal bevoorrecht en synchroon — geen HTTP-oppervlak, geen asynchrone runtime, geen netwerkstack.
De onveranderde rechter slaagt ermee: `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reports.py` draait `tests/test_reports.py` **ongewijzigd** via de additieve harness-commandomap (`CLI_BLOCKS`), en `cargo test` dekt de pure kern (periodeberekening, validatie, begrenzing, het bezorg-draadformaat en het manifest). De gedeelde kern veranderde alleen additief: een benoemde-cataloguslader en een geëxporteerde pad-resolutiehelper in `mn-core`.
Dit is een pariteitsport, geen cutover: `reports.py` blijft de standaardbackend tot de cutoverpoorten uit het ontwerp zijn gehaald.

## Bestemmingen

- Regels van andere groepen: handelingen waarvan de exports een rapport voeden (auditgebeurtenissen, catalogushandelingen, incident- en signaalrecords) worden afgestemd in hun eigen groepsverslagen; deze groep gebruikt alleen het gepubliceerde exportcontract.
- Live bronnen en live bezorging: domeinspecifiek en niet-goedgekeurd; bezorging blijft uitgeschakeld tot expliciete goedkeuring en configuratie, en geen enkele externe provider wordt geautoriseerd door iets in dit verslag.
- Externe berichtenadapters: niet-goedgekeurd; bijgehouden onder de communicatiegroep ([#81](https://github.com/TOAOsanjay/Manage-Next/issues/81), [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165)).
- Persoonlijke checkliststatus: grens hierboven vastgelegd; implementatie blijft bij de meldingeninbox ([#101](https://github.com/TOAOsanjay/Manage-Next/issues/101)) onder het groepsverslag monitoring.

## Grenzen

Dit is een statische afstemming van vastgelegde handelingen, geen spoor van elke handeling die bestaat; de inventaris is onvolledig en er kunnen niet-vastgelegde handelingen zijn. Opgeleverde functies zijn synthetisch en lokaal getest, geen uitgerold gedrag. Er is geen echte ontvanger, contactadres, externe verzending, productietoegang of uitgave bij betrokken. Een gesloten opleverissue blijft een link naar een opgeleverde synthetische functie, nooit acceptatie of goedgekeurd live gedrag. Dit verslag stelt geen benoemd eigenaarschap of beleidsgoedkeuring vast. De geaggregeerde aantallen in [operation-inventory.nl.md](operation-inventory.nl.md) zijn ongewijzigd.
