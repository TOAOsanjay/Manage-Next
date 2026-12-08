# Identiteitsfamilie: afstemmingsverslag

[English](identity-reconciliation.md)

Dit is het bewijs van een afstemming van de familie identiteit, uitnodigingen en sessies tegen de [handelingeninventaris](operation-inventory.nl.md), geen tweede tracker en geen aanvaardingsregistratie. De [familie-issue](https://github.com/TOAOsanjay/Manage-Next/issues/14) bezit de afstemming; de [roadmap](https://github.com/TOAOsanjay/Manage-Next/issues/36) bewaakt de oplevering. De standen zijn op 8 december 2026 van GitHub gelezen.

## Scope en methode

De scope komt uit de opleverlinks van de inventaris, niet uit een menu. Een handeling valt binnen scope wanneer ten minste een van haar gekoppelde opleverissues de familie-issue of een van de dertien sub-issues is. Dat selecteert **128 verschillende vastgelegde handelingen**. Sleutels op handelingsniveau en bronbewijs blijven prive, zoals in de inventaris; dit verslag publiceert alleen geclassificeerde bestemmingen, disposities, opleverlinks en lokaal bewijs.

Elke van de 128 handelingen draagt een geclassificeerde bestemming, een uitvoeringsrol en ten minste een gekoppelde opleverissue. Alle gekoppelde issues bestaan. Elke handeling die hier niet is opgeleverd, heeft een open issue die het resterende werk bezit, dus geen enkele handeling blijft zonder opleverpad en er is geen duplicaatissue aangemaakt.

## Disposities

| Dispositie | Handelingen | Betekenis |
| --- | ---: | --- |
| Opgeleverd | 19 | Er bestaat een synthetische mogelijkheid in deze repository en die wordt geoefend door lokale tests in twee onafhankelijke oplossingen. |
| Deels | 5 | Een deel van de handeling is opgeleverd en getest; het benoemde restant blijft bij de gekoppelde issue. |
| Gepland | 76 | Hier niet opgeleverd; de gekoppelde open issue bezit de oplevering. |
| Alleen domein | 24 | De identiteitsfamilie bezit de beleidsgrens, maar de bouwsteen van een andere familie voert de handeling uit; de open issue van die familie bezit de oplevering. |
| Vervallen bij besluit | 2 | Het [besluit van de projecteigenaar](https://github.com/TOAOsanjay/Manage-Next/issues/61) heeft gedelegeerde ondersteuningstoegang geschrapt. Geen van beide vormen mag worden geïmplementeerd of geactiveerd. |
| Verval voorgesteld | 2 | De geïnspecteerde bron schrijft een verouderde aanmeldlink en een verouderde begrensde authenticatorinschrijving af. Het verval is een voorstel; goedkeuring is niet bevestigd en geen van beide mag zonder expliciet besluit worden geheractiveerd. |

Opgeleverde en deels opgeleverde handelingen worden gedekt door [ledentoegang](member-access.nl.md) (21 handelingen) en door het bestaande [persoonlijke profiel en activiteitenoverzicht](personal-profile.nl.md) (3 handelingen).

## Afstemming per issue

Een handeling kan meer dan een opleverissue koppelen, dus deze aantallen overlappen; het familietotaal is 128 verschillende handelingen.

| Issue | Stand | Handelingen | Opgeleverd | Deels | Gepland | Alleen domein | Vervallen | Verval voorgesteld |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [#48](https://github.com/TOAOsanjay/Manage-Next/issues/48) Bekijk en beëindig sessies | open | 14 | 9 | 1 | 3 | 1 | 0 | 0 |
| [#51](https://github.com/TOAOsanjay/Manage-Next/issues/51) Vraag persoonlijke gegevens aan en haal ze op | open | 5 | 0 | 0 | 4 | 1 | 0 | 0 |
| [#52](https://github.com/TOAOsanjay/Manage-Next/issues/52) Plan accountverwijdering veilig | open | 21 | 0 | 0 | 6 | 15 | 0 | 0 |
| [#61](https://github.com/TOAOsanjay/Manage-Next/issues/61) Beoordeel gedelegeerde ondersteuningstoegang | gesloten | 2 | 0 | 0 | 0 | 0 | 2 | 0 |
| [#82](https://github.com/TOAOsanjay/Manage-Next/issues/82) Beheer accounts en rollen | open | 12 | 4 | 2 | 6 | 0 | 0 | 0 |
| [#83](https://github.com/TOAOsanjay/Manage-Next/issues/83) Beheers accountherstel | open | 9 | 0 | 0 | 9 | 0 | 0 | 0 |
| [#88](https://github.com/TOAOsanjay/Manage-Next/issues/88) Beheer uitnodigingen voor medewerkers | open | 7 | 3 | 1 | 3 | 0 | 0 | 0 |
| [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107) Beheer persoonlijke authenticatiefactoren | open | 12 | 0 | 0 | 12 | 0 | 0 | 0 |
| [#122](https://github.com/TOAOsanjay/Manage-Next/issues/122) Bied persoonlijk profiel en activiteitenoverzicht | gesloten | 5 | 3 | 0 | 1 | 1 | 0 | 0 |
| [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130) Beveilig aanmelden en herstelprocedures | open | 28 | 0 | 0 | 20 | 6 | 0 | 2 |
| [#133](https://github.com/TOAOsanjay/Manage-Next/issues/133) Beveilig federatief aanmelden | open | 3 | 0 | 0 | 3 | 0 | 0 | 0 |
| [#140](https://github.com/TOAOsanjay/Manage-Next/issues/140) Beheers begrensde lidmaatschapswijzigingen | open | 7 | 0 | 1 | 6 | 0 | 0 | 0 |
| [#181](https://github.com/TOAOsanjay/Manage-Next/issues/181) Bescherm ingangen voor bevoorrecht aanmelden | open | 7 | 0 | 0 | 7 | 0 | 0 | 0 |

Alleen-domeinhandelingen zijn eigendom van [deelnameprocessen](https://github.com/TOAOsanjay/Manage-Next/issues/138), [back-up- en hersteluitvoering](https://github.com/TOAOsanjay/Manage-Next/issues/146), [berichtbezorging met sjablonen](https://github.com/TOAOsanjay/Manage-Next/issues/165) en de [levenscyclus van een begrensd object](https://github.com/TOAOsanjay/Manage-Next/issues/72), of zij voeren verwijdering uit binnen de support-, feedback- en communicatiebouwstenen onder het gegevensrechtenbeleid van #52. Alle vier bezittende issues zijn open.

## Wat is geland, en het bewijs

Het acceptatiepad van de familie-issue is nu eind-tot-eind waar met fictieve identiteiten: nodig een lid uit, beperk de toegang van dat lid, trek een sessie in. [Ledentoegang](member-access.nl.md) levert het als een onafhankelijk configureerbare bouwsteen per oplossing, voortbouwend op de bestaande oplossingstoekenning, de authenticatie en herauthenticatiehaak van de lokale gateway, het gedeelde formulier- en CSRF-contract en de gedeelde momentopnameschrijver. Het voegt geen tweede authenticatieopslag toe: de bouwsteen bewaart geen inloggegevens, cookies of wachtwoordmateriaal.

Twee onafhankelijke voorbeeldoplossingen oefenen het: Workshop in het Engels en Library in het Nederlands, met verschillende rollen, vervaltermijnen en beheerdersrechten. Het lokale bewijs is:

```sh
python3 -m unittest discover -s tests -p test_member_access.py
python3 -m unittest discover -s tests -p test_personal_profile.py
```

De eerste opdracht dekt het acceptatiepad in beide oplossingen en beide talen, verval van uitnodigingen, misvormde, onbekende, herhaalde en vreemde tokens, eenmalig gebruik, intrekking van uitnodigingen, sessieweigering over oplossingen en identiteiten heen, hergebruik van ingetrokken sessies, bescherming van de huidige sessie, afmelden, minst-privilegerechten, zelfbeperking en bescherming van de laatste eigenaar, CSRF, bevestiging, recente authenticatie via de echte lokale gateway, verouderde formulieren, onbeschikbare en ongeldige momentopnames en ongeldige configuratie. De tweede dekt de reeds opgeleverde profiel- en activiteitenhandelingen.

## Gevonden traceerhiaat

De inventaris legt geen handeling vast voor het verzilveren van een medewerkeruitnodiging, hoewel het acceptatiepad die vereist en de bron via die stap lidmaatschap aanmaakt. Deze ronde implementeert de verzilvering als een eenmalige, identiteitsgebonden tokenuitwisseling met verval en legt de ontbrekende regel vast als traceerhiaat bij de [inventarisissue](https://github.com/TOAOsanjay/Manage-Next/issues/11) en [uitnodigingen voor medewerkers](https://github.com/TOAOsanjay/Manage-Next/issues/88). De familie is daarmee afgestemd, niet volledig getraceerd.

## Grenzen

- Geen benoemde service-eigenaar heeft een bestemming of beleidsomvang aanvaard voor een handeling in deze familie. [Service-operaties](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [securitygovernance](https://github.com/TOAOsanjay/Manage-Next/issues/42) blijven open en het aantal bevestigde benoemde verantwoordelijkheden in de inventaris blijft nul.
- De gepubliceerde aantallen in de [handelingeninventaris](operation-inventory.nl.md) zijn door deze ronde niet gewijzigd. Een opgeleverde synthetische mogelijkheid is een opleverlink, nooit een aanvaarding, en de familie is niet volledig getraceerd.
- Opgeleverde mogelijkheid is synthetisch en lokaal. Het is geen productie-identiteitsgrens, het bewijst geen uitgerold gedrag, geen rechten of herstel, en het gebruikt geen echte identiteiten, productietoegang of uitgaven.
- Verval wordt afgedwongen bij lezen en bij besluiten. Achtergrondbewaaropschoning, opnieuw verzenden van uitnodigingen via een berichtengrens, apparaatintrekking, administratief aanmaken en opzoeken van accounts, administratieve roltoekenning, het in een keer beëindigen van een selectie van meerdere sessies en rapportage van gedeeltelijke mislukking over afzonderlijke bovenstroomse opslagen blijven bij hun gekoppelde issues.
