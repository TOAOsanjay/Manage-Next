# Eén K3s-server uitbreiden naar drie

[English](expand.md) · [Nederlands](expand.nl.md)

Gebruik het bestaande profiel; voer `install` niet driemaal uit. De eerste server behoudt zijn datastore, token, workloads en lokale volumes. De twee nieuwe servers sluiten **één voor één** aan. In de fase met twee stemgerechtigde leden moeten beide servers online blijven. Met drie gezonde leden mag één server uitvallen. Dit repliceert geen applicatieschijven, beschermt geen lopende verzoeken en maakt de loadbalancer, hosts of het netwerk niet redundant.

## Vóór goedkeuring van kosten en clusterwijzigingen

- Noteer de oorspronkelijke server en de private IPv4-adressen, SSH-hostsleutels en unieke hostnamen van de twee nieuwe Ubuntu-servers met systemd. Begroot **per server** minstens 2 vCPU, 2 GiB RAM en een SSD, naast ruimte voor workloads, back-ups, verkeer en een onafhankelijke TCP-loadbalancer. Vraag de werkelijke providerprijs op. Deze procedure bestelt niets.
- Dit pad geldt voor de ongewijzigde vastgepinde installatie met één server (behalve de SAN voor het eindpunt), niet voor SQLite, een externe datastore, afwijkende clusteropties, nodes met meerdere adressen of vervanging van een verloren lid. Controleer vooraf of de applicatie werkt en of configuratie, Secret en persistente gegevens leesbaar zijn. Bewaar hun identificatie en verwachte waarden afgeschermd voor de vergelijking.
- Bereid een vaste DNS-naam voor die naar de loadbalancer verwijst, **niet** naar een server-IP. Gebruik TCP-passthrough op 6443 naar gereedstaande servers op 6443, aanvankelijk alleen de eerste; configureer gezondheidscontroles en de twee toekomstige backends. Alle drie de machines en de API-clients moeten dit adres kunnen bereiken. Voeg de naam toe aan `tls-san` in de K3s-configuratie van de eerste server zonder bestaande waarden te overschrijven. Is een herstart nodig, maak dan eerst een back-up en plan de onderbreking apart. Schakel TLS-verificatie nooit uit. Beperk SSH tot beheer, TCP 2379–2380 tot de servers, en TCP 6443/10250 en VXLAN op UDP 8472 tot de vereiste private peers/clients. Stel etcd en VXLAN nooit publiek open.
- Zet het **hele** bijgewerkte profiel op elke machine in `/root/manage-next-k3s`, eigendom van root en niet schrijfbaar voor anderen. Sta uitgaand HTTPS toe voor de vastgepinde installer. Installeer op de eerste server Python 3 en vertrouwde versies van `etcdctl`/`etcdutl` die passen bij embedded etcd. Verifieer SSH-toegang als root vanaf de eerste server naar de twee doel-IP’s met onafhankelijk gecontroleerde sleutels in `known_hosts`; agent forwarding is niet nodig. Laat de kubeconfig op de eerste server. Alleen het servertoken wordt over de geverifieerde verbindingen verzonden, nooit als opdrachtargument.

## Een herstelbare back-up voorbereiden

1. Voer op de eerste server `k3s etcd-snapshot save --name before-expansion` uit en zoek het **ongecomprimeerde** snapshot met `k3s etcd-snapshot ls`. Bewaar een afgeschermde kopie van dat exacte bestand en `/var/lib/rancher/k3s/server/token` buiten de node, in een map met modus `0700`, als `snapshot` en `token` (beide `0600`). Maak ook een back-up van de K3s-configuratie en de **inhoud van applicatievolumes** volgens de consistentieprocedure van de applicatie; een etcd-snapshot bevat alleen Kubernetes-status.
2. Oefen als root op een **schone, geïsoleerde herstelmachine**, nooit op het broncluster. Zet het hele profiel daar in `/root/manage-next-k3s` en gebruik dezelfde geverifieerde K3s-binary. Zet vanuit de afgeschermde back-upmap het opgeslagen servertoken **vóór de reset** klaar. K3s `v1.37.3+k3s1` controleert `server/token` onder de datamap, ook met `--token-file`. Het hulpprogramma maakt een afgeschermde kopie (`0600`) of accepteert een identiek afgeschermd token. Stopt het met een fout, ga dan niet verder; verwijder of vervang geen bestaand token. Gebruik een vertrouwde datamap onder beheer van root. Het profiel gebruikt het standaardpad hieronder; gebruik je bij deze geïsoleerde oefening een ander pad, gebruik dan hetzelfde absolute pad voor het klaarzetten, de reset en de herstart.

```sh
data_dir=/var/lib/rancher/k3s
MANAGE_NEXT_LANG=nl /root/manage-next-k3s/stage-restore-token "$PWD/token" "$data_dir" &&
    k3s server --data-dir="$data_dir" --cluster-reset --cluster-reset-restore-path="$PWD/snapshot" --token-file="$PWD/token" --secrets-encryption --disable=traefik,servicelb
```

Start daar alleen als die opdracht slaagt vanuit dezelfde shell `k3s server --data-dir="$data_dir" --token-file="$PWD/token" --secrets-encryption --disable=traefik,servicelb`, **zonder reset**. Herstel de volumeback-ups afzonderlijk. Controleer de oorspronkelijke applicatieobjecten, ontsleutel en lees een bekende Secret en lees bekende gegevens.

3. Leg pas na die controles het bewijs vast in een tweede shell **op de herstelde machine**, vanuit de afgeschermde back-upmap. Dit is bewijs van de beheerder, geen onafhankelijk ondertekende verklaring:

```sh
umask 077
uid=$(k3s kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml get namespace kube-system -o jsonpath='{.metadata.uid}') && test -n "$uid" && printf '%s %s %s\n' "$(sha256sum snapshot | cut -d' ' -f1)" "$(sha256sum token | cut -d' ' -f1)" "$uid" > restore-proof
```

Bewaar de originelen veilig buiten de node. Maak de drie bestanden afgeschermd beschikbaar op de eerste server (bijvoorbeeld `/root/verified-backup`); reserveer in `TMPDIR` ruimte voor één herstelde datastore. De controle vergelijkt token en cluster-UID, controleert beide hashes en voert tijdelijk een offline `etcdutl snapshot restore` met controlesom uit. Live gegevens worden niet teruggezet. Oefen opnieuw als de back-up of het token verandert.

## Aansluiten of hervatten

Voer `./expand` zonder argumenten uit om het plan te lezen. Gebruik **alleen op de oorspronkelijke server** na goedkeuring van hosts, back-up, eindpunt, kosten en tijdstip je eigen DNS-naam en private IP-adressen:

```sh
sudo MANAGE_NEXT_LANG=nl /root/manage-next-k3s/expand --accept-expansion api.cluster.example /root/verified-backup 10.10.0.12 10.10.0.13
```

Het commando controleert de oorspronkelijke server, de identiteit van het eindpunt, de back-up, beide doelen en het etcd-lidmaatschap voordat het de topologie vastlegt. Per lid wacht het op stemrecht, een gereedstaande node, de rechtstreeks bereikbare API en een gezonde datastore. Herhaal na een onderbreking **hetzelfde commando** met dezelfde machines en volgorde. Een geïnstalleerde dienst wordt gestart, niet opnieuw geïnitialiseerd. Zonder quorum kan de voorbereiding de API niet raadplegen: breng de al aangesloten server met zijn oorspronkelijke schijf terug online (`systemctl start k3s` op die server als de dienst is gestopt) en probeer opnieuw. Wijkt het lidmaatschap, de identiteit of het token af, stop dan en onderzoek waarom. Verwijder geen lid of gegevens en gebruik geen reset of `install` om de controle te omzeilen.

## Wat telt als uitvalbewijs?

Gebruik een **nieuw wegwerplab** met bovenstaande topologie en werkende loadbalancer. Geef de eerste server de hostnaam en NoCloud-instance-ID `mn-expand-lab-1`. Kopieer de checkout naar die server. Voer als root vóór het maken van de back-up `tests/k3s-expansion/probe seed api.cluster.example` uit. Dit maakt een applicatie, configuratie, Secret en bestand op een lokaal volume. Oefen herstel, voer de uitbreiding tweemaal uit en start `tests/k3s-expansion/probe outage api.cluster.example`. De proef vergelijkt de oorspronkelijke identiteiten, specificaties en bytes, stopt de K3s-dienst op de eerste server en maakt en leest via hetzelfde TLS-eindpunt een nieuwe ConfigMap terwijl de dienst inactief is. Daarna wordt de dienst weer gestart. Ruim het lab en de inloggegevens op. Vermeld de werkelijke topologie: samen geplaatste servers bewijzen procesuitval, geen hostuitval.

Zonder lab met drie servers kun je `tests/k3s-single-server/languages`, `tests/k3s-expansion/peer-resume`, `tests/k3s-expansion/restore-token` en `tests/k3s-expansion/rollout-diag` (Bash) en `python3 tests/k3s-expansion/datastore.py` (Linux, OpenSSL, etcd, etcdctl, etcdutl) uitvoeren. Ze toetsen taal/toestemming, een onderbroken installatie, het klaarzetten van het token op een schoon doel en de redaction-safe rollout-diagnose tegen synthetische invoer en een stub-`kubectl`; `datastore.py` toetst herstel/quorum van echte lokale etcd-processen. **Geen van deze controles bewijst Kubernetes-API-failover of een echt herstel.**

Bronnen: [K3s-lidmaatschap met embedded etcd](https://docs.k3s.io/datastore/ha-embedded), [K3s-snapshotherstel](https://docs.k3s.io/cli/etcd-snapshot).
