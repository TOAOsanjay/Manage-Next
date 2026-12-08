# Beveiligingsbeleid, risico en audit

[English](security-family.md)

Dit verslag stemt de groep beveiligingsbeleid, risico en audit ([issue #23](https://github.com/TOAOsanjay/Manage-Next/issues/23)) af op de [handelingeninventaris](operation-inventory.nl.md), niet op een menu. Het koppelt elke vastgelegde handeling binnen scope aan een opgeleverde implementatie met lokaal bewijs of aan een gekoppelde opleverissue, en legt bestemmingen vast voor gedeelde, domeinspecifieke en vervallen handelingen. Alles hier is een fictieve oefening: er is geen live systeem, echt credential, klantgegeven of uitgave bij betrokken, en er wordt geen benoemde dienstverantwoordelijkheid toegekend.

## Vastgelegde scope

De privéwerkinventaris legt 34 handelingen vast onder de vijf uitvoeringsrollen van deze groep: auditblok (6), geheimenbeheer (10, waaronder twee certificaatbewaarhandelingen die worden gedeeld met de domeinlevenscyclus), noodtoegang (3), risicoregister (8) en beveiligingsgovernance (7). De afstemming per regel met de handelingidentifiers van de inventaris blijft privé; de tekst hieronder koppelt elke handeling publiek. Bestemmingen zijn voorlopige classificaties uit de inventaris, geen goedgekeurd operationeel eigenaarschap. "Opgeleverd" betekent een synthetische mogelijkheid met lokale tests, nooit goedgekeurd live gedrag.

### Auditblok

Het filteren en pagineren van auditgebeurtenissen, het uitklappen van gegroepeerde handelingdetails en het lezen van gefilterde overzichten met geschatte bronaantallen uit steekproeven zijn opgeleverd in `auditlog.py` ([#47](https://github.com/TOAOsanjay/Manage-Next/issues/47)), aangetoond door `tests/test_auditlog.py` en `tests/test_security_family.py`. Brondekking voor die drie leeshandelingen is opgeleverd als de geïsoleerde Rust-addon `audit-producers` (`rust/crates/addon-audit-producers`, [#127](https://github.com/TOAOsanjay/Manage-Next/issues/127)): hij verbindt goedgekeurde fictieve bronnen onder een benoemde auditeigenaar met contract- en besluitreferenties per bron, projecteert elke gebeurtenis naar exact `time`, `actor`, `action`, `outcome` plus een door de server toegekende `source`, onthult steekproefschattingen en bewaargrenzen per bron bij het verbinden, en beantwoordt een onbeschikbare bron met `503` in plaats van een gedeeltelijke lijst. Hij heeft geen Python-module, laat `auditlog.py` ongewijzigd en wordt aangetoond door `tests/test_audit_producers.py` plus een eigen `cargo test`-suite. Het bevestigen en exporteren van een gefilterde selectie is niet opgeleverd en blijft gesplitst in [#46](https://github.com/TOAOsanjay/Manage-Next/issues/46). Het voorbeeld tonen of laten vervallen van geselecteerde machinegebeurtenissen na archivering, en het laten vervallen van daarvoor in aanmerking komende auditregistraties onder goedgekeurd beleid, zijn niet opgeleverd en blijven gesplitst in [#50](https://github.com/TOAOsanjay/Manage-Next/issues/50).

### Geheimenbeheer

Het inspecteren van afgeschermde geheimmetadata, het aanmaken van een geheim, het roteren van een geheim, het intrekken van een versie en het melden van compromittering zijn niet opgeleverd; zij blijven gesplitst in [#55](https://github.com/TOAOsanjay/Manage-Next/issues/55). Het importeren van een bestaand geheim in een goedgekeurde opslag vereist daarnaast een migratiebevoegdheid die niet is goedgekeurd; dit blijft in #55 met die expliciete voorwaarde. Het rapporteren van gezondheidsmetadata over geheimenbeheer en het indienen van een afgebakende machine-inventaris van geheimen vereisen goedgekeurde machine-identiteiten en blijven in #55; de gezondheidswaarneming vereist ook de koppelgoedkeuring in [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155). Het aanmaken van een accountsleutel voor een certificaatprovider wanneer die ontbreekt en het opslaan van een gevalideerd certificaat met sleutel splitsen hun bewaarcontract (#55) van het domeinlevenscyclusproces ([#90](https://github.com/TOAOsanjay/Manage-Next/issues/90)); geen van beide is opgeleverd.

### Noodtoegang

Het inspecteren van noodtoegang en de verzegelde staat, het aanvragen van tijdelijke noodtoegang en het herstellen van een verzegelde dienst zijn niet opgeleverd; zij blijven gesplitst in [#56](https://github.com/TOAOsanjay/Manage-Next/issues/56), dat vóór activering goedgekeurd eigenaarschap van maatregelen en herstelbeleid vereist.

### Risicoregister

Het inspecteren van het register en risicodetails, het aanmaken van een risico, het wijzigen van details, het koppelen en ontkoppelen van bewijsreferenties, het herbeoordelen met een herbeoordelingsdatum en het vastleggen van tijdelijke acceptatie zijn opgeleverd in `risks.py` ([#91](https://github.com/TOAOsanjay/Manage-Next/issues/91)), aangetoond door `tests/test_risks.py` en `tests/test_security_family.py`. Koppelingen zijn begrensde bewijsreferenties naar geconfigureerde bronnen binnen de oplossing; het leveranciersregister (`suppliers.py`) traceert leverancier-naar-risicoreferenties. Formele herbeoordelings- en acceptatiebevoegdheid blijft bij [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); het register legt een door de beheerder opgegeven besluitkenmerk vast, nooit de goedkeuring zelf. Het sluiten of heropenen van een risico viel niet binnen de opgeleverde scope van #91; deze afstemming vond dat hiaat en splitste het in [#206](https://github.com/TOAOsanjay/Manage-Next/issues/206).

### Beveiligingsgovernance

Het inspecteren van disclosurebeleid en bewaarbewijs, het bijwerken van het gewenste beleid, het starten van ontvangerverificatie, het ontsleutelen van een geautoriseerd beschermd rapport, het vernieuwen van een geverifieerd publiek artifact en het lezen van een ondertekend publiek artifact zijn opgeleverd in `disclosure.py` ([#112](https://github.com/TOAOsanjay/Manage-Next/issues/112)), aangetoond door `tests/test_disclosure.py`; hetzelfde acceptatiebestand beoordeelt ook de Rust-addon `rust/crates/addon-disclosure` via de harness-adapter (`MN_BACKEND=rust`). Opslag van een gewenst beleid publiceert niets en verifieert geen bewaring; activering van de bewaring vereist de getypte bevestiging en verse wachtzin van de maatregeleigenaar, en de goedkeuring van bewaring en publicatie zelf blijft een domeinspecifieke stap. Het inspecteren van de beveiligingspositie en bevindingen hoort bij de groep beveiligingsgovernance ([#42](https://github.com/TOAOsanjay/Manage-Next/issues/42)), niet bij de oplevering van deze groep.

## Bestemmingen

- **Gedeelde handelingen.** De twee certificaatbewaarhandelingen splitsen hun bewaarcontract (#55) van het domeinlevenscyclusproces (#90); geen van beide issues dupliceert het werk van de andere. Rapportage van gezondheidsmetadata over geheimen vereist ook de goedkeuring van waarnemingskoppelingen in #155.
- **Domeinspecifieke goedkeuringsstappen.** Migratiebevoegdheid voor geheimenimport (#55), eigenaarschap van noodmaatregelen en herstelbeleid (#56), goedkeuring van bewaring en publicatie van kwetsbaarheidsmeldingen (#112), auditbewaarbeleid met juridische bewaarplichten (#50), risicosluitingsbeleid (#206) en formele risicoacceptatiebevoegdheid (#41, #42) zijn goedkeuringsstappen buiten de synthetische blokken. Een opgeleverde synthetische mogelijkheid is nooit die goedkeuring.
- **Aangrenzende handelingen elders in beheer.** Inspectie van beveiligingspositie en bevindingen hoort bij #42. Het verwijderen van verlopen auditbronmetadata is auditverwant maar eigendom van de gegevenslevenscyclusgroep ([#114](https://github.com/TOAOsanjay/Manage-Next/issues/114)). Het lezen van openbaar beleid en toegankelijkheidsverklaringen hoort bij [#141](https://github.com/TOAOsanjay/Manage-Next/issues/141). De overige bewaarhandelingen (analytics, communicatie, financiën, persoonlijke exports, apparaatbeperkingen, feedback) horen bij hun eigen groepen (#114, [#51](https://github.com/TOAOsanjay/Manage-Next/issues/51), [#65](https://github.com/TOAOsanjay/Manage-Next/issues/65), [#102](https://github.com/TOAOsanjay/Manage-Next/issues/102)) en worden hier niet afgestemd.
- **Vervallen handelingen.** Het openen van een afgebakende operatorcontext en het betreden van een gedelegeerde gebruikerscontext zijn vervallen door het [besluit in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) en mogen nooit worden geïmplementeerd of geactiveerd; het minstprivilegebewijs van deze groep bevat geen impersonatie. De voorstellen om verouderde aanmeldingen te laten vervallen in [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130) zijn voorstellen, geen goedgekeurde vervallingen.
- **Verantwoordelijkheid.** Er bestaat geen gedateerde aanvaardingsregistratie waarin een benoemde dienstverantwoordelijke verantwoordelijkheid aanvaardt voor enige handeling. Dat bewijs blijft open in #41 en #42; dit verslag vervangt het niet.

## Acceptatiepad lokaal bewezen

`tests/test_security_family.py` doorloopt het acceptatiepad van de groep end-to-end met fictieve identiteiten in twee onafhankelijke oplossingsconfiguraties (gescheiden mappen, scopes en rechtenlijsten), met hergebruik van de opgeleverde blokken zonder tweede beleidsengine:

- **Minste privilege.** Exacte-naamsrechten op beide lagen: een auditlezer leest, een niet-vermelde identiteit krijgt `403` (en `401` zonder aanmelding), een lege `readers`-lijst geeft niemand toegang, en een vermelde lezer kan alleen `GET` gebruiken. In het register is een lezer geen bewerker of acceptant; een leesrecht in de ene oplossing geeft niets in de andere, en een workshopidentiteit wordt geweigerd op de library-app en -CLI.
- **Afscherming van geheimen.** Acceptatiewachtzinnen worden alleen als gezouten scrypt-verifiëerders opgeslagen en verschijnen in geen logboek, CLI-uitvoer, terminaltranscript, auditpagina of API-antwoord. De audit-API projecteert exact `time`, `actor`, `action` en `outcome`, nooit de scope-, risico- of besluitgegevens van het logboek. Bewijs-URL's met ingebedde credentials worden als niet-beschikbaar geweigerd en nooit getoond.
- **Auditinzage.** Het risicologboek wordt als momentopname door de auditviewer geserveerd: risicobesluiten verschijnen als gebeurtenissen met hun actor, filterbaar op uitkomst, groepeerbaar per handeling en geteld over de hele selectie. Het filter voor mislukte pogingen blijft binnen de eigen momentopname van elke oplossing.
- **Brondekking.** De auditbronnen-addon verbindt onafhankelijke fictieve bronnen in één begrensde weergave: een niet-vermelde identiteit krijgt `403`, vreemde brongegevens verschijnen nooit op de pagina of in de API, elke rij draagt haar door de server toegekende bron, schattingen per bron blijven gescheiden, uitsluitingen door de bewaargrens worden onthuld, een vreemde of verouderde groepssleutel geeft `409`/`404` en een onbeschikbare bron geeft `503`, in beide talen. Activering vereist de benoemde auditeigenaar en de contract- en besluitreferenties per bron; zonder deze gegevens weigert de starter de configuratie vóór elke wachtwoordvraag.
- **Verse authenticatie en taalpariteit.** Acceptatie vereist het getypte bevestigingswoord en de wachtzin in een echte terminal, in het Engels (`ACCEPT`) en Nederlands (`ACCEPTEREN`); een verkeerde wachtzin of een ontbrekende terminal laat het logboek ongewijzigd. Weigeringen, overzichten en paginalabels worden in beide talen geassertieerd.

Draai vanaf de projectroot met Python 3; er is geen pakketinstallatie of netwerktoegang nodig. De bronnenacceptatie heeft daarnaast de lokale Rust-addon-build nodig die in het opdrachtblok staat:

```sh
python3 -m unittest discover -s tests -p test_security_family.py -v
python3 -m unittest discover -s tests -p test_auditlog.py -v
python3 -m unittest discover -s tests -p test_risks.py -v
( cd rust && cargo build -p addon-audit-producers && cargo test -p addon-audit-producers )
python3 -m unittest discover -s tests -p test_audit_producers.py -v
python3 -m unittest discover -s tests -p test_disclosure.py -v
```

De disclosure-suite draait ook tegen de Rust-backend na `(cd rust && cargo build --workspace)`:

```sh
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_disclosure.py -v
```

De blokcontracten zelf staan in [audit-log.nl.md](audit-log.nl.md), [risk-register.nl.md](risk-register.nl.md) en [vulnerability-disclosure.nl.md](vulnerability-disclosure.nl.md).

## Resterende oplevering

De zelfstandig opleverbare handelingen blijven gesplitst in gekoppelde issues; dit verslag bundelt ze niet:

- [#46](https://github.com/TOAOsanjay/Manage-Next/issues/46): begrensde auditexports met bevestiging, verse authenticatie en afscherming.
- [#50](https://github.com/TOAOsanjay/Manage-Next/issues/50): configureerbare auditbewaring met bewaarplichten, voorbeeld en geverifieerd archief.
- [#55](https://github.com/TOAOsanjay/Manage-Next/issues/55): geheimmetadata en levenscyclus zonder waarden bloot te stellen.
- [#56](https://github.com/TOAOsanjay/Manage-Next/issues/56): beheerste noodtoegang en herstel van een verzegelde dienst.
- [#206](https://github.com/TOAOsanjay/Manage-Next/issues/206): sluiting en heropening van risico's, door deze afstemming als ontbrekend gevonden.

## Grenzen

Dit is een statische afstemming van vastgelegde handelingen, geen onderzoek naar elke handeling die bestaat; de inventaris is onvolledig en niet-vastgelegde handelingen kunnen overblijven. Opgeleverde mogelijkheden zijn synthetisch en lokaal getest, geen uitgerolde werking. Het risicologboek is niet manipulatiebestendig. De revisie van de bronnen-addon maakt brongegevenswijzigingen zichtbaar maar is geen manipulatiebestendige opslag; de bewaargrens komt uit het goedgekeurde broncontract en is niet het bewaarbeleid van #50. Er is geen productietoegang, echte identiteit, geheime waarde of uitgave gebruikt, en dit verslag vestigt geen benoemd eigenaarschap of beleidsgoedkeuring. De totalen in [operation-inventory.nl.md](operation-inventory.nl.md) zijn ongewijzigd.
