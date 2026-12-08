# Manage-Next

[English](README.md) | Nederlands

Manage-Next wordt een generiek beheerplatform waarmee je oplossingen samenstelt uit herbruikbare bouwstenen. Een installatie moet zelfstandig werken: zonder accounts, domeinen of diensten van de oorspronkelijke applicatie.

**Status:** project gestart. Er is nog geen installeerbare release.

## Ontwikkelsessie starten

Start een lokale ontwikkelsessie met `./manage-next`. De eerste keer downloadt de starter de vastgepinde ontwikkelomgeving en opent hij Oh My Pi (`omp`). Typ bijvoorbeeld: **Onderzoek de structuur van Manage-Next zonder bestanden te wijzigen.** Deze omgeving is bedoeld voor je werkstation, niet voor een productie-VPS.

Je hebt Linux of macOS, Python 3, Git en een geconfigureerde `omp` nodig. Gebruik `./manage-next --prepare` om de omgeving en de projectkoppeling klaar te zetten zonder een agent te starten. Voor Orca-workers: installeer de Orca-app en CLI, en zet `orca` in `config/backend` van de lokale ontwikkelomgeving. Daarvoor is geen tmux nodig.

De starter toont standaard Engelse berichten. Gebruik `MANAGE_NEXT_LANG=nl ./manage-next` voor Nederlands.

De agent werkt met je bestaande checkout. Alleen zijn werkomgeving en sessiegegevens staan onder `${XDG_STATE_HOME:-$HOME/.local/state}/manage-next/`. Een volgende start hergebruikt die gegevens. Nieuwe installaties starten met `[local-only]`: geen pull request of automatische merge. Kies je in de bestaande regel voor `Manage-Next` in het lokale `data/projects.md` expliciet `[direct-PR]`, dan opent de worker een pull request. Alleen `[direct-PR +yolo]` geeft Firstmate ook toestemming om groen, passend werk samen te voegen. De starter verandert je keuze niet. Dit is geen sandbox: start als gewone ontwikkelgebruiker, zonder productiecredentials.

## Bijdragen

Schrijf namen, commentaar, tests, opdrachtopties en vertaalsleutels van het project in het Engels. Bied alle projectdocumentatie en gebruikersteksten in beide talen aan: standaard Engels, Nederlands op verzoek. Zet vertalingen van de starter in `locales/en.json` en `locales/nl.json`, niet in de implementatie. Voor bijdragen is er een [Nederlandstalig pull-requestsjabloon](PULL_REQUEST_TEMPLATE.nl.md).

1. Zoek eerst in [Issues](https://github.com/TOAOsanjay/Manage-Next/issues) of het onderwerp al bestaat. Vermeld bij een bug de versie, de stappen om hem te reproduceren en wat je verwachtte en zag. Beschrijf bij een voorstel voor wie het probleem speelt en waaraan je kunt zien dat het is opgelost.
2. Voeg de issue via **Projects** toe aan de [Manage-Next-roadmap](https://github.com/users/TOAOsanjay/projects/2) en houd daar de status bij. Werk op een aparte branch.
3. Bouw en test lokaal vóór elke push. Kies controles die de wijziging toetsen; gebruik geen GitHub Actions, ook niet met een eigen runner. Koppel de issue aan de pull request: `Closes #123` als de wijziging de issue afrondt, `Refs #123` voor deelwerk. Noteer de geteste commit, de commando’s, de resultaten en wat niet is getest. Werk dit na elke nieuwe push bij.
4. Laat GitHub de werkbranch na de merge automatisch verwijderen. Is een pull request zonder merge gesloten, controleer dan eerst op uniek werk en andere open pull requests die de branch gebruiken. Verwijder geen branch alleen omdat hij oud is.

### Releasebestanden publiceren

Bouw de bedoelde bestanden lokaal vanuit een schone checkout van de releasetag. Controleer inhoud en werking; toets een installeerbare release ook op een schone installatie en herstel uit een back-up. Upload alleen de geverifieerde bestanden naar [Releases](https://github.com/TOAOsanjay/Manage-Next/releases) bij diezelfde tag. Vermeld in de releasenotities wat is gecontroleerd en welke beperkingen bekend zijn.

## Projectskills

Gebruik de volledige BMAD Creative Intelligence Suite voor brainstormen en beslissingen. De brainstorming-coach gebruikt `bmad-brainstorming`; kies voor ontwerpdenken, probleemoplossing, innovatie en storytelling de bijbehorende CIS-workflow. Zie [projectskills en lokale installatie](SKILLS.nl.md) voor de meegeleverde pakketten, licenties, afhankelijkheden en optionele downloads.

## Van manage-app naar bouwstenen

Migreer per gebruikershandeling, niet per map. Breng voor elke handeling de interface, API, gegevens en benodigde rechten in kaart. Neem alleen de generieke delen over. Een bouwsteen is pas zelfstandig als een tweede oplossing hem kan gebruiken zonder wijzigingen in de platformkern. Publiceer geen productieconfiguratie, klantgegevens of Git-geschiedenis van de bronapplicatie.

**Eerste bouwsteen: [mislukte pogingen terugvinden in het auditlog](docs/audit-log.nl.md).**
Start een van de twee voorbeeldoplossingen lokaal met Python 3; een externe dienst is niet nodig.

Gebruik de [verbinding voor goedgekeurde auditbronnen](docs/audit-producers.nl.md) om gebeurtenissen uit meerdere goedgekeurde fictieve bronnen te lezen in één begrensde, afgeschermde weergave met bron- en schattingsherkomst en bewaargrenzen.

Gebruik de [bouwsteen voor back-up- en herstelstatus](docs/recovery-status.nl.md) om dekking en vastgelegde herstelproeven te bekijken zonder een herstel uit te voeren.

Gebruik [back-upuitvoering en herstelproeven](docs/backup-execution.nl.md) om een fictieve back-up te draaien en een geïsoleerd herstel te oefenen dat records en toegangsrechten bewaart.

Gebruik [operationele rapporten en trends](docs/operational-reports.nl.md) om afgesloten rapportageperiodes te bekijken, rapporten aan een lokale ontvanger te bezorgen of dagtellingen te verkennen waarbij kleine groepen afgeschermd blijven. Voor de afstemming van de groep rapportage en analyse op de handelingeninventaris en het lokale acceptatiebewijs, zie [het groepsverslag](docs/reporting-family.nl.md).

Gebruik de [financiële rapporten en gegevens voor belastingvoorbereiding](docs/financial-reports.nl.md) om fictieve cijfers over een afgesloten periode te bekijken, interne beoordeling vast te leggen en afgebakende totalen te exporteren.

Gebruik het [grootboek met fictieve gegevens](docs/financial-ledger.nl.md) om het journaal in te zien, een beginsaldo en handmatige of gesynchroniseerde boekingen vast te leggen, tegen te boeken en een periode af te sluiten.

Gebruik [promotietegoeden](docs/promotional-credits.nl.md) om tegoeden per oplossing aan te maken en te deactiveren en inwisselingen bij fictieve transacties te bekijken zonder in het grootboek te boeken.

Gebruik [kostenwaarnemingen en budgetten](docs/cost-observations.nl.md) om fictieve gemeten kosten en voorspellingen met een periodebudget te vergelijken, budgetwijzigingen vast te leggen en afgebakende resultaten te exporteren.

Gebruik het [leveranciersregister](docs/supplier-register.nl.md) om contracteinddatums te controleren, gekoppelde risico- en kostengegevens te bekijken en operationele beoordelingsbesluiten vast te leggen.

Voor de afstemming van de groep financiën, kosten en leveranciers op de handelingeninventaris en het lokale acceptatiebewijs, zie [het groepsverslag](docs/finance-family.nl.md).

Gebruik het [risicoregister](docs/risk-register.nl.md) om fictieve risico's en bewijs te bekijken, risico's te herbeoordelen en tijdelijke acceptatie vast te leggen.

Gebruik [bewaring van kwetsbaarheidsmeldingen](docs/vulnerability-disclosure.nl.md) om het gewenste disclosurebeleid, ontvangerverificatie, de ondertekende publicatie en de verwerking van beschermde rapporten als afzonderlijk bewijs te houden, waarbij de bewaring pas opent na activering door de maatregeleigenaar.

Voor de afstemming van de groep beveiligingsbeleid, risico en audit op de handelingeninventaris en het lokale acceptatiebewijs, zie [het groepsverslag](docs/security-family.nl.md). Voor de afstemming van de groep ondersteuning en kennis, zie [haar groepsverslag](docs/support-family.nl.md).

Voor de afstemming van de groep communicatie en moderatie op de handelingeninventaris en het lokale acceptatiebewijs, zie [het groepsverslag](docs/communication-family.nl.md).

Gebruik het [alarmregister](docs/alert-register.nl.md) om een momentopname van de monitoring te bekijken en links naar incidenten te volgen zonder een van beide systemen te wijzigen.

Gebruik het [register voor operationele signalen](docs/operational-signals.nl.md) om een actueel fictief signaal expliciet te erkennen zonder een notificatie, incident of monitoringbron te wijzigen.

Gebruik het [incidentenregister](docs/incident-register.nl.md) om fictieve incidenten af te handelen, mogelijke datalekken te markeren en berichten voor lokale bezorging aan betrokkenen goed te keuren.

Voor de afstemming van de groep monitoring en incidenten op de handelingeninventaris en het lokale acceptatiebewijs, zie [het groepsverslag](docs/monitoring-family.nl.md).

Gebruik de [bouwsteen voor platformmiddelen](docs/platform-resources.nl.md) om fictieve middelen, details, gezondheid en diagnostiek van een oplossing te bekijken zonder verbinding met een actief platform.

Gebruik de [dienstencatalogus](docs/service-catalog.nl.md) om de gemelde gezondheid van een dienst te bekijken of toegang tot de goedgekeurde beheerbestemming te bevestigen.

Gebruik [plannen en limieten](docs/plans-and-limits.nl.md) om fictieve plannen te vergelijken, de gevolgen voor het huidige gebruik te bekijken en een wijziging voor één oplossing goed te keuren.

Gebruik de [kenniscatalogus voor ondersteuning](docs/support-knowledge.nl.md) om gepubliceerde artikelen te lezen en antwoordsjablonen te hergebruiken, of om ze met redactierechten te bewerken en te publiceren.

Gebruik het [register voor ondersteuningszaken](docs/support-cases.nl.md) om fictieve zaken te behandelen, verwante zaken te koppelen en lokale berichtbezorging te bevestigen.

Gebruik de [feedbackinbox](docs/feedback.nl.md) om feedback in te dienen, voorstellen te beoordelen en een menselijk besluit te onderscheiden van bewijs van oplevering.

Gebruik het [lokale proces voor dienststatus](docs/service-status.nl.md) om beide vertalingen te beoordelen voordat je een melding publiceert, een voorstel onderdrukt of een publicatie intrekt.

Gebruik het [wijzigingsdossierregister](docs/change-decisions.nl.md) om fictieve voorstellen, notities en koppelingen vast te leggen, tijdvakken te controleren en reserveren, besluiten en uitkomsten vast te leggen, en dossiers te evalueren en af te sluiten zonder wijzigingen uit te voeren.

Gebruik het [lokale publicatieproces](docs/publications.nl.md) om tweetalige teksten op te stellen, onafhankelijk te laten beoordelen en in te plannen voor een fictieve aanbieder.

Gebruik de [lezer voor goedgekeurde documentatie](docs/documentation.nl.md) om een goedgekeurde fictieve momentopname in te zien en te downloaden. De digest zegt niets over de actuele servicestatus.

Gebruik de [fictieve oefening voor campagnes en doorverwijzingen](docs/campaigns.nl.md) om teksten en doelgroep te beoordelen, toestemming via een bevestigingscode te verkrijgen, af te leveren bij een lokale testaanbieder en geaggregeerde resultaten te lezen zonder extern te versturen of beloningen uit te geven.

Gebruik de [lokale wachtrij voor mediabeoordeling](docs/media-review.nl.md) om fictieve media te beoordelen, toestemming per bestemming en onafhankelijke besluiten vast te leggen en naar een lokale testbestemming te versturen. Dezelfde toepassing kan een [gedeelde inhoudsbibliotheek](docs/media-review.nl.md#gebruik-een-gedeelde-inhoudsbibliotheek) beheren, met beschermde downloads, archivering, lokale oefeningen en intrekbare deelrechten.

Gebruik [lokale releasenotities](docs/release-notes.nl.md) om fictieve tweetalige notities met artefactbewijs te beoordelen, te publiceren en in te trekken, zonder iets uit te rollen.

Gebruik het [lokale opdrachtenregister](docs/work-requests.nl.md) om projectopdrachten in te dienen, te bekijken en te annuleren, los van goedkeuring om een fictieve controle uit te voeren.

Gebruik de [noodstop voor automatisering](docs/automation-stop.nl.md) om per oplossing een actieve, inactieve of onbekende stopstatus waar te nemen en de stop in te schakelen of op te heffen als afzonderlijke, bevestigde handelingen die fictieve automatisering weigeren zolang de stop actief is.

Gebruik [herstel van vastgelopen uploads](docs/upload-recovery.nl.md) om de fictieve vastgelopen uploads van een oplossing te bekijken, ze opnieuw in de wachtrij te zetten voor een lokaal hervatting, of ze onomkeerbaar af te voeren onder een goedgekeurd bewaarbeleid.

Gebruik [goedgekeurde gegevensbewaring](docs/data-retention.nl.md) om het goedgekeurde bewaarschema van een oplossing toe te passen op de fictieve analyse-, communicatie- en financiële gegevens: bekijk begrensde verwijderingen, respecteer juridische bewaarplichten, behoud vereiste financiële gegevens en voer onomkeerbaar af achter een getypte bevestiging en verse authenticatie.

Gebruik [bestuurde oplossingsonboarding](docs/solution-onboarding.nl.md) om een via de oplossing geconfigureerd onboardingproces over fictieve stappen te volgen: controles van vereisten, herpogingen met behoud van voortgang, expliciete afronding, goedgekeurde overslagregels en gevoelige stappen achter een getypte bevestiging en verse authenticatie - nooit verward met verificatie- of publicatiebesluiten.

Gebruik het [persoonlijke profiel en activiteitenoverzicht](docs/personal-profile.nl.md) om je weergavenaam te wijzigen en je eigen recente activiteiten te bekijken.

Gebruik [accountvoorkeuren](docs/account-preferences.nl.md) om je interfacetaal en optionele meldingen te kiezen zonder de weergave van je apparaat te wijzigen.

Gebruik de [notificatie-inbox](docs/notification-inbox.nl.md) om fictieve notificaties te openen en afzonderlijk of op alle pagina’s als gelezen te markeren, zonder incidenten te bevestigen of wijzigingen goed te keuren.

Gebruik het [uitnodigingenregister](docs/invitation-register.nl.md) om fictieve uitnodigingen te bekijken en geplande herinneringen te pauzeren of hervatten zonder berichten naar genodigden te sturen.

Gebruik het [lidmaatschapsregister](docs/memberships.nl.md) om fictieve leden, rollen en partnerrelaties per oplossing te beheren; rolwijzigingen vereisen bevestiging en een verse wachtzin, verwijdering beëindigt de relaties van een lid en een hergebruikt ID begint een nieuw lidmaatschap.

Gebruik het [verificatiebesluitenregister](docs/verification-decisions.nl.md) om fictieve verificatiegoedkeuringen en -weigeringen vast te leggen en tijdelijke uitzonderingen te verlenen; besluiten vereisen bevestiging en een verse wachtzin, en een verlopen uitzondering staat niets toe.

Gebruik de [begrensde partnerhandelingenwerkruimte](docs/partner-operations.nl.md) om fictieve partnermandaten, ruimte- en groepstoewijzingen, apparaatkoppeling, scherm- en fysieke-besturingscommando's, incidenten en beoordeelde dienstoverdrachten te beheren; begrensde handelingen vereisen een actief mandaat met de juiste bevoegdheidsklasse en ruimtescope, elke wijziging vereist bevestiging en een verse wachtzin, offline apparaten worden als niet beschikbaar vastgelegd en vastgelegde commando's activeren nooit fysieke besturing.

Gebruik [beschermde begrensde inhoudsinname](docs/content-ingestion.nl.md) om fictieve clients te koppelen, begrensde chunksgewijze uploads naar goedgekeurde bestemmingen te hervatten, mislukte inname in quarantaine te plaatsen en goedgekeurde externe imports vast te leggen; een lokaal ontvangstbewijs bewijst lokale afronding, nooit dat inhoud elders is bewaard, en integratiereferenties blijven uitgeschakeld tot het beleid is goedgekeurd.

Gebruik [ledentoegang](docs/member-access.nl.md) om een fictief lid uit te nodigen, de toegang van dat lid te beperken en sessies in te trekken, waarbij elke weigering zichtbaar is bij het volgende verzoek.

Voor de afstemming van de groep identiteit, uitnodigingen en sessies op de handelingeninventaris en het lokale acceptatiebewijs, zie [het groepsverslag](docs/identity-family.nl.md).

Gebruik voor de vroege meting van de eerste waarde het [proefprotocol en lokale bewijs](docs/first-value.nl.md). Onafhankelijke observatie op een geïnstalleerd platform staat nog open.

## Beoogde onboarding

De beheerder kiest een provider, regio en servergrootte. De onboarding toont welke middelen en rechten nodig zijn en vraagt akkoord voordat er kosten ontstaan. Na uitrol controleert het platform of de beheerder veilig kan inloggen. Bij een onderbreking moet duidelijk zijn wat al is aangemaakt en hoe de beheerder kan hervatten of opruimen.

Doelproviders: Hetzner Cloud, TransIP OpenStack, Azure, AWS en Infomaniak. De stappen voor de beheerder blijven gelijk; authenticatie en provisioning worden per provider geïmplementeerd en getest.

Gebruik de [provider-onboarding-CLI](onboarding/README.nl.md) om resources te beoordelen, uitrol goed te keuren, de eerste login te verifiëren en op te ruimen.

Lees vóór je een VPS bestelt het [K3s-plan voor één server, de installatie-instructies en de lokale poduitvaltest](profiles/k3s-single-server/README.nl.md).

## Rust-herfundament

Het goedgekeurde TOAO-ontwerp herbouwt het platform in Rust als geïsoleerde addons op een stabiele kern, met Kubernetes als productkern. De eerste begrensde spike (poorten G0+G1) bewijst het patroon op het auditlog-blok: de Cargo-workspace in `rust/`, de `mn`-addon-binary en de additieve testharness-adapter. De Python-acceptatiesuite blijft de rechter. Zie [het Rust-spikerecord](docs/rust-spike.nl.md) voor bouwopdrachten, de addon-contractvoorbereiding en de grenzen.

## Ontwerpcriteria

- Begin met een kleine installatie op één VPS. Extra diensten moeten een aantoonbare reden hebben.
- Geef deployment en dagelijks beheer afzonderlijke, minimaal benodigde rechten. Bewaar geen providersleutels in de repository, browseropslag of logs.
- Maak veilige instellingen de standaard: versleutelde verbindingen, sterke beheerdersauthenticatie en expliciete bevestiging bij onomkeerbare acties.
- Toets een release op een schone installatie én op herstel uit een back-up. Een geslaagde build is geen bewijs dat een installatie herstelbaar is.
