# K3s op één VPS

[English](README.md) · [Nederlands](README.nl.md)

## Vóór je de server bestelt

Voer `profiles/k3s-single-server/plan` uit op je werkstation. Engels is de standaard; stel `MANAGE_NEXT_LANG=nl` in voor Nederlands. Reserveer minstens 2 vCPU en 2 GiB RAM voor K3s, extra capaciteit voor workloads en een SSD voor etcd.

Het control plane en de workloads delen één server. Als een pod uitvalt, kan een andere gezonde replica achter dezelfde Service nieuwe verzoeken afhandelen; een lopend verzoek kan mislukken. Als de VPS uitvalt, vallen **alle** replica’s weg. Het control plane, de netwerkverbinding en de lokale schijf hebben geen van alle een redundante tegenhanger. Kies dit profiel niet als je hoogbeschikbaarheid op nodeniveau nodig hebt.

## Installeren of hervatten

1. Bekijk het plan vóór je akkoord geeft voor uitrol of kosten. Provisioning, de firewall en de eerste SSH-login horen bij de provideronboarding, niet bij dit profiel. Sta inkomend SSH alleen toe vanaf het beheeradres; houd de clusterpoorten afgeschermd.
2. Draag via een geverifieerde SSH-verbinding de **hele profielmap** over, inclusief `messages` en `locale/`, naar een schone Ubuntu-server (amd64 of arm64) met systemd, curl en uitgaand HTTPS. Bescherm de overgedragen map tegen wijzigingen door anderen voordat je deze als root gebruikt.
3. Voer **op die server** vanuit de map `sudo ./install --accept-single-node` uit. Gebruik `sudo MANAGE_NEXT_LANG=nl ./install --accept-single-node` voor Nederlands. De installer controleert de vastgepinde K3s-binary en het upstream installatiescript met SHA-256. Herhaal na een onderbreking hetzelfde commando op dezelfde node. Verwijder de datastore of het servertoken niet.
4. Controleer via SSH met `sudo k3s kubectl get nodes` of er één server `Ready` is. Houd de beheerkubeconfig en het servertoken op de node; kopieer ze niet naar de onboarding.

Dit profiel start één embedded-etcd-lid in plaats van SQLite. Later kunnen servers aan **hetzelfde** cluster worden toegevoegd zonder conversie van de datastore. Uitbreiding vereist een back-up en een stabiel API-eindpunt; dit profiel voert de uitbreiding niet uit.

## Lokaal toetsen

Gebruik Linux met Bash, `qemu-system-x86_64`, `qemu-img`, `xorrisofs`, curl, coreutils, 4 GiB gastgeheugen en ruimte voor een tijdelijke VM. KVM is optioneel. De VM heeft uitgaand HTTPS nodig voor K3s en containerimages. Voer vanaf de projectroot uit:

```sh
image="${TMPDIR:-/tmp}/noble-server-cloudimg-amd64.img"
curl -fL 'https://cloud-images.ubuntu.com/noble/20261017/noble-server-cloudimg-amd64.img' -o "$image"
tests/k3s-single-server/languages
MANAGE_NEXT_LANG=nl tests/k3s-single-server/run "$image"
```

De eerste controle vergelijkt vertaalsleutels, beide handleidingen en daadwerkelijke CLI-uitvoer. De tweede controleert de hash van de basisimage en start vanaf een wegwerpschijf zonder doorgestuurde hostpoorten, SSH-sleutels of bestaande kubeconfig. In de VM wordt het profiel tweemaal geïnstalleerd; daarna starten twee HTTP-replica’s en wordt de Service bevraagd terwijl één pod wordt verwijderd. Door `cordon` blijft de vervanger `Pending`: alleen de overlevende pod kan antwoorden. Na `uncordon` moeten weer twee replica’s klaarstaan. Let op `GESLAAGD mn-k3s-podtest` en exitcode 0. Alleen de gedownloade basisimage blijft behouden. Gebruik `MANAGE_NEXT_LANG=nl` voor een Nederlandstalige proef; uitvoer van externe tools blijft ongewijzigd.
