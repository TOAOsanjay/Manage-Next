# Identiteit, uitnodigingen en sessies

[English](identity-family.md)

Dit verslag stemt de familie identiteit, uitnodigingen en sessies ([issue #14](https://github.com/TOAOsanjay/Manage-Next/issues/14)) af op de [handelingeninventaris](operation-inventory.nl.md), niet op een menu. Het koppelt elke vastgelegde handeling binnen scope aan een opgeleverde implementatie met lokaal bewijs of aan een gekoppelde opleverissue, en legt bestemmingen vast voor alleen-domeinhandelingen en vervallen handelingen. Alles hier is een synthetische oefening: er is geen live systeem, echte referentie, klantgegeven of uitgave bij betrokken, en er wordt geen benoemde service-eigenaarverantwoordelijkheid verleend.

## Vastgelegde scope

De scope komt uit de opleverlinks van de inventaris: een handeling valt binnen scope wanneer ten minste een van haar gekoppelde opleverissues #14 of een van de dertien sub-issues is. Dat selecteert **128 verschillende vastgelegde handelingen**. De afstemming op regelniveau met de handelingssleutels van de inventaris blijft prive; de tekst hieronder koppelt elke handeling openbaar. Bestemmingen zijn voorlopige classificaties uit de inventaris, geen goedgekeurd operationeel eigenaarschap. "Opgeleverd" betekent een synthetische mogelijkheid met lokale tests, nooit goedgekeurd live gedrag.

| Dispositie | Handelingen |
| --- | ---: |
| Opgeleverd | 52 |
| Deels: een deel is opgeleverd en getest, het benoemde restant blijft bij de gekoppelde issue | 8 |
| Gepland: hier niet opgeleverd, de gekoppelde open issue bezit de oplevering | 41 |
| Alleen domein: de bouwsteen van een andere familie voert het uit, de open issue van die familie bezit de oplevering | 24 |
| Vervallen bij besluit van de projecteigenaar | 2 |
| Verval voorgesteld in de geïnspecteerde bron, goedkeuring niet bevestigd | 1 |

Een handeling kan meer dan een opleverissue koppelen, dus de aantallen per issue hieronder overlappen. Elke niet-opgeleverde handeling houdt een open gekoppelde issue; er is geen duplicaatissue aangemaakt. Het acceptatiepad van #14 is eind-tot-eind bewezen in [ledentoegang](member-access.nl.md): nodig een lid uit, beperk de toegang van dat lid, trek een sessie in.

## Sessies

Actieve sessies en hun details bekijken, een geselecteerde sessie beëindigen, alle in aanmerking komende sessies van een account beëindigen, persoonlijke sessies bekijken, een of alle andere persoonlijke sessies beëindigen, en lokaal of overal afmelden zijn opgeleverd in `member_access.py` ([#48](https://github.com/TOAOsanjay/Manage-Next/issues/48)), aangetoond door `tests/test_member_access.py`. Sessieregistraties aanmaken, lezen en verwijderen in de eigen sessieopslag van de oplossing zijn door dezelfde bouwsteen opgeleverd: een sessie is gebonden aan de geauthenticeerde identiteit, de huidige sessie kan niet administratief worden beëindigd en expliciet afmelden blijft beschikbaar.

Verlopen sessie- en efemere identiteitstoestand opschonen is deels: verval wordt afgedwongen wanneer een pagina wordt gelezen en wanneer een besluit wordt genomen, terwijl de achtergrondtaak die verlopen registraties verwijdert niet is opgeleverd en in #48 blijft. Een selectie van meerdere sessies in een keer beëindigen en sessieactiviteit bijwerken zijn niet opgeleverd en blijven in #48, samen met nauwkeurige rapportage van gedeeltelijke mislukking over afzonderlijke bovenstroomse opslagen, die een enkele oplossingsmap niet kan modelleren. De huidige begrensde operatorsessie bekijken is niet opgeleverd en blijft in #48. Afmelden van een begrensde operatorsessie is alleen domein: de deelnamebouwsteen voert het uit onder [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138).

## Uitnodigingen voor medewerkers

Openstaande medewerkeruitnodigingen bekijken, een medewerker uitnodigen en een openstaande uitnodiging intrekken zijn opgeleverd in `member_access.py` ([#88](https://github.com/TOAOsanjay/Manage-Next/issues/88)), aangetoond door `tests/test_member_access.py`. Een uitnodigingstoken is willekeurig, wordt eenmalig getoond, alleen als digest bewaard, gebonden aan de uitgenodigde identiteit, eenmalig bruikbaar en vervallend; de tests oefenen verval, misvormde, onbekende, herhaalde en vreemde tokens, en intrekking.

Ongebruikte medewerkeruitnodigingen laten vervallen is deels: verval wordt afgedwongen bij lezen en bij besluiten, terwijl de bewaaropschoning in #88 blijft. Een uitnodiging opnieuw verzenden via een expliciete berichtengrens, begrensde medewerkerverbindingen bekijken en lokaal een medewerkertoegangsverzoek voorbereiden zijn niet opgeleverd en blijven in #88.

## Accounts en rollen

Een account blokkeren, een account deblokkeren, een begrensde rol toekennen en een begrensde rol intrekken zijn opgeleverd in `member_access.py` ([#82](https://github.com/TOAOsanjay/Manage-Next/issues/82)), aangetoond door `tests/test_member_access.py`. Beperken is een geauditeerde rol-en-statusovergang; blokkeren beëindigt de sessies van dat lid en weigert nieuwe, zelfbeperking wordt geweigerd en de laatste actieve eigenaar kan niet worden gedegradeerd of geblokkeerd.

Een account aanmaken of oplossen is deels: verzilveren maakt een lidmaatschap aan voor een identiteit die de oplossing al kent, terwijl administratief aanmaken en oplossen in #82 blijven. Gekoppelde medewerkers en apparaten bekijken is deels: de ledenlijst met rol en status is opgeleverd, apparaatdetail niet. Accounts bekijken en filteren, accountrollen, adressen en sessies bekijken, een administratieve rol toekennen, administratieve toegang intrekken, een gekoppeld apparaat intrekken en een beschermde accountopzoeking voor aanmelden oplossen zijn niet opgeleverd en blijven in #82.

## Persoonlijk profiel en activiteiten

Het profiel van het aangemelde account bekijken, de persoonlijke weergavenaam of taal wijzigen en recente persoonlijke activiteiten bekijken zijn opgeleverd in `personal_profile.py` en `account_preferences.py` ([#122](https://github.com/TOAOsanjay/Manage-Next/issues/122), gesloten), aangetoond door `tests/test_personal_profile.py` en `tests/test_account_preferences.py`. Samenvattingen voor gekoppelde beheerde bereiken lezen is alleen domein en blijft bij de open [levenscyclus van een begrensd object](https://github.com/TOAOsanjay/Manage-Next/issues/72). Verlopen accountadreswijzigingsverzoeken opschonen is niet opgeleverd; het koppelt #122 en [#52](https://github.com/TOAOsanjay/Manage-Next/issues/52) en blijft bij de open #52. Een gesloten opleverissue is een link naar een opgeleverde synthetische mogelijkheid, geen claim dat elke gekoppelde handeling is opgeleverd.

## Accountherstel

Een accountadreswijziging aanvragen, bevestigen en verwijderen, een extra persoonlijk adres aanvragen, bevestigen en verwijderen, de authenticatiefactor van een ander account resetten, de factorstatus van een ander account bekijken, en accounts bekijken die vereiste sterke factoren missen zijn niet opgeleverd. Alle negen blijven in [#83](https://github.com/TOAOsanjay/Manage-Next/issues/83), dat een goedgekeurd herstelbeleid vereist voordat een productie-herstelpad wordt geactiveerd.

## Persoonlijke authenticatiefactoren

Persoonlijke passkeys bekijken, inschrijven, hernoemen en verwijderen, een authenticator inschrijven en uitschakelen, een tweede factor in- en uitschakelen, persoonlijke herstelcodes vervangen, een recente-authenticatieuitdaging voltooien, persoonlijke beveiligingsgebeurtenissen bekijken, en een verouderde begrensde authenticator uitschakelen zijn opgeleverd in de Rust-native addon `rust/crates/addon-factors` (binary `mn-factors`, [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107)), aangetoond door `tests/test_auth_factors.py` en `cargo test -p addon-factors`, en gedocumenteerd in [persoonlijke authenticatiefactoren](auth-factors.nl.md). Inschrijving is geverifieerd: een passkey activeert pas na een synthetische attestatie-ronde en een authenticator pas na een actuele TOTP-code, dus een ongeverifieerd credential telt voor niets. Gevoelige wijzigingen vereisen een bevestiging en recente authenticatie via de herauthenticatiehaak van de gateway; de laatste sterke factor die het goedgekeurde beleid vereist kan niet worden verwijderd of uitgeschakeld; cross-accountwijzigingen worden geweigerd en vastgelegd; hersteelmateriaal en inschrijfgeheimen worden precies één keer getoond; en het persoonlijke journaal legt gebeurtenissen zonder geheimen vast, met verlopen codes, intrekking en foutpaden lokaal getest. Het uitschakelen van de verouderde begrensde authenticator wordt gedeeld met [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130), dat de begrensde aanmeldceremonies houdt. De herauthenticatiehaak die `member_access.py` van de lokale gateway gebruikt is geen factorbeheerceremonie en levert op zichzelf niet de step-up-handeling op. Dit blok is Rust-native (fase 2 van de Rust-herfundering): de implementatie leeft in de geïsoleerde addon-crate en er bestaat geen Python-module.

## Aanmelden en herstelprocedures

Een aanmeldcode aanvragen en verzilveren, aanmelden met een authenticator, een herstelcode of een passkey, een tweede-factoraanmelduitdaging voltooien, aanmelden met een begrensde authenticator of een begrensde herstelcode, toegestane aanmeldhints bekijken, een legitieme account-naar-bereik aanmeldoverdracht verzilveren, een werkruimte van het aangemelde account openen, verlopen authenticatiecodes en rate-limitregistraties opschonen, een ondertekende rolhint voor navigatie verzilveren, een gedeelde authenticatielimiet toepassen, en tijdelijke authenticatietoestand opslaan, lezen en consumeren zijn opgeleverd in de geïsoleerde Rust-addon `rust/crates/addon-signin` (binair `mn-signin`, [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130)), aangetoond door `tests/test_signin.py` en de cargo-tests van de addon, en vastgelegd in [aanmeldprocedures](signin-ceremonies.nl.md); een werkruimte openen is ook gekoppeld aan [#140](https://github.com/TOAOsanjay/Manage-Next/issues/140). Alle twintig zijn fictief en lokaal: uniforme weigeringen en hints op oplossingsniveau voorkomen het achterhalen van identiteiten, codes, challenges en overdrachten zijn eenmalig en verlopen, één gedeelde snelheidslimiet bewaakt elk credentialpad, sessies zijn `SameSite=Strict`-cookies achter een Origin-controle, en elke oplossing houdt zijn eigen toestandsopslag en per-boot-ondertekensleutel, zodat niets de oplossingsgrens overschrijdt. Destructief onderhoud (purge, consume) vereist een getypt bevestigingswoord plus een scrypt-wachtzin van de beheerder. De activeringspoort legt een identiteitseigenaar plus goedgekeurde beleids- en besluitreferenties vast; de referenties zijn nooit de goedkeuring zelf, die open blijft in #41/#42.

Een verouderde aanmeldlink afhandelen zonder een sessie aan te maken is door dezelfde addon opgeleverd als één uniform veilig 410-antwoord voor elke link-id, zonder configuratieveld dat iets kan heractiveren; het verval zelf blijft een voorstel waarvan de goedkeuring niet is bevestigd en heractivering vereist nog steeds een expliciet besluit. Het afhandelen van verouderde begrensde authenticatorinschrijving is niet geïmplementeerd en de goedkeuring van dat verval blijft onbevestigd.

Zes handelingen zijn alleen domein onder [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138): een begrensde operatoraanmelding aanvragen en verzilveren, afmelden van een begrensde operatorsessie, een identiteitsmatchsuggestie afwijzen, een deelnemeridentiteit herstellen, een deelnemerherstelcode uitgeven en een identiteitsoverdracht tussen apparaten uitgeven.

## Persoonlijke gegevensexport en -verwijdering

Een export van eigen accountgegevens aanvragen en ophalen, de export op de achtergrond produceren en verlopen exportresultaten opschonen zijn niet opgeleverd en blijven in [#51](https://github.com/TOAOsanjay/Manage-Next/issues/51). Een aanvrager informeren over een exportuitkomst is alleen domein onder [berichtbezorging met sjablonen](https://github.com/TOAOsanjay/Manage-Next/issues/165).

Een bevestigingscode voor accountverwijdering aanvragen, verwijdering bevestigen en inplannen, een geplande verwijdering annuleren, verschuldigde verwijdering op de achtergrond uitvoeren en een geplande verwijderherinnering sturen zijn niet opgeleverd en blijven in [#52](https://github.com/TOAOsanjay/Manage-Next/issues/52). Vijftien handelingen zijn alleen domein: het verwijderen van supportaanvragergegevens, een feedbackinzending en abonnementsgegevens wordt uitgevoerd binnen de support-, feedback- en communicatiebouwstenen onder het gegevensrechtenbeleid van #52; het plannen en herstellen van versiegebonden inhoud hoort bij [back-up- en hersteluitvoering](https://github.com/TOAOsanjay/Manage-Next/issues/146); het exporteren, verwijderen en aanvragen van deelnemergegevens, het opschonen en verwijderen van uitnodigingsgegevens, het exporteren en verwijderen van apparaatgegevens, het verwijderen van een eigen deelnemersbericht en het verwijderen van persoonlijke auteurlabels horen bij [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138); een aanvrager informeren over verwijdering of weigering hoort bij [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165).

## Federatief aanmelden

Federatieconfiguratie en verificatiesleutels ontdekken, een federatief aanmeldverzoek autoriseren en een eenmalige federatieautorisatiecode uitwisselen zijn niet opgeleverd. Alle drie blijven in [#133](https://github.com/TOAOsanjay/Manage-Next/issues/133), en de integratie blijft uitgeschakeld tot eigenaarschap, sleutels en beleid zijn goedgekeurd.

## Begrensd lidmaatschap

Begrensde objectleden bekijken, toevoegen en verwijderen zijn deels: het oplossingseigen lidmaatschapsregister `memberships.py`, aangetoond door `tests/test_memberships.py`, bekijkt leden, voegt ze toe en verwijdert ze, wijzigt rollen met bevestiging en recente authenticatie, beëindigt relaties bij verwijdering en weigert toegang tussen oplossingen. [#140](https://github.com/TOAOsanjay/Manage-Next/issues/140) houdt het goedgekeurde toegangsbeleid, geverifieerd lidmaatschap, bescherming tegen verlies van de laatste vereiste eigenaar, en de door het lid geautoriseerde voorbereidingsreferentie en kalenderherinnering, die niet zijn opgeleverd. De begrensde mogelijkheden van het aangemelde account bekijken is deels: `member_access.py` toont de eigen rol en status van de aanvrager, terwijl het bredere mogelijkheidoppervlak in #140 blijft.

## Ingangen voor bevoorrecht aanmelden

Primaire bevoorrechte aanmelding via een begrensde identiteitsconnector voltooien, een noodfactoruitdaging van de ingang voltooien, een eenmalige noodherstelcode verzilveren, de beveiligingsstatus van de beschermde ingang bekijken, goedgekeurd machine-identiteitsverkeer doorgeven, noodmateriaal van de ingang genereren of roteren, en de authenticatie-isolatie van de ingang sonderen zijn niet opgeleverd. Alle zeven blijven in [#181](https://github.com/TOAOsanjay/Manage-Next/issues/181); sleutelbewaring, noodtoegangs- en machine-identiteitsbeleid zijn niet goedgekeurd en niets hier activeert een ingangspad.

## Gedelegeerde ondersteuningstoegang

Een begrensde operatorcontext openen en een gedelegeerde gebruikerscontext betreden zijn vervallen bij het [besluit van de projecteigenaar](https://github.com/TOAOsanjay/Manage-Next/issues/61). Geen van beide toegangsvormen mag worden geïmplementeerd of geactiveerd, en geen van beide is hier geïmplementeerd.

## Gevonden traceerhiaat

De inventaris legt geen handeling vast voor het verzilveren van een medewerkeruitnodiging, hoewel het acceptatiepad die vereist en de bron via die stap lidmaatschap aanmaakt. `member_access.py` implementeert de verzilvering als een eenmalige, identiteitsgebonden tokenuitwisseling met verval, en de ontbrekende regel wordt vastgelegd als traceerhiaat bij de [inventarisissue](https://github.com/TOAOsanjay/Manage-Next/issues/11) en #88. De familie is daarmee afgestemd, niet volledig getraceerd.

## Grenzen

- Geen benoemde service-eigenaar heeft een bestemming of beleidsomvang aanvaard voor een handeling in deze familie. [Service-operaties](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [securitygovernance](https://github.com/TOAOsanjay/Manage-Next/issues/42) blijven open en het aantal bevestigde benoemde verantwoordelijkheden in de inventaris blijft nul.
- De gepubliceerde aantallen in de [handelingeninventaris](operation-inventory.nl.md) zijn door dit verslag niet gewijzigd. Een opgeleverde synthetische mogelijkheid is een opleverlink, nooit een aanvaarding.
- Opgeleverde mogelijkheid is synthetisch en lokaal. Het is geen productie-identiteitsgrens en bewijst niets over uitgerold gedrag, rechten of herstel.
- `member_access.py` voegt geen tweede authenticatieopslag toe. Authenticatie blijft bij de `REMOTE_USER` en herauthenticatiehaak van de lokale gateway; de bouwsteen bewaart alleen lidmaatschap, uitnodigingsdigests en sessieregistraties.
- Het lokale bewijs is `python3 -m unittest discover -s tests -p test_member_access.py`, samen met `test_personal_profile.py`, `test_account_preferences.py` en `test_memberships.py` voor de handelingen die elders zijn opgeleverd, en `test_auth_factors.py` plus `cargo test -p addon-factors` voor het Rust-native factorenblok (bouw eerst met `cargo build --workspace` in `rust/`). Het acceptatiepad is ook in een echte browser in het Engels en Nederlands doorlopen tegen de lokale loopbackopdracht.
