# Groep financiën, kosten en leveranciers

[English](finance-family.md)

Dit verslag stemt de groep financiën, kosten en leveranciers ([issue #17](https://github.com/TOAOsanjay/Manage-Next/issues/17)) af op de [handelingeninventaris](operation-inventory.nl.md), niet op een menu. Het koppelt elke vastgelegde handeling binnen scope aan een opgeleverde implementatie met lokaal bewijs of aan een gekoppelde opleverissue, en legt bestemmingen vast voor gedeelde, domeinspecifieke, aangrenzende en vervallen handelingen. Alles hier is een fictieve oefening: er is geen live systeem, echt geld, echte leverancier, echte factuur, productietoegang of uitgave bij betrokken, en er wordt geen benoemde verantwoordelijkheid van een diensteigenaar toegekend.

## Vastgelegde scope

De privé-inventaris legt 30 handelingen vast onder de vijf opleverrollen van deze groep: financieel grootboek (8), financiële afstemming (11), financiële rapportage (4), financiële waarneming (4) en leveranciersgovernance (3). De afstemming per regel met de handelingsidentifiers van de inventaris blijft privé; de tekst hieronder koppelt elke handeling publiek. Bestemmingen zijn voorlopige classificaties uit de inventaris, geen goedgekeurd operationeel eigenaarschap. "Opgeleverd" betekent een synthetische mogelijkheid met lokale tests, nooit goedgekeurd live gedrag.

### Financieel grootboek

Inzage in rekening- en journaalgegevens, het instellen van een beginsaldo, het synchroniseren van boekingen uit een gekozen lokaal pakket, het tegenboeken van een journaalpost, het vastleggen van een handmatige journaalpost en het aanvragen en uitvoeren van een periodeafsluiting zijn opgeleverd in `ledger.py` ([#74](https://github.com/TOAOsanjay/Manage-Next/issues/74)), aangetoond door `tests/test_ledger.py`. Tegenboekingen en afsluitingen vereisen een reden en een getypte bevestiging; een afsluiting is één bevestigde overgang, en een benoemde goedkeuringsautoriteit voor afsluiten blijft domeinspecifiek. Het automatisch afleiden van grootboekposten in de achtergrond is niet opgeleverd; dit blijft gesplitst in [#212](https://github.com/TOAOsanjay/Manage-Next/issues/212).

### Financiële afstemming

Inzage in afstemmingsregels, het importeren van gegevens met hun bewijsstukken, inzage in vastgelegde besluiten, het schrijven van een gekozen bewijsstuk naar standaarduitvoer en het ongeldig verklaren van een import zonder de geschiedenis te wissen zijn opgeleverd in `reconciliation.py` ([#75](https://github.com/TOAOsanjay/Manage-Next/issues/75)), aangetoond door `tests/test_reconciliation.py` en `tests/test_finance_family.py`. Leveranciersfacturen zijn gegevens onder een recht per leverancier: een actor buiten dat recht kan ze niet zien, importeren, inzien of ongeldig verklaren. Het uploaden van een bewijsstuk is opgeleverd als het document dat bij een geïmporteerde gegevensrij hoort; de bevestiging ervan is het vastgelegde importbesluit met actor, reden en tijd. Het classificeren of negeren van een regel is opgeleverd als het expliciete import- of ongeldigverklaringsbesluit over die regel; een regel zonder besluit blijft ongeïmporteerd. Dubbele imports worden gedetecteerd en nooit tweemaal vastgelegd. Het automatisch afstemmen van gegevens en het importeren van een ingestelde provider in de achtergrond zijn niet opgeleverd; dit blijft gesplitst in [#212](https://github.com/TOAOsanjay/Manage-Next/issues/212). Het archiveren van bewijsstukken in de achtergrond vereist een goedgekeurd bewaarbeleid en blijft bij [gegevensbewaring](https://github.com/TOAOsanjay/Manage-Next/issues/114); het opgeleverde blok verwijdert nooit een document.

### Financiële rapportage

Inzage in financiële rapporten en gegevens voor belastingvoorbereiding, het exporteren van het begrensde fictieve rapport en het vastleggen van een handmatige aangifte- of betaalstatus zijn opgeleverd in `finance.py` ([#76](https://github.com/TOAOsanjay/Manage-Next/issues/76), [#153](https://github.com/TOAOsanjay/Manage-Next/issues/153)), aangetoond door `tests/test_finance.py` en `tests/test_finance_family.py`. Een handmatige status is een bewering van de gebruiker met een versiekenmerk en een fictieve bewijsverwijzing, nooit onafhankelijk geverifieerd en nooit een aangifte. Het bijwerken van instellingen voor belastingvoorbereiding is opgeleverd als een afgedwongen overeenkomst met een apart goedgekeurd fictief beleidsbestand: het blok weigert rapportage wanneer de instellingen niet met de goedkeuring overeenkomen. De beleidsbeslissing over het rechtsgebied zelf blijft domeinspecifiek.

### Financiële waarneming

Inzage in begrensde kostenwaarnemingen — gemeten, voorspelde en onbeschikbare bedragen blijven onderscheiden — de vergelijking met een periodebudget, het wijzigen van budgetten via een geaudit logboek en het exporteren van begrensde fictieve resultaten zijn opgeleverd in `costs.py` (onderdeel van [#119](https://github.com/TOAOsanjay/Manage-Next/issues/119)), aangetoond door `tests/test_costs.py` en `tests/test_finance_family.py`. Inzage in en export van omzet-, afstemmings- en kwartaaloverzichten zijn niet opgeleverd; deze blijven in [#119](https://github.com/TOAOsanjay/Manage-Next/issues/119), samen met het volgen van kostenwaarnemingen aan de providerkant en de goedkeuring van het kostenbeleid door de diensteigenaar.

### Leveranciersgovernance

Inzage in leveranciers met contracteinddatum, aparte beoordelingsstatussen voor contract en verwerkersovereenkomst en gekoppeld risico- en kostenbewijs, en het vastleggen van een operationeel beoordelingsbesluit zijn opgeleverd in `suppliers.py` ([#89](https://github.com/TOAOsanjay/Manage-Next/issues/89)), aangetoond door `tests/test_suppliers.py` en `tests/test_finance_family.py`. Een beoordeling vereist een getypte bevestiging en een verse oplossingspecifieke wachtzin in een echte terminal, in het Engels en Nederlands. Het bijwerken van contractmetadata van een leverancier is opgeleverd als een atomisch vervangen registerbron: het wijzigen van een documentverwijzing of de einddatum zet het betreffende besluit terug op open, terwijl oudere besluiten in het logboek blijven. Een vastgelegde beoordeling is geen juridische goedkeuring; de juridische beleidsautoriteit voor verwerkersbeoordelingen blijft domeinspecifiek.

## Bestemmingen

- **Geen tweede grootboek.** De groep deelt de bestaande fictieve grootboek- en financiële contracten; kostenkoppelingen van leveranciers, facturen en kostenwaarnemingen sluiten daar via de oplossingsconfiguratie op aan. Domeinregels — beleid, categorieën, budgetten, rechten, beoordelingscredentials — staan in configuratiebestanden per oplossing, niet in een platformkern, en niets in dit verslag voegt een evenknie-opslag toe.
- **Domeinspecifieke goedkeuringsstappen.** Boekhoud- en rechtsgebiedbeleid voor belastingvoorbereiding (#76, #153), goedkeuring van het kostenbeleid vóór operationele acceptatie (#119), juridische autoriteit voor verwerkersbeoordelingen (#89), benoemde goedkeuringsautoriteit voor periodeafsluiting (#74) en de automatiseringsbevoegdheid met een goedgekeurd financieel beleid voor achtergrondstromen (#212) zijn beslissingen buiten de fictieve blokken. Een opgeleverde fictieve capability is nooit die goedkeuring.
- **Aangrenzende handelingen elders beheerd.** Achtergrondmatige archivering van bewijsstukken hoort bij gegevensbewaring ([#114](https://github.com/TOAOsanjay/Manage-Next/issues/114)), met grenzen voor achtergrondtaken in [#161](https://github.com/TOAOsanjay/Manage-Next/issues/161). Promotiecredits en het vrijgeven van credits bij afrekenen horen bij de transactieworkflowgroep ([#85](https://github.com/TOAOsanjay/Manage-Next/issues/85), [#87](https://github.com/TOAOsanjay/Manage-Next/issues/87)); het laten vervallen van financiële gegevens onder een goedgekeurd bewaarbeleid hoort bij #114. Deze regels zijn in de inventaris onder andere opleverrollen vastgelegd en worden hier niet afgestemd.
- **Vervallen handelingen.** Geen enkele handeling van deze groep is bij besluit vervallen. De twee vervallen handelingen in de inventaris horen bij operatorcontexttoegang; het [besluit in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) betekent dat ze nooit mogen worden geïmplementeerd of ingeschakeld, en het tracepad van deze groep bevat geen contextwisseling.
- **Verantwoordelijkheid.** Er bestaat geen gedateerd acceptatiedossier waarin een benoemde diensteigenaar verantwoordelijkheid aanvaardt voor enige handeling. Dat bewijs blijft open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); dit verslag vervangt het niet.

## Lokaal aangetoond acceptatiepad

`tests/test_finance_family.py` doorloopt het acceptatiepad van de groep end-to-end met fictief geld in twee onafhankelijke oplossingsconfiguraties (aparte mappen, scope, valuta en rechtlijsten), en hergebruikt de opgeleverde blokken zonder een tweede grootboek:

- **Een kost traceert naar zijn ingestelde leverancier.** Eén fictieve leverancier is te zien via drie lenzen: de kostenkoppeling van het register (een kwartaalmeting van 0 EUR, onderscheiden van "niet gemeten" en van "niet beschikbaar"), de leveranciersfactuur uit het afstemmingspakket — geïmporteerd, getoond, ingezien en afgedrukt onder het leveranciersrecht (2500 EUR, overeenkomend met de grootboekpost) — en de periodekostenwaarneming tegen een geaudit budget (gemeten 3500 op de waarschuwingsdrempel, voorspelling 4000 op de grens; de budgetwijziging is één geaudite logboekgebeurtenis). De gerapporteerde periodetotalen bevatten het factuurbedrag. De beoordelingsceremonies van leveranciers vereisen het getypte bevestigingswoord en de wachtzin in een echte terminal, in het Engels (`RECORD`) en Nederlands (`VASTLEGGEN`); een verkeerd woord of wachtzin legt niets vast.
- **Begrensde zichtbaarheid.** Het leegmaken van het recht van één leverancier verbergt zijn factuur van voorvertoning, lijst, inzage en documentweergave en weigert de import, terwijl niet-leveranciersgegevens en het register-, kosten- en budgetoppervlak bruikbaar blijven; het recht herstellen herstelt de zichtbaarheid.
- **Weigering tussen oplossingen.** Een lezer van de ene oplossing is niemand in de andere: inzage van register, rapport, kosten en afstemming wordt in het Engels en Nederlands geweigerd. De bibliotheekoplossing rapporteert haar eigen USD-bedragen onder overeenkomende leveranciers- en kosten-ID's en nooit de EUR-cijfers van de werkplaats, en een kostenbron uit de werkplaats die in de bibliotheek wordt geplaatst wordt als niet beschikbaar geweigerd in plaats van gelezen.
- **Ontbrekende en ongeldige leverancierskoppelingen.** Een onbekend kosten-ID is "niet gemeten", nooit nul. Een kostenbron met een vreemd bereik, corrupte inhoud of dubbele sleutels is "niet beschikbaar", nooit een terugvaloptie. Een ongeldige leveranciersrij maakt het register onbeschikbaar. Een factuur met een onbekende leverancier of een niet-uitgavecategorie maakt het hele pakket ongeldig; er wordt niets gedeeltelijk geïmporteerd.
- **Dubbele kostengegevens.** Een gedupliceerde periodewaarneming maakt de metingen ongeldig zonder het budget te raken; een gedupliceerde pakketrij wordt geweigerd; een herhaalde import antwoordt "al geïmporteerd" met één logboekgebeurtenis; een gewijzigde herimport is strijdig; een ongewijzigd budget opnieuw instellen voegt geen gebeurtenis toe.

Uitvoeren vanuit de projectwortel met Python 3; geen pakketinstallatie of netwerktoegang nodig:

```sh
python3 -m unittest discover -s tests -p test_finance_family.py -v
python3 -m unittest discover -s tests -p test_ledger.py -v
python3 -m unittest discover -s tests -p test_reconciliation.py -v
python3 -m unittest discover -s tests -p test_finance.py -v
python3 -m unittest discover -s tests -p test_costs.py -v
python3 -m unittest discover -s tests -p test_suppliers.py -v
```

De blokcontracten zelf staan in [financial-ledger.nl.md](financial-ledger.nl.md), [financial-reconciliation.nl.md](financial-reconciliation.nl.md), [financial-reports.nl.md](financial-reports.nl.md), [cost-observations.nl.md](cost-observations.nl.md) en [supplier-register.nl.md](supplier-register.nl.md).

## Resterende oplevering

De zelfstandig opleverbare handelingen blijven gesplitst in gekoppelde issues; dit verslag bundelt ze niet:

- [#119](https://github.com/TOAOsanjay/Manage-Next/issues/119): inzage in en export van omzet-, afstemmings- en kwartaaloverzichten, het volgen van kosten aan de providerkant en goedkeuring van het kostenbeleid (open).
- [#212](https://github.com/TOAOsanjay/Manage-Next/issues/212): achtergrondmatige financiële automatisering — automatisch boeken, afstemmen en providerimport — gesplitst door deze afstemming nadat dit buiten de opgeleverde scope van #74 en #75 bleek te vallen.
- [#114](https://github.com/TOAOsanjay/Manage-Next/issues/114): goedgekeurde gegevensbewaring, inclusief achtergrondmatige archivering van bewijsstukken.
- [#161](https://github.com/TOAOsanjay/Manage-Next/issues/161): grenzen voor het in de wachtrij plaatsen en claimen van achtergrondtaken waar #212 op voortbouwt.

## Grenzen

Dit is een statische afstemming van vastgelegde handelingen, geen onderzoek naar elke handeling die bestaat; de inventaris is onvolledig en er kunnen niet-vastgelegde handelingen zijn. Opgeleverde mogelijkheden zijn synthetisch en lokaal getest, geen uitgerold gedrag. Geen enkel logboek in deze groep is manipulatiebestendig. Bedragen zijn gehele kleinste eenheden zonder valutaconversie, en geen enkel rapport is een aangifte of juridisch advies. Er is geen productieomgeving, echt geld, echte leverancier of uitgave gebruikt, en dit verslag stelt geen benoemd eigenaarschap of beleidsgoedkeuring vast. De totalen in [operation-inventory.nl.md](operation-inventory.nl.md) zijn ongewijzigd.
