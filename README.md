# Manage-Next

Manage-Next wordt een generiek beheerplatform waarmee je oplossingen samenstelt uit herbruikbare bouwstenen. Een installatie moet zelfstandig werken: zonder accounts, domeinen of diensten van de oorspronkelijke applicatie.

**Status:** project gestart. Er is nog geen installeerbare release.

## Ontwikkelsessie starten

Start een lokale ontwikkelsessie met `./manage-next`. De eerste keer downloadt de starter de vastgepinde ontwikkelomgeving en opent hij Oh My Pi (`omp`). Typ bijvoorbeeld: **Onderzoek de structuur van Manage-Next zonder bestanden te wijzigen.** Deze omgeving is bedoeld voor je werkstation, niet voor een productie-VPS.

Je hebt Linux of macOS, Python 3, Git en een geconfigureerde `omp` nodig. Wil je taken parallel laten uitvoeren met de standaardbackend, installeer dan ook tmux en Treehouse. Gebruik `./manage-next --prepare` om de omgeving en de projectkoppeling klaar te zetten zonder een agent te starten.

De agent werkt met je bestaande checkout. Alleen zijn werkomgeving en sessiegegevens staan onder `${XDG_STATE_HOME:-$HOME/.local/state}/manage-next/`. Een volgende start hergebruikt die gegevens. De modus `local-only` betekent dat taken standaard geen pull request openen en wijzigingen niet automatisch samenvoegen. Dit is geen sandbox: start als gewone ontwikkelgebruiker, zonder productiecredentials.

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
