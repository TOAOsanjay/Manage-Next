# Manage-Next

Manage-Next wordt een generiek beheerplatform waarmee je oplossingen samenstelt uit herbruikbare bouwstenen. Een installatie moet zelfstandig werken: zonder accounts, domeinen of diensten van de oorspronkelijke applicatie.

**Status:** project gestart. Er is nog geen installeerbare release.

## Ontwikkelsessie starten

Start een lokale ontwikkelsessie met `./manage-next`. De eerste keer downloadt de starter de vastgepinde ontwikkelomgeving en opent hij Oh My Pi (`omp`). Typ bijvoorbeeld: **Onderzoek de structuur van Manage-Next zonder bestanden te wijzigen.** Deze omgeving is bedoeld voor je werkstation, niet voor een productie-VPS.

Je hebt Linux of macOS, Python 3, Git en een geconfigureerde `omp` nodig. Gebruik `./manage-next --prepare` om de omgeving en de projectkoppeling klaar te zetten zonder een agent te starten. Voor Orca-workers: installeer de Orca-app en CLI, en zet `orca` in `config/backend` van de lokale ontwikkelomgeving. Daarvoor is geen tmux nodig.

De agent werkt met je bestaande checkout. Alleen zijn werkomgeving en sessiegegevens staan onder `${XDG_STATE_HOME:-$HOME/.local/state}/manage-next/`. Een volgende start hergebruikt die gegevens. Nieuwe installaties starten met `[local-only]`: geen pull request of automatische merge. Kies je in de bestaande regel voor `Manage-Next` in het lokale `data/projects.md` expliciet `[direct-PR]`, dan opent de worker een pull request. Alleen `[direct-PR +yolo]` geeft Firstmate ook toestemming om groen, passend werk samen te voegen. De starter verandert je keuze niet. Dit is geen sandbox: start als gewone ontwikkelgebruiker, zonder productiecredentials.

## Bijdragen

1. Zoek eerst in [Issues](https://github.com/TOAOsanjay/Manage-Next/issues) of het onderwerp al bestaat. Vermeld bij een bug de versie, de stappen om hem te reproduceren en wat je verwachtte en zag. Beschrijf bij een voorstel voor wie het probleem speelt en waaraan je kunt zien dat het is opgelost.
2. Voeg de issue via **Projects** toe aan de [Manage-Next-roadmap](https://github.com/users/TOAOsanjay/projects/2) en houd daar de status bij. Werk op een aparte branch.
3. Bouw en test lokaal vóór elke push. Kies controles die de wijziging toetsen; gebruik geen GitHub Actions, ook niet met een eigen runner. Koppel de issue aan de pull request (`Closes #nummer` als de wijziging de issue afrondt). Noteer de geteste commit, de commando’s, de resultaten en wat niet is getest. Werk dit na elke nieuwe push bij.
4. Laat GitHub de werkbranch na de merge automatisch verwijderen. Is een pull request zonder merge gesloten, controleer dan eerst op uniek werk en andere open pull requests die de branch gebruiken. Verwijder geen branch alleen omdat hij oud is.

### Releasebestanden publiceren

Bouw de bedoelde bestanden lokaal vanuit een schone checkout van de releasetag. Controleer inhoud en werking; toets een installeerbare release ook op een schone installatie en herstel uit een back-up. Upload alleen de geverifieerde bestanden naar [Releases](https://github.com/TOAOsanjay/Manage-Next/releases) bij diezelfde tag. Vermeld in de releasenotities wat is gecontroleerd en welke beperkingen bekend zijn.

## Projectskills

Gebruik de volledige BMAD Creative Intelligence Suite voor brainstormen en beslissingen. De brainstorming-coach gebruikt `bmad-brainstorming`; kies voor ontwerpdenken, probleemoplossing, innovatie en storytelling de bijbehorende CIS-workflow. Zie [projectskills en lokale installatie](SKILLS.md) voor de meegeleverde pakketten, licenties, afhankelijkheden en optionele downloads.

## Van manage-app naar bouwstenen

Migreer per gebruikershandeling, niet per map. Breng voor elke handeling de interface, API, gegevens en benodigde rechten in kaart. Neem alleen de generieke delen over. Een bouwsteen is pas zelfstandig als een tweede oplossing hem kan gebruiken zonder wijzigingen in de platformkern. Publiceer geen productieconfiguratie, klantgegevens of Git-geschiedenis van de bronapplicatie.

## Beoogde onboarding

De beheerder kiest een provider, regio en servergrootte. De onboarding toont welke middelen en rechten nodig zijn en vraagt akkoord voordat er kosten ontstaan. Na uitrol controleert het platform of de beheerder veilig kan inloggen. Bij een onderbreking moet duidelijk zijn wat al is aangemaakt en hoe de beheerder kan hervatten of opruimen.

Doelproviders: Hetzner Cloud, TransIP OpenStack, Azure, AWS en Infomaniak. De stappen voor de beheerder blijven gelijk; authenticatie en provisioning worden per provider geïmplementeerd en getest.

### Installation profile: K3s on one VPS

Run `profiles/k3s-single-server/plan` on your workstation **before** ordering a VPS. The same server runs the control plane and workloads. With healthy replicas, another pod can serve new requests; the VPS, control plane, network and local disk have no redundant counterpart.

After approval, transfer `profiles/k3s-single-server/` over a verified SSH connection to a fresh Ubuntu server with systemd, curl and internet access. **On that server**, run `sudo ./install --accept-single-node` from the profile directory. Provider provisioning, the firewall and SSH login are separate. Keep cluster ports private; over SSH, use `sudo k3s kubectl get nodes` to check for `Ready`. Do not export the admin kubeconfig or server token to onboarding.

The installer checks the pinned K3s binary and upstream installer against SHA-256 digests. Repeat the command on the same node after interruption. One embedded-etcd member, rather than SQLite, lets additional servers join the same cluster later without a datastore conversion. Expansion requires a backup and a stable API endpoint and is not part of this profile.

**Local acceptance, no cloud account.** On Linux, install Bash, QEMU (`qemu-system-x86_64`, `qemu-img`), `xorrisofs`, curl and coreutils. Allow 4 GiB of guest memory and disk space for a disposable VM. KVM is optional. From the project root:

```sh
image="${TMPDIR:-/tmp}/noble-server-cloudimg-amd64.img"
curl -fL 'https://cloud-images.ubuntu.com/noble/20261017/noble-server-cloudimg-amd64.img' -o "$image"
tests/k3s-single-server/run "$image"
```

The test verifies the image digest and boots a fresh disk without host port forwarding, SSH keys or an existing kubeconfig. The guest needs outbound HTTPS for K3s and container images. It installs the profile twice, deploys two HTTP replicas and probes their Service while deleting one pod. Cordoning the node keeps the replacement `Pending`: only the survivor can answer. After uncordoning, both replicas must become ready. Look for `PASS mn-k3s-podtest` and exit code 0. Only the downloaded base image is retained.

#### Nederlands: K3s op één VPS

Gebruik `MANAGE_NEXT_LANG=nl profiles/k3s-single-server/plan` op je werkstation **vóór** je de VPS bestelt. Dezelfde VPS draait het control plane en de workloads. Een gezonde tweede pod achter dezelfde Service kan nieuwe verzoeken overnemen; bij verlies van de VPS, het control plane of de netwerkverbinding is er geen tweede exemplaar dat die functie overneemt.

Na akkoord: lever de map `profiles/k3s-single-server/` via de geverifieerde SSH-verbinding op een schone Ubuntu-server met systemd, curl en internettoegang. Voer **op die server** vanuit de map `sudo MANAGE_NEXT_LANG=nl ./install --accept-single-node` uit. Het profiel regelt geen provider, firewall of SSH-login. Houd clusterpoorten afgeschermd; de beheerder kan via SSH met `sudo k3s kubectl get nodes` controleren of de node `Ready` is. Kopieer de beheerkubeconfig en het servertoken niet naar de onboarding.

De installer controleert de SHA-256 van de vastgepinde K3s-binary en het upstream installatiescript. Herhaal hetzelfde commando na een onderbreking op dezelfde node. Het profiel start met één embedded-etcd-lid in plaats van SQLite: een volgende stap kan servers aan **dit** cluster toevoegen zonder eerst de datastore te converteren. Dat vereist onder meer een back-up en een stabiel API-eindpunt; dit profiel voert de uitbreiding niet uit.

**Lokale acceptatie, zonder cloudaccount.** Gebruik de twee commando’s hierboven op Linux met Bash, QEMU, `xorrisofs`, curl, coreutils, ruimte voor een tijdelijke VM en 4 GiB gastgeheugen. KVM is optioneel; de VM heeft uitgaand HTTPS nodig.

De proef controleert de imagehash en start vanaf een wegwerpschijf zonder hostpoorten, sleutels of bestaande kubeconfig. In de VM installeert ze het profiel, herhaalt de installatie en start twee HTTP-replica’s. Na `cordon` verwijdert ze één pod: de vervanger blijft `Pending`, zodat alleen de overlevende pod via het Service-IP kan antwoorden. Verzoeken lopen ook tijdens de verwijdering. Na `uncordon` moeten weer twee replica’s klaarstaan. `PASS mn-k3s-podtest` en exitcode 0 betekenen dat de proef geslaagd is. De tijdelijke VM verdwijnt; de gedownloade basisimage blijft behouden.

## Ontwerpcriteria

- Begin met een kleine installatie op één VPS. Extra diensten moeten een aantoonbare reden hebben.
- Geef deployment en dagelijks beheer afzonderlijke, minimaal benodigde rechten. Bewaar geen providersleutels in de repository, browseropslag of logs.
- Maak veilige instellingen de standaard: versleutelde verbindingen, sterke beheerdersauthenticatie en expliciete bevestiging bij onomkeerbare acties.
- Toets een release op een schone installatie én op herstel uit een back-up. Een geslaagde build is geen bewijs dat een installatie herstelbaar is.
