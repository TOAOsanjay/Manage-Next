# Manage-Next

Manage-Next wordt een generiek beheerplatform waarmee je oplossingen samenstelt uit herbruikbare bouwstenen. Een installatie moet zelfstandig werken: zonder accounts, domeinen of diensten van de oorspronkelijke applicatie.

**Status:** project gestart. Er is nog geen installeerbare release.

## Ontwikkelsessie starten

Start vanuit deze checkout met `./manage-next`. De eerste start haalt een vastgepinde versie van [Firstmate](https://github.com/kunchenguid/firstmate) op en start Oh My Pi (`omp`). Typ bijvoorbeeld: **ahoy, onderzoek de structuur van Manage-Next zonder wijzigingen te maken**. Dit is ontwikkelgereedschap, geen service die op een productie-VPS hoort te draaien.

Vereisten: Linux of macOS, Python 3, Git en een geconfigureerde `omp`. Voor workers met de standaardbackend zijn onder meer tmux en Treehouse nodig; zie de [upstream quick start](https://github.com/kunchenguid/firstmate#quick-start). Met `./manage-next --prepare` kun je de download en projectregistratie controleren zonder een model of workers te starten.

De broncode blijft hier. Firstmate krijgt per checkout een eigen werkmap onder `${XDG_STATE_HOME:-$HOME/.local/state}/manage-next/`. Daar verwijst `projects/Manage-Next` naar deze checkout; er is geen tweede projectclone. Volgende starts hergebruiken dezelfde versie en sessiestaat. De geregistreerde modus is `local-only`, zonder automatische merge of PR. Dit is een werkafspraak, geen sandbox: start als gewone ontwikkelgebruiker, zonder productiecredentials.

## Van manage-app naar bouwstenen

Migreer per gebruikershandeling, niet per map. Breng voor elke handeling de interface, API, gegevens en benodigde rechten in kaart. Neem alleen de generieke delen over. Een bouwsteen is pas zelfstandig als een tweede oplossing hem kan gebruiken zonder wijzigingen in de platformkern. Publiceer geen productieconfiguratie, klantgegevens of Git-geschiedenis van de bronapplicatie.

## Beoogde onboarding

De beheerder kiest een provider, regio en servergrootte. De onboarding toont welke middelen en rechten nodig zijn en vraagt akkoord voordat er kosten ontstaan. Na uitrol controleert het platform of de beheerder veilig kan inloggen. Bij een onderbreking moet duidelijk zijn wat al is aangemaakt en hoe de beheerder kan hervatten of opruimen.

Doelproviders: Hetzner Cloud, TransIP OpenStack, Azure, AWS en Infomaniak. De stappen voor de beheerder blijven gelijk; authenticatie en provisioning worden per provider geïmplementeerd en getest.

## Ontwerpcriteria

- Begin met een kleine installatie op één VPS. Extra diensten moeten een aantoonbare reden hebben.
- Geef deployment en dagelijks beheer afzonderlijke, minimaal benodigde rechten. Bewaar geen providersleutels in de repository, browseropslag of logs.
- Maak veilige instellingen de standaard: versleutelde verbindingen, sterke beheerdersauthenticatie en expliciete bevestiging bij onomkeerbare acties.
- Toets een release op een schone installatie én op herstel uit een back-up. Een geslaagde build is geen bewijs dat een installatie herstelbaar is.
