# Groep rapportage en analyse

[English](reporting-family.md)

Dit verslag stemt de groep rapportage en analyse ([issue #20](https://github.com/TOAOsanjay/Manage-Next/issues/20)) af op de [handelingeninventaris](operation-inventory.nl.md), niet op een menu, met de adapterverbindingshandelingen ([issue #128](https://github.com/TOAOsanjay/Manage-Next/issues/128)) als afstemmingsronde.
Het koppelt elke vastgelegde handeling binnen scope aan een opgeleverde implementatie met lokaal bewijs of aan een gekoppelde opleverissue, en legt bestemmingen vast voor handelingen van andere groepen, domeinspecifieke en niet-goedgekeurde handelingen.
Alles hier is een fictieve oefening: er is geen live bron, echte ontvanger, echte persoonsgegevens, externe verzending, productietoegang of uitgave bij betrokken en er wordt geen benoemde verantwoordelijkheid van een diensteigenaar toegekend.

## Vastgelegde scope

De privéwerkinventaris legt 5 handelingen vast onder de twee uitvoeringsrollen van deze groep: periodieke operationele rapportage (3) en begrensde geaggregeerde analyse (2).
Alle vijf dragen de bestemmingsklasse *voorgesteld* en een vastgelegde bewijskloof; geen enkele is buiten gebruik gesteld.
Vier andere vastgelegde handelingen linken naar de open opleverissue van deze groep [#128](https://github.com/TOAOsanjay/Manage-Next/issues/128) maar vallen onder rollen van andere groepen; ze staan bij de bestemmingen in plaats van als levering van deze groep te zijn afgestemd.
De afstemming per regel met de handelingsidentificaties uit de inventaris blijft privé; de proza hieronder koppelt elke handeling openbaar.
Bestemmingen zijn voorlopige classificaties uit de inventaris, geen goedgekeurd operationeel eigenaarschap.
"Opgeleverd" betekent een synthetische functie met lokale tests, nooit goedgekeurd live gedrag.
De opleverissues van deze groep zijn het periodieke operationele rapport ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)), begrensde geaggregeerde analyse ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111)), doelgroep- en bezoekanalyse ([#154](https://github.com/TOAOsanjay/Manage-Next/issues/154)) en de rapportage-/bezorgadapterverbinding ([#128](https://github.com/TOAOsanjay/Manage-Next/issues/128)).

## Periodieke operationele rapporten uit goedgekeurde bronnen

Het reproduceren van de laatst volledig afgesloten UTC-periode uit fictieve handelingenregistraties, het benoemen van de berekeningsbron, het tellen van totalen en mislukkingen alleen bij volledige gevalideerde dekking, het onderscheiden van een bekende nul van ontbrekende, onvolledige of mislukte gegevens, het binden van geplande runs aan exacte periodegrenzen zodat een grensrun niet stilzwijgend herhaalt, en het weigeren van een onafgemaakte periode zijn opgeleverd in `reports.py` op het broncontract in `reporting.py` ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)), aangetoond door `tests/test_reports.py` en `tests/test_reporting_family.py` in twee onafhankelijke oplossingen (Workshop dagelijks, Library wekelijks).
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
De grens is dus vastgelegd; de adapterverbinding die hem tegen een live bron zou beproeven blijft open in [#128](https://github.com/TOAOsanjay/Manage-Next/issues/128).

## Begrensde analyse over handelingenrecords

Het bekijken van de laatst afgesloten periode per gekozen UTC-datum, en van de dagtrend daarbinnen, is opgeleverd in `analytics.py` op hetzelfde broncontract ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111)), aangetoond door `tests/test_analytics.py` en `tests/test_reporting_family.py`.
Autorisatie gaat vooraf aan aggregatie: een vreemde of ontbrekende identiteit wordt geweigerd met `403` voordat een export of totalenbron wordt geopend, een niet-`GET` krijgt `405` met `Allow: GET`, en onbekende of herhaalde selectieparameters, een afgedwongen drempel en een toekomstige datum zijn `400`.
De openbaarmakingsregel is de privacykern van de groep: een positief dagelijks aantal geslaagde of mislukte handelingen onder het ingestelde minimum verbergt beide cellen voor die dag **en** de periodetotalen, zodat noch de kleine cel noch haar complement uit de opmaak kan worden herleid.
Drempels zijn expliciet per oplossing, er is geen standaard, en een ontbrekende, booleaanse, nul- of tekendrempel wordt bij configuratie geweigerd in plaats van afgedwongen.
Lezers kunnen geen drempels wijzigen, overlappende vensters kiezen of individuele records opvragen.
Ontbrekende, deels dekkende en ongeldige exports zijn benoemde statussen zonder tellingen — `503` voor ontbrekend en mislukt, nooit een lege pagina en nooit een nul.

## Begrensde doelgroep- en bezoekanalyse

Het bekijken van unieke personen in de doelgroep en externe bezoeken is opgeleverd in `analytics.py` met `audience_analytics.py` ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111), [#154](https://github.com/TOAOsanjay/Manage-Next/issues/154)), aangetoond door dezelfde tests.
Beide metrics komen uit afzonderlijke oplossingslokale fictieve exports, elk gebonden aan de eigen naam van de oplossing als scope en aan de eigen metricnaam, en elk los geteld van de trend van handelingenrecords: iemand kan vaker dan één keer op bezoek komen, dus de bezoekexport draagt ook een aantal unieke bijdragers en herhaalde bezoeken kunnen een kleine groep niet boven de drempel tillen.
Een vreemde scope, een verkeerde metric, een verkeerd periode-einde, een ontbrekend of extra veld, een booleaans aantal, een inconsistent paar aantal/bijdragers, een onleesbaar bestand of een pad dat buiten de oplossing uitkomt is een benoemde fout — nooit gegevens en nooit nul.
Een periode die de export niet draagt is *onvolledig*, onderscheiden van *mislukt*.
De bewaartermijn wordt gemeten vanaf de huidige UTC-datum in plaats van de gekozen datum, en een verlopen periode leest helemaal geen bron.
Het falen van één metric verbergt de andere nooit, en een volledige nul publiceert als `0`.
De drempels en bewaartermijnen in de voorbeelden zijn alleen synthetische testwaarden, nooit productiestandaarden.

## Rust-pariteitsport (implementatiebewijs van deze afstemming)

Beide helften van de groep zijn naar Rust geport als geïsoleerde addons op de stabiele kern, één binary per addon zodat een update of crash in de ene de andere en de kern nooit raakt:

- **`addon-reports`** (`rust/crates/addon-reports/`, binary `mn-reports`) draagt het periodieke rapport en de bezorgadapter: pure getypte kern (strenge datum- en dekkingsvalidatie, begrensde oplossingspaden, veilig falende bronlezingen) plus de CLI- en Unix-socket-bezorgadapters, minimaal bevoorrecht en synchroon — geen HTTP-oppervlak, geen asynchrone runtime, geen netwerkstack.
- **`addon-analytics`** (`rust/crates/addon-analytics/`, binary `mn-analytics`) draagt de begrensde analysepagina: pure getypte kernen voor het broncontract, het vrijgavebeleid van totalen en de request-/renderpijplijn — geen bestandssysteem, geen klok, geen sockets — plus de parity-launcher en de hosted adapter die de kern start.

De onveranderde rechter slaagt met beide. `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reports.py` draait `tests/test_reports.py` **ongewijzigd** via de additieve harness-commandomap (`CLI_BLOCKS`), en `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_analytics.py` draait `tests/test_analytics.py` **ongewijzigd** tegen een gestarte hosted `mn-analytics` die de harness aanstuurt zoals de kern dat zou doen: host-token per spawn, client-identiteitsheaders verwijderd, gateway-identiteit geïnjecteerd, en een afwezige identiteit blijft afwezig zodat de eigen `403` van het blok is wat de rechter ziet.
`cargo test` dekt beide pure kernen (periodeberekening, validatie, begrenzing, het bezorg-draadformaat, het vrijgavebeleid van totalen, afscherming van kleine groepen, manifesten), en `rust/crates/addon-analytics/tests/parity.rs` vergelijkt 77 vastgelegde fixtures gegenereerd door de echte Python-`analytics.create_app` — status, content type en exacte body-bytes.
De gedeelde kern veranderde alleen additief: een benoemde-cataloguslader en een samenvoeging van blokcatalogi, een gegeneraliseerde oplossingsconfiguratielader, een streng kalenderdatumprimitief, een gedeelde paginalink-grammatica en een geëxporteerde pad-resolutiehelper in `mn-core`, plus een gedeelde launchersteiger en een optionele-identiteit-hosted-authenticator in `mn-addon`.
Dit is een pariteitsport, geen cutover: `reports.py` en `analytics.py` blijven de standaardbackend tot de cutoverpoorten uit het ontwerp zijn gehaald.

## Bestemmingen

- **Niet opgeleverd, door deze afstemming afgesplitst.** Automatisch inhalen van gemiste rapportagegrenzen is vastgelegd in [#235](https://github.com/TOAOsanjay/Manage-Next/issues/235): het opgeleverde commando herhaalt één genoemde periode met `--as-of` en haalt nooit uit zichzelf in, zodat een planner die meerdere grenzen miste één rapport oplevert en niets vastlegt wat is overgeslagen. Het laten vervallen van fictieve totalenbronnen voorbij de bewaartermijn is vastgelegd in [#236](https://github.com/TOAOsanjay/Manage-Next/issues/236): het opgeleverde bewaarvenster is een leesgrens, geen verwijdering, en verwijdering inschakelen vereist eerst een goedgekeurd bewaartermijnbeleid.
- **Goedkeuringsgebonden automatiek en openbaarmakingsbeleid.** Live bronnen en live bezorging zijn domeinspecifiek en niet-goedgekeurd; bezorging blijft uitgeschakeld tot expliciete goedkeuring en configuratie, en geen enkele externe provider wordt geautoriseerd door iets in dit verslag. De blokken dwingen een ingestelde minimale groepsgrootte en bewaarvenster af, maar wie die drempel goedkeurde, voor welke telleenheid en wanneer, is een domeinbeleidsbeslissing: er bestaat geen goedkeuringsrecord en het koppelen van die maatregel aan een benoemde eigenaar en het bewijs is [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42).
- **Regels van andere groepen.** Vier vastgelegde handelingen linken naar [#128](https://github.com/TOAOsanjay/Manage-Next/issues/128) maar horen bij rollen van andere groepen: het bekijken van participatiestatistieken en de participatie-telemetriegrens (die laatste ook [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138)), en bemonstering van serviceniveaus en van de diensttijdlijn (beide ook [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41)). Handelingen waarvan de exports een rapport voeden (auditgebeurtenissen, catalogushandelingen, incident- en signaalrecords) worden afgestemd in hun eigen groepsverslagen; deze groep gebruikt alleen het gepubliceerde exportcontract.
- **Aangrenzende rapportage die niet van deze groep is.** Financiële en fiscale rapportage, het sluiten van ledgerperioden en begrensde financiële exports horen bij de [financegroep](finance-family.nl.md); het exporteren van auditgebeurtenissen hoort bij [#46](https://github.com/TOAOsanjay/Manage-Next/issues/46); back-up- en herstelrapportage hoort bij eigen blokken; governance-aggregatie over oplossingen heen is de latere governance-laag van het ontwerp onder [#36](https://github.com/TOAOsanjay/Manage-Next/issues/36). Geen van alle is hier opgeleverd.
- **Externe berichtenadapters.** Niet-goedgekeurd; bijgehouden onder de communicatiegroep ([#81](https://github.com/TOAOsanjay/Manage-Next/issues/81), [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165)).
- **Persoonlijke checkliststatus.** Grens hierboven vastgelegd; implementatie blijft bij de meldingeninbox ([#101](https://github.com/TOAOsanjay/Manage-Next/issues/101)) onder het groepsverslag monitoring.
- **Buiten gebruik gestelde handelingen.** De twee handelingen die door het [besluit in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) buiten gebruik zijn gesteld horen bij gedelegeerde toegang, niet bij deze groep; geen enkele rapportage- of analysehandeling is buiten gebruik gesteld en niets hier heractiveert een buiten gebruik gestelde handeling.
- **Verantwoording.** Er bestaat geen gedateerd acceptatierecord waarin een benoemde diensteigenaar verantwoording aanvaardt voor enige handeling in deze groep. Dat bewijs blijft open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); dit verslag vervangt het niet.

## Lokaal bewezen acceptatiepad

`tests/test_reporting_family.py` doorloopt het acceptatiepad van de groep end-to-end met fictieve gegevens in twee onafhankelijke tijdelijke oplossingen — Workshop Floor in het Engels op een drieluikse kalender met een drempel van drie, en Stadsbibliotheek in het Nederlands op een zevendaagse kalender met een drempel van vijf. Niets wordt tussen beide gedeeld: gescheiden mappen, namen, scopes, leesrechten, exports, totalenbronnen, drempels en bewaarvensters.

- **Een rapport gereproduceerd uit fictieve gegevens.** Het commando print de periodegrenzen afgeleid van het eigen anker van de oplossing, noemt de export waaruit het berekende en rapporteert 13 handelingen waarvan 3 mislukt; de analysepagina voor dezelfde periode rapporteert dezelfde totalen en dezelfde dagrijen, in de taal van de pagina. Een bekende nul blijft een nul en een dag zonder records publiceert als `0`.
- **Onafhankelijke schema's.** Een oplossing op een drieluikse kalender slaat de dag vóór haar grens over en rapporteert op de grens; een zevendaagse oplossing slaat over en rapporteert op haar eigen data. Een overslag is exit `0` op stdout; geen afgesloten periode is exit `2` op stderr.
- **Veilig falende tweelingen.** Gedeeltelijke dekking, een ontbrekende export, een onleesbare export en een record buiten de verklaarde dekking leveren elk een benoemde status en geen tellingen, in beide blokken en beide talen.
- **Een kleine groep blijft onherleidbaar.** Vijf verschillende verdelingen van geslaagd/mislukt die elk één niet-nul telling onder de drempel houden renderen byte-identieke pagina's, met de cellen van die dag en de periodetotalen afgeschermd; de hogere drempel van de tweede oplossing schermt vier mislukkingen af en publiceert vijf.
- **Begrensde totalen.** Een totalenexport met een vreemde scope is een bronfout, een verlopen bewaarvenster leest niets en zegt dat tweemaal op de pagina, en het falen van één metric laat de andere zichtbaar.
- **Weigeringstweelingen.** Een vreemde identiteit en helemaal geen identiteit worden beide geweigerd met `403` voordat een bron wordt geopend, een vervalste client-identiteitsheader wordt nooit de identiteit, en het rapportcommando weigert het echte lokale account wanneer de leesrechtentoekenning iemand anders noemt — zonder iets te renderen of te bezorgen.
- **Bezorging als opt-in.** Zonder ingestelde socket meldt `--deliver` uitgeschakeld en faalt de run; met een socket maar zonder vlag is het een voorbeeldweergave die niets verstuurt; met beide wordt één rapport bevestigd en wordt de payload veld voor veld getoetst; een weigering laat de run falen; en een socket die buiten de oplossing is gekoppeld wordt nooit benaderd.
- **Taalpariteit.** Beide talen dragen dezelfde feiten en de taalwissel behoudt de gekozen datum.

Voer uit vanuit de projectroot; er is geen pakketinstallatie, netwerktoegang of virtuele machine nodig:

```sh
(cd rust && cargo build && cargo test --workspace)
python3 -m unittest discover -s tests -p test_reporting_family.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reporting_family.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reports.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_analytics.py -v
```

De blokcontracten zelf staan in [operationele rapporten en trends](operational-reports.nl.md).

## Resterende levering

De zelfstandig op te leveren handelingen blijven gesplitst in gekoppelde issues; dit verslag bundelt ze niet:

- [#128](https://github.com/TOAOsanjay/Manage-Next/issues/128): goedgekeurde rapportagebronnen, een optionele berichtenadapter en de afhandeling van dubbele verzendingen tegen een live grens.
- [#235](https://github.com/TOAOsanjay/Manage-Next/issues/235): begrensd automatisch inhalen van gemiste rapportageperioden, door deze afstemming als ontbrekend gevonden.
- [#236](https://github.com/TOAOsanjay/Manage-Next/issues/236): bewaartermijn afgedwongen door laten vervallen in plaats van door een leesgrens, door deze afstemming als ontbrekend gevonden.

## Grenzen

Dit is een statische afstemming van vastgelegde handelingen, geen spoor van elke handeling die bestaat; de inventaris is onvolledig en er kunnen niet-vastgelegde handelingen zijn.
Opgeleverde functies zijn synthetisch en lokaal getest, geen uitgerold gedrag: er werd geen analysedienst benaderd, er verliet geen rapport de machine behalve naar een tijdelijke lokale testsocket, en er werd nergens een totalenexport verzameld.
Het bewaarvenster beperkt het lezen; het verwijdert niets.
Het rapportcommando houdt geen bezorggeschiedenis bij, zodat een ontvanger niet kan bewijzen wat wanneer werd verstuurd, en een ontbrekende bevestiging bewijst niet dat het rapport niet aankwam.
Statische inspectie en lokale tests bewijzen geen uitgerold gedrag, geen rechten en geen herstel.
Er is geen echte ontvanger, contactadres, externe verzending, productietoegang of uitgave bij betrokken, en dit verslag stelt geen benoemd eigenaarschap of beleidsgoedkeuring vast.
Een gesloten opleverissue blijft een link naar een opgeleverde synthetische functie, nooit acceptatie of goedgekeurd live gedrag.
De geaggregeerde aantallen in [operation-inventory.nl.md](operation-inventory.nl.md) zijn ongewijzigd.
