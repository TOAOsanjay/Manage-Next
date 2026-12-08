# Groep ondersteuning en kennis

[English](support-family.md)

Dit verslag stemt de groep ondersteuning en kennis ([issue #19](https://github.com/TOAOsanjay/Manage-Next/issues/19)) af op de [handelingeninventaris](operation-inventory.nl.md), niet op een menu. Het koppelt elke vastgelegde handeling binnen scope aan een opgeleverde implementatie met lokaal bewijs of aan een gekoppelde opleverissue, en legt bestemmingen vast voor gedeelde, domeinspecifieke en vervallen handelingen. Alles hier is een fictieve oefening: er is geen echte zaak, verzoeker, productieomgeving of uitgave bij betrokken en er wordt geen benoemde verantwoordelijkheid van een diensteigenaar toegekend.

## Vastgelegde scope

De privéwerkinventaris legt 39 handelingen vast onder de drie opleverrollen van deze groep: de ondersteuningszaakworkflow (23), het ondersteuningskennisblok (6) en de feedbackworkflow (10). Twee andere vastgelegde handelingen die aan de opleverissues van deze groep zijn gekoppeld, zijn eigendom van andere rollen en staan bij de bestemmingen. De afstemming per regel met de handelingsidentificaties uit de inventaris blijft privé; de tekst hieronder koppelt elke handeling publiek. Bestemmingen zijn voorlopige classificaties uit de inventaris, geen goedgekeurd operationeel eigenaarschap. "Opgeleverd" betekent een fictieve capaciteit met lokale tests, nooit goedgekeurd livegedrag.

### Ondersteuningszaakworkflow

Het bekijken en filteren van de zaakwachtrij waarbij gevoelige inhoud uit de lijstweergave blijft, het bekijken van zaakdetails met berichten, koppelingen en geschiedenis, het aanmaken van een zaak met CSRF- en revisiekoppeling, het wijzigen van de status via een expliciete overgangskaart, het toewijzen en ongedaan maken daarvan, het toevoegen van interne notities, het koppelen van verwant werk binnen dezelfde oplossing, het opstellen van een uitgaand bericht en het verzenden via de lokale ontvanger met verse authenticatie en geauditeerde bezorgpogingen zijn opgeleverd in `support_case_register.py`, `support_cases.py` en `support_case_receiver.py` ([#63](https://github.com/TOAOsanjay/Manage-Next/issues/63)), getoetst door `tests/test_support_cases.py` en `tests/test_support_family.py`. Goedkeuring van respons- en toewijzingsbeleid blijft domeinspecifiek.

Het wijzigen van zaakprioriteit, het wijzigen van de zaakclassificatie, het herindelen van het gekoppelde scope en het in bulk koppelen van verwant werk aan meerdere open zaken zijn niet opgeleverd; ze vielen buiten de opgeleverde scope van #63 en blijven gesplitst in [#219](https://github.com/TOAOsanjay/Manage-Next/issues/219) met goedgekeurd respons-, isolatie- en bulkbeleid als expliciete voorwaarden.

Het accepteren van inkomende ondersteuningsberichten via een ondertekende integratieadapter met scope-gebonden handtekeningen en idempotente verzoekidentificaties, de publieke contactingang met snelheidslimiet en één begrensd voortschrijdend venster per oplossing, het bekijken van een voor de verzoeker zichtbaar gesprek en het toevoegen van een verzoekersreactie via een verlopen en in te trekken capaciteitstoken zijn opgeleverd in `support_intake.py` ([#92](https://github.com/TOAOsanjay/Manage-Next/issues/92)), getoetst door `tests/test_support_cases.py` en `tests/test_support_family.py`. Het tonen van de eigen zaken van een ingelogde verzoeker en het indienen van een ingelogd ondersteuningsverzoek zijn niet opgeleverd — de opgeleverde verzoekertoegang is gebaseerd op een capaciteitstoken, niet op een sessie; ze blijven gesplitst in [#220](https://github.com/TOAOsanjay/Manage-Next/issues/220).

Het inspecteren van kanaalconfiguratie en beschikbaarheid van ondersteuning is opgeleverd als de geconfigureerde bestemming van de wachtrij tegenover de laatste lokale bezorgwaarneming, nooit gepresenteerd als live meting (`tests/test_support_family.py`, beide talen). Beschikbaarheid van publiek contact is opgeleverd als de toelatingsstatus van de contactingang: een uitgeput budget meldt de gelokaliseerde snelheidslimietstatus met een herhaaltip. Het verwerken van ondersteuningsinname en uitgaande berichten via een postbus en het verwerken van ondersteuningsberichten via een extern kanaal zijn niet opgeleverd; ze vereisen goedgekeurde berichtadapters en de postbuscapaciteit van [#94](https://github.com/TOAOsanjay/Manage-Next/issues/94) en blijven gesplitst in [#221](https://github.com/TOAOsanjay/Manage-Next/issues/221).

Het bekijken en verwijderen van verlopen gesloten zaken met per beleid geconfigureerde bewaartermijnen, juridische blokkades, begrensde batches, hervatting van onderbroken verwijdering en opruiming van gerelateerde gegevens inclusief verzoekersreferenties is opgeleverd in `support_retention.py` ([#93](https://github.com/TOAOsanjay/Manage-Next/issues/93)), getoetst door `tests/test_support_cases.py`. Een goedgekeurd dienstspecifiek bewaarbeleid blijft een domeinspecifieke voorwaarde; de `synthetic-test-only`-goedkeuring van de fixture is nooit een productiebeleid.

### Ondersteuningskennis

Het lezen van op publieksgroep gefilterde artikelen en reactiesjablonen via HTML en API (klant-, intern- en redacteurpubliek met publicatiestatussen), het aanmaken, bewerken, publiceren en depubliceren van items met per oplossing toegekende redacteursrechten, CSRF- en revisiekoppeling, tweetalige inhoud en markeerveilige opslag, en het hergebruiken van een gepubliceerd sjabloon als zaakantwoord zijn opgeleverd in `knowledge.py` ([#64](https://github.com/TOAOsanjay/Manage-Next/issues/64)), getoetst door `tests/test_knowledge.py` en `tests/test_support_family.py`.

Het lezen van een geautoriseerde documentatiepublicatie en het downloaden van de momentopname met afgebakende lezers, een met een digest vastgezette goedgekeurde momentopname, weigering van padtraversal en geen gedeelde caching zijn opgeleverd in `documentation.py` ([#157](https://github.com/TOAOsanjay/Manage-Next/issues/157)), getoetst door `tests/test_documentation.py`. De documentatiepublicatie staat los van klantondersteuningsartikelen; een momentopnamedigest identificeert een publicatie, geen live operationele status.

### Feedbackworkflow

Het als beoordelaar bekijken van feedback- en voorstellenlijsten en detail, het indienen van feedback via een geauthenticeerd ledenoppervlak en een publiek oppervlak met een oplossingsbreed quotum dat een herstart overleeft en veilig faalt wanneer de vlag uit staat, het beslissen over een voorstel met een vastgelegde classificatie waarbij gelijktijdige tegenstrijdige beslissingen precies één winnaar hebben, het vastleggen van oplevering alleen tegen actueel, geslaagd en onafhankelijk geverifieerd bewijs, en geauditeerde beslissingen zijn opgeleverd in `feedback.py` en `feedback_store.py` ([#102](https://github.com/TOAOsanjay/Manage-Next/issues/102)), getoetst door `tests/test_feedback.py`. Goedkeuring van het beoordelingsbeleid blijft domeinspecifiek.

Het tonen van contactgegevens van indieners, het inspecteren van bijlage-inhoud en het verwijderen van verlopen feedbackmetadata zijn niet opgeleverd: de opgeleverde inname verzamelt geen contactgegevens en schermt bijlagen bij indiening af (alleen een vlag wordt vastgelegd). Ze blijven gesplitst in [#222](https://github.com/TOAOsanjay/Manage-Next/issues/222) met een goedgekeurd privacybeleid als expliciete voorwaarde; de opgeleverde verwijdering van de toegestane fixture met verse autorisatie hoort bij het gegevensrechtenwerk ([#52](https://github.com/TOAOsanjay/Manage-Next/issues/52)). Het als aparte omkeerbare handeling markeren van feedback als spam en herstellen is niet opgeleverd — de opgeleverde beslissing legt een classificatie naast het menselijke besluit vast; ze blijft gesplitst in [#223](https://github.com/TOAOsanjay/Manage-Next/issues/223), wat geen externe goedkeuring vergt. Het verwerken van feedbackinname en afrondingsmeldingen via een postbus is niet opgeleverd en blijft samen met de ondersteuningsadapterhandelingen gesplitst in #221.

## Bestemmingen

- **Gedeelde handelingen.** Het verwijderen van verlopen berichten-deduplicatierecords is eigendom van de berichtworkflowrol: de ondersteuningskant is opgeleverd — inname-deduplicatie wordt per zaak afgeleid en verdwijnt met de zaak, en de bewaartermijnverwijdering verwijdert reacties, berichten en verzoekersreferenties (getoetst door `tests/test_support_cases.py`) — terwijl de platformbrede verwijdering bij de berichtengroep blijft ([#94](https://github.com/TOAOsanjay/Manage-Next/issues/94)) onder een goedgekeurd bewaarbeleid. Het bekijken van verzamelde tevredenheidsreacties is eigendom van de deelnamewerkflowrol ([#138](https://github.com/TOAOsanjay/Manage-Next/issues/138)); de eigen inbox van het feedbackblok is opgeleverd en getoetst.
- **Domeinspecifieke goedkeuringsstappen.** Respons-, toewijzings-, isolatie- en bulkbeleid (#219); goedgekeurde berichtadapters en de postbuscapaciteit (#221, #94); een goedgekeurd privacybeleid voor het tonen van contactgegevens, bijlageopslag en verwijdering van verlopen feedback (#222); een goedgekeurd dienstspecifiek bewaarbeleid voor zaakverwijdering (de opgeleverde fixture van #93 draagt alleen een synthetische goedkeuring); en beoordelingsbeleid voor feedbackbeslissingen. Een opgeleverde synthetische capaciteit is nooit die goedkeuring.
- **Elders eigendom van aangrenzende handelingen.** Verzoekersverwijdering en geplande feedbackverwijdering horen bij gegevensrechten (#52). Tevredenheidsreacties horen bij deelname (#138). Postbusbewerkingen zelf zijn #94.
- **Vervallen handelingen.** Geen enkele in deze groep vastgelegde handeling is vervallen. De twee handelingen die vervallen zijn door het [besluit in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) horen bij toegangscontrole; de bewijzen van deze groep bevatten geen impersonatie of gedelegeerde context.
- **Verantwoording.** Er bestaat voor geen enkele handeling een gedateerd acceptatierecord waarin een benoemde diensteigenaar verantwoordelijkheid accepteert. Dat bewijs blijft open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42)); dit verslag vervangt het niet.

## Lokaal bewezen acceptatiepad

`tests/test_support_family.py` doorloopt het acceptatiepad van de groep end-to-end met fictieve identiteiten in twee onafhankelijke oplossingsconfiguraties (gescheiden mappen, scopes en toekenningslijsten), waarbij de opgeleverde blokken worden hergebruikt zonder tweede zaakopslag:

- **Inname tot oplossing.** Een ondertekende inname maakt de zaak; de verzoeker plaatst een vraag via het capaciteitstoken; een ondersteuningsmedewerker haalt het gepubliceerde reactiesjabloon uit het kennisblok van dezelfde oplossing en de exacte inhoud wordt het uitgaande antwoord; het antwoord wordt voor de verzoeker zichtbaar nadat de lokale ontvanger de bezorging bevestigt; de zaak wordt via in behandeling opgelost. Engels in de ene oplossing, Nederlands in de andere.
- **Kennisterugwinning.** Na oplossing haalt een klantpubliekidentiteit het gepubliceerde artikel dat de zaak beantwoordt op in de taal van de zaak, via zowel de HTML-pagina als de API. Interne artikelen en concepten worden voor dat publiek geweigerd en ontbrekende artikelen worden op beide routes in beide talen geweigerd.
- **Voor de verzoeker zichtbare grenzen.** Het gesprek is exact een projectie met toelatingslijst (onderwerp, beschrijving, gelokaliseerde status, alleen-lezen-vlag en bezorgde berichten): interne notities, de toegewezene, onbezorgde concepten, tokens, handtekeningen en verzoeknonces verschijnen er nergens in en het logboek bevat geen innamesleutel of wachtwoord.
- **Toegang tot opgeloste zaken.** De verzoeker houdt leestoegang met de gelokaliseerde opgelost-status; een nieuwe verzoekersreactie wordt als gesloten gesprek geweigerd; reactie- en verzendbeheer verdwijnt uit de zaak terwijl lezers haar blijven zien.
- **Weigering tussen oplossingen.** Het register van de andere oplossing weigert een vreemde zaak en vreemde identiteiten; een capaciteitstoken en een innamehandtekening worden door de andere oplossing geweigerd; kennistoekenningen zijn per oplossing exact-op-naam; logboeken en catalogi blijven bij elke weigering byte-voor-byte ongewijzigd.
- **Begrensd publiek contact.** De publieke ingang laat toe tot zijn budget en meldt daarna de gelokaliseerde snelheidslimietstatus met een herhaaltip; budgetten zijn onafhankelijk per oplossing en het venster schuift op.

Uitvoeren vanuit de projectroot met Python 3; geen pakketinstallatie of netwerktoegang nodig:

```sh
python3 -m unittest discover -s tests -p test_support_family.py -v
python3 -m unittest discover -s tests -p test_support_cases.py -v
python3 -m unittest discover -s tests -p test_knowledge.py -v
python3 -m unittest discover -s tests -p test_feedback.py -v
python3 -m unittest discover -s tests -p test_documentation.py -v
```

De blokcontracten zelf staan in [support-cases.md](support-cases.nl.md), [support-knowledge.md](support-knowledge.nl.md), [feedback.md](feedback.nl.md) en [documentation.md](documentation.nl.md).

## Resterende oplevering

De zelfstandig opleverbare handelingen blijven gesplitst in gekoppelde issues; dit verslag bundelt ze niet:

- [#219](https://github.com/TOAOsanjay/Manage-Next/issues/219): zaakprioriteit, -classificatie, scopeherindeling en bulkkoppelen onder goedgekeurd beleid.
- [#220](https://github.com/TOAOsanjay/Manage-Next/issues/220): het oppervlak voor ingelogde verzoekers om zaken te tonen en in te dienen.
- [#221](https://github.com/TOAOsanjay/Manage-Next/issues/221): postbus-, externkanaal- en feedbackmeldingverwerking achter goedgekeurde adapters.
- [#222](https://github.com/TOAOsanjay/Manage-Next/issues/222): contactgegevens tonen, bijlagen inspecteren en verlopen feedback verwijderen onder een goedgekeurd privacybeleid.
- [#223](https://github.com/TOAOsanjay/Manage-Next/issues/223): omkeerbare spammarkering en herstel van feedback.

## Grenzen

Dit is een statische afstemming van vastgelegde handelingen, geen spoor van elke handeling die bestaat; de inventaris is onvolledig en er kunnen onvastgelegde handelingen zijn. Opgeleverde capaciteiten zijn synthetisch en lokaal getoetst via loopback-WSGI en een lokale Unix-socketontvanger, geen geïmplementeerd gedrag. Er is geen productieomgeving, echte zaak, verzoekersidentiteit of uitgave gebruikt en dit verslag stelt geen benoemd eigenaarschap of beleidsgoedkeuring vast. De aggregaattellingen in [operation-inventory.nl.md](operation-inventory.nl.md) zijn ongewijzigd.
