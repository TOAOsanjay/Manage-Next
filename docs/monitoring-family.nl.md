# Groep monitoring en incidenten

[English](monitoring-family.md)

Dit verslag stemt de groep monitoring en incidenten ([issue #22](https://github.com/TOAOsanjay/Manage-Next/issues/22)) af op de [handelingeninventaris](operation-inventory.nl.md), niet op een menu.
Het koppelt elke vastgelegde handeling binnen scope aan een opgeleverde implementatie met lokaal bewijs of aan een gekoppelde opleverissue, en motiveert de bestemming van gedeelde, domeinspecifieke en niet-goedgekeurde handelingen.
Alles hier is een fictieve oefening: er is geen live monitoring, echt credential, klantgegeven of uitgave bij betrokken en er wordt geen benoemde verantwoordelijkheid van een diensteigenaar toegekend.

## Vastgelegde scope

De privé-inventaris legt 39 handelingen vast onder de drie uitvoeringsrollen van deze groep: monitoring (22, inclusief de regel van het alarmregister), incidentrespons (12) en dienstcommunicatie (5).
De afstemming per regel met de handelingsidentificaties uit de inventaris blijft privé; de tekst hieronder koppelt elke handeling openbaar.
Bestemmingen zijn voorlopige classificaties uit de inventaris, geen goedgekeurd operationeel eigenaarschap.
"Opgeleverd" betekent een fictieve mogelijkheid met lokale tests, nooit goedgekeurd live gedrag.

### Alarm- en waarnemingsbronnen

Het bekijken van alarmen, dempingen en bronversheid is opgeleverd in `alerts.py` ([#84](https://github.com/TOAOsanjay/Manage-Next/issues/84), gekoppeld aan de adapter voor begrensde monitoringwaarnemingen in [#117](https://github.com/TOAOsanjay/Manage-Next/issues/117)), aangetoond door `tests/test_alerts.py` en `tests/test_monitoring_family.py`.
Het register leest een goedgekeurde waarneming van schijf en bevraagt nooit een monitoringsdienst; een actief alarm linkt alleen naar een incident via het manifest van de oplossing zelf.
Het vastleggen van geaggregeerde bronstoringen is een machineproducerhandeling die de koppelinggoedkeuring van [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155) nodig heeft; deze is niet opgeleverd.
Het indienen van een geminimaliseerd cliëntfoutsignaal is niet opgeleverd en blijft gesplitst in [#147](https://github.com/TOAOsanjay/Manage-Next/issues/147), dat vóór activering een goedgekeurd privacy- en bewaringsbeleid vereist.
Het tijdelijk verbergen en herstellen van een lokale bevinding horen bij de verduidelijking van bevindingzichtbaarheid in [#151](https://github.com/TOAOsanjay/Manage-Next/issues/151) onder beveiligingsbestuur; ze zijn hier niet opgeleverd.

### Incidentrespons

Het bekijken van de incidentenlijst en details, een incident aanmaken, notities vastleggen, de expliciete overgangen erkennen, onderzoeken en oplossen, een mogelijk datalek markeren, betrokkenen en conceptberichten bekijken en een geautoriseerd bericht naar lokale ontvangers sturen zijn opgeleverd in `incident_register.py`, `incidents.py` en `incident_receiver.py` ([#70](https://github.com/TOAOsanjay/Manage-Next/issues/70)), aangetoond door `tests/test_incident_register.py` en `tests/test_monitoring_family.py`.
Bezorging is uitsluitend lokaal: beoordeelde tweetalige tekst gaat naar outboxes op Unix-sockets met idempotentiesleutels, en een verloren bevestiging blijft herproefbaar zonder duplicaten.
Het afleiden van incidentkandidaten uit operationele signalen en het publiceren van een voorgesteld incident naar het register vielen buiten de opgeleverde acceptatie van #70; deze afstemming splitste ze in [#216](https://github.com/TOAOsanjay/Manage-Next/issues/216) met een verplicht menselijk besluit vóór het register.
Het toewijzen en escaleren van operationele zaken is domeinspecifiek: toewijzingsautoriteit, escalatietermijnen en benoemd diensteigenaarschap zijn niet goedgekeurd en worden gevolgd onder [dienstoperaties](https://github.com/TOAOsanjay/Manage-Next/issues/41).
Het innemen van notities van incidentagenten is een machineproducerhandeling die door dezelfde koppelinggoedkeuring als bronstoringsvastlegging wordt begrensd ([#155](https://github.com/TOAOsanjay/Manage-Next/issues/155)); deze is niet opgeleverd.
Het erkennen van een incident via een begrensde link wijzigde de staat bij een gewoon bezoek in de vastgelegde bron; dat gedrag is niet goedgekeurd en mag nooit worden geïmplementeerd - het opgeleverde register vereist een geauthenticeerde, tokengebonden POST, en een link openen of een voorbeeld genereren erkent niets.

### Operationele signalen en notificaties

Het bekijken van signalen met hun patronen en vervaldatum en het expliciet erkennen van een actueel signaal zijn opgeleverd in `signal_register.py` ([#105](https://github.com/TOAOsanjay/Manage-Next/issues/105)), aangetoond door `tests/test_signal_register.py` en `tests/test_monitoring_family.py`.
Erkenning schrijft naar een eigen logboek en wijzigt geen notificatie, incident of monitoringsbron; verouderde, onbekende of ontbrekende bronnen en verlopen signalen weigeren de schrijfactie.
Het bekijken van notificaties en het markeren als gelezen, per stuk of in bulk, zijn per account opgeleverd in `notifications.py` ([#101](https://github.com/TOAOsanjay/Manage-Next/issues/101)), aangetoond door `tests/test_notifications.py` en de weigeringsronde tussen oplossingen in `tests/test_monitoring_family.py`.

### Openbare dienststatus

Het bekijken van concepten en gepubliceerde meldingen, het publiceren van een goedgekeurde melding, het onderdrukken van een voorstel en het intrekken van een publicatie zijn opgeleverd in `service_status.py` ([#121](https://github.com/TOAOsanjay/Manage-Next/issues/121)), aangetoond door `tests/test_service_status.py` en `tests/test_monitoring_family.py`.
Het aanmaken van een melding heeft een bewuste opgeleverde vorm: meldingen worden als voorstel voorbereid in het bronbestand van de oplossing zelf, en het bestuurde publicatiebesluit - met bevestiging en verse authenticatie - brengt een melding in de openbare weergave; interne incidentredenen verschijnen nooit.
Het wijzigen van de fase van een gepubliceerde melding en het toevoegen van een goedgekeurde update vielen buiten de opgeleverde acceptatie van #121; deze afstemming splitste ze in [#217](https://github.com/TOAOsanjay/Manage-Next/issues/217).
Het lezen van een goedgekeurde machinegerichte statusmomentopname en van de afgeschermde automatische openbare gezondheidsfeed zijn niet opgeleverd; beide blijven gesplitst in [#184](https://github.com/TOAOsanjay/Manage-Next/issues/184), dat vóór activering een goedgekeurd verspreidings- en openbaarmakingsbeleid vereist.
Het bekijken van gezondheid en bronbeschikbaarheid als operationeel geheel hoort bij [dienstoperaties](https://github.com/TOAOsanjay/Manage-Next/issues/41); de fictieve gezondheidsinspectie per dienst uit de [dienstencatalogus](service-catalog.nl.md) ([#78](https://github.com/TOAOsanjay/Manage-Next/issues/78)) is de opgeleverde buurman daarvan, niet het aggregaat van deze groep.

### Onderhoudsvensters

Het vastleggen van een venster, het registreren van gemelde voortgang en het annuleren van een venster zijn opgeleverd in `maintenance_windows.py` ([#171](https://github.com/TOAOsanjay/Manage-Next/issues/171)), aangetoond door `tests/test_maintenance_windows.py`.
Geen van deze acties autoriseert of verricht onderhoud, en een venster publiceert zichzelf nooit: openbare tekst vereist een apart besluit in de statusworkflow hierboven.

### Statusabonnementen

Het aanvragen, bevestigen en intrekken van een abonnement op statusupdates, het verzenden van in aanmerking komende notificaties en het laten verlopen van oude abonnementsgegevens zijn niet opgeleverd; alle vijf handelingen blijven gesplitst in [#158](https://github.com/TOAOsanjay/Manage-Next/issues/158), dat vóór activering een goedgekeurd toestemmings-, bezorg- en bewaringsbeleid vereist.

## Bestemmingen

- **Goedkeuringsgebonden automatiek.** Toewijzings- en escalatieautoriteit (domeinspecifiek, [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41)) en machineproducer-inname van bronstoringen en agentnotities ([#155](https://github.com/TOAOsanjay/Manage-Next/issues/155)) zijn goedkeuringsstappen buiten de fictieve bouwstenen. Een opgeleverde fictieve mogelijkheid is nooit die goedkeuring.
- **Niet-goedgekeurde wijzigingssemantiek.** Het erkennen van een incident door een begrensde link te bezoeken wijzigde de staat bij een GET in de vastgelegde bron en is expliciet niet goedgekeurd; de opgeleverde geauthenticeerde POST-erkenning is de goedgekeurde vorm en de linkvariant mag nooit worden geïmplementeerd.
- **Verschil in opgeleverde vorm.** Het aanmaken van een openbare status is opgeleverd als voorbereiding van een voorstel plus een bestuurd publicatiebesluit in plaats van een aanmaakformulier in de app; zo blijven incidentmetadata uit de renderer en blijft de openbare tekst van het logboek expliciet.
- **Regels van andere groepen.** Lokale bevindingzichtbaarheid hoort bij [#151](https://github.com/TOAOsanjay/Manage-Next/issues/151) (beveiligingsbestuur), operationele gezondheidsaggregatie bij [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) (dienstoperaties) en koppelinggoedkeuring bij [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155) (dienstencatalogus en middelen). Ze zijn hier met hun eigenaren vastgelegd, niet afgestemd als oplevering van deze groep.
- **Vervallen handelingen.** De twee bij [besluit in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) vervallen handelingen horen bij toegangsbeheer, niet bij deze groep; geen enkele monitoring- of incidenthandeling is vervallen en niets hier heractiveert een vervallen handeling.
- **Verantwoordelijkheid.** Er bestaat geen gedateerde aanvaardingsregistratie waarin een benoemde diensteigenaar verantwoordelijkheid aanvaardt voor enige handeling. Dat bewijs blijft open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); dit verslag vervangt het niet.

## Lokaal aangetoond acceptatiepad

`tests/test_monitoring_family.py` doorloopt het familieacceptatiepad end-to-end met fictieve gegevens in twee onafhankelijke oplossingsconfiguraties (gescheiden mappen, scopes, identiteiten en rechtenlijsten) en hergebruikt de opgeleverde bouwstenen zonder tweede monitoringopslag:

- **Van overschrijding tot afhandeling.** Een verse monitoringwaarneming zet een goedgekeurde servicenormcontrole op alerting; het alarmregister meldt het actieve alarm en linkt het incident, terwijl ruwe feedmetadata verborgen blijft. Het bijbehorende operationele signaal wordt expliciet erkend. Een responder maakt het incident aan, erkent het, onderzoekt, markeert het mogelijke datalek en lost het op, elke stap een vastgelegde overgang. Een tweetalig afhandelingsbericht wordt opgesteld, beoordeeld tegen een verse bron met betrokkenen en bezorgd in beide lokale ontvanger-outboxes, met een samenvatting van de uitkomst per betrokkene op de pagina. De herstelde waarneming leegt het register - en leeg is expliciet niet gezond. De uitgever keurt daarna de openbare melding goed met bevestiging en een vers wachtwoord; de interne reden verschijnt nooit en intrekking verwijdert beide vertalingen.
- **Veilig falen.** Een verouderde waarneming toont het laatste bewijs in plaats van de actuele staat; een ontbrekende feed, signaalbron of bron met betrokkenen is niet beschikbaar met `503`, nooit leeg-als-gezond; een gedupliceerde goedgekeurde controle maakt het hele register onbeschikbaar; een verlopen signaal blijft zichtbaar maar weigert erkenning; een verouderde bron met betrokkenen blokkeert beoordelen en verzenden met `409`.
- **Weigeringszijde.** Elk recht heeft zijn weigering: vreemde identiteiten worden op alle vijf bouwstenen in beide richtingen geweigerd, ontbrekende credentials stoppen bij de gateway met `401`, een token van de ene oplossing is waardeloos op de andere, logboeken en feeds met een vreemde scope verschijnen als onbeschikbaar in plaats van als gegevens, en lezen van een blok geeft geen wijzigingsrecht - een gewone lezer krijgt geen formulieren en een `403` bij een herhaald actieformulier.
- **Taalpariteit.** Workshop doorloopt de hele keten in het Engels en Library in het Nederlands: statuswoorden, weigeringen, bezorgsamenvattingen en beide berichtvertalingen worden in elke taal getoetst.

Uitvoeren vanuit de projectroot met Python 3; geen pakketinstallatie, netwerktoegang of virtuele machine nodig:

```sh
python3 -m unittest discover -s tests -p test_monitoring_family.py -v
```

De blokcontracten zelf staan in [het alarmregister](alert-register.nl.md), [het incidentenregister](incident-register.nl.md), [het signaalregister](operational-signals.nl.md), [de notificatie-inbox](notification-inbox.nl.md), [dienststatus](service-status.nl.md) en [onderhoudsvensters](maintenance-windows.nl.md).

## Resterende oplevering

De zelfstandig opleverbare handelingen blijven gesplitst in gekoppelde issues; dit verslag bundelt ze niet:

- [#147](https://github.com/TOAOsanjay/Manage-Next/issues/147): beschermde melding van cliëntfouten met goedgekeurd privacybeleid.
- [#158](https://github.com/TOAOsanjay/Manage-Next/issues/158): statusabonnementen met toestemming, verzending en verval.
- [#184](https://github.com/TOAOsanjay/Manage-Next/issues/184): veilige verspreiding van goedgekeurde statusmomentopnamen en de afgeschermde openbare gezondheidsfeed.
- [#216](https://github.com/TOAOsanjay/Manage-Next/issues/216): beoordeelde incidentkandidaten uit operationele signalen, door deze afstemming als hiaat gevonden.
- [#217](https://github.com/TOAOsanjay/Manage-Next/issues/217): fasewijzigingen en toegevoegde updates voor gepubliceerde meldingen, door deze afstemming als hiaat gevonden.

## Beperkingen

Dit is een statische afstemming van vastgelegde handelingen, geen trace van elke handeling die bestaat; de inventaris is onvolledig en niet-vastgelegde handelingen kunnen overblijven.
Opgeleverde mogelijkheden zijn fictief en lokaal getest, geen uitrolgedrag; er is geen monitoringsdienst benaderd en geen bericht verliet de machine.
De incident- en signaallogboeken zijn niet manipulatiebestendig.
Er is geen productie-omgeving, echte identiteit of uitgave gebruikt en dit verslag stelt geen benoemd eigenaarschap of beleidsgoedkeuring vast.
De totalen in de [handelingeninventaris](operation-inventory.nl.md) zijn ongewijzigd.
