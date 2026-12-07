# Eén Ubuntu-node uitrollen

[English guide](README.md)

Engels is standaard. Gebruik `export MANAGE_NEXT_LANG=nl` voor Nederlandstalige hulp, inventaris, bevestigingen, herstel en de installatie op de node. OpenTofu, SSH en providers gebruiken hun eigen taal. Neem de bevestigingstekst op het scherm exact over.

De CLI is voor één beheerder op Linux/macOS, niet voor een gedeelde backend. Gebruik Python ≥3.9, OpenTofu ≥1.9 en <2, OpenSSH, `tar`, een eigen beheer-IPv4 en een **publieke RSA-sleutel van minstens 3072 bits**. De privésleutel blijft in je lokale agent. Kies een officiële Ubuntu 24.04-cloudimage, minimaal 2 vCPU/2 GiB en voldoende SSD voor je workloads. Gebruik bij voorkeur een leeg, apart facturabel project. Het profiel van #5 moet beschikbaar zijn in `profiles/k3s-single-server`; met `--profile PAD` kun je een vertrouwde, apart uitgecheckte versie gebruiken. `prepare` kopieert het profiel voor deze installatie; `plan` en `install` daarvan zijn uitvoerbare code.

## Provider kiezen

Gebruik `onboarding/onboard.py --state "$STATE" prepare PROVIDER --region REGIO --size GROOTTE --admin-ip BEHEER_IPV4 --public-key /pad/admin.pub` met de extra opties uit de tabel. Gebruik een **nieuw pad buiten Git** op een versleutelde schijf. Maak een beveiligde back-up van deze hele map; maak bij een onderbreking geen nieuwe installatie aan. Controleer het doelaccount en de actuele prijzen in de providerconsole. De CLI is geen prijscalculator.

| PROVIDER | Extra opties en bestaande middelen | Deploymentrechten en mogelijke kosten |
|---|---|---|
| `hetzner` | `HCLOUD_TOKEN` uit het bedoelde lege project; `--region` is een **locatie** zoals `fsn1` | Projecttoken read/write (geen accountbeheer); server inclusief OS-schijf, primaire IPv4, verkeer; firewall en SSH-key worden beheerd. |
| `transip` | `--cloud PROFIEL --project-id PROJECT_ID --image-id UBUNTU_UUID`; clouds.yaml met projectcredentials; regio uit catalogus, niet de availability zone. Bestaand publiek `net-public`. | Projectrechten Nova/Glance/Neutron en Cinder: image/flavor/netwerk lezen, VM, keypair, security group/regels en 32-GiB-bootvolume beheren. VM, volume, IPv4, verkeer. [Providerhandleiding](https://www.transip.eu/knowledgebase/5561-getting-started-with-transip-openstack) |
| `infomaniak` | Dezelfde opties, eigen clouds.yaml-profiel, project, regio en Ubuntu-image; bestaand publiek `ext-net1`. | Nova/Glance/Neutron binnen het project; instance met lokale flavorschijf, IPv4, verkeer. [Providerhandleiding](https://docs.infomaniak.cloud/tutorials/terraform/first_instance/) |
| `azure` | `--subscription-id UUID --resource-group GROEP --image-version VASTE_VERSIE`. Gebruik `az login` of tijdelijke workloadidentiteit. Bestaande lege resourcegroep, Compute en Network **vooraf** geregistreerd; x86-64-size voor `Canonical:ubuntu-24_04-lts:server`. | VM- en netwerkbeheer begrensd tot deze resourcegroep, lezen van images/sizes. VM, OS-disk (32 GiB Standard SSD), Standard IPv4 en verkeer. CLI maakt een eigen VNet, subnet, NIC en NSG; verwijdert nooit de resourcegroep. |
| `aws` | `--account-id 12_CIJFERS --subnet-id SUBNET --image-id AMI`; regionale Canonical Noble-AMI met architectuur van de size. Bestaand publiek subnet met internetgateway én route. Gebruik tijdelijk `AWS_PROFILE`/rol. | EC2 Describe plus beheren/taggen van één instance, EBS-rootdisk, gekoppelde ENI, keypair en security group in de bedoelde VPC. VM, 32 GiB gp3, tijdelijke publieke IPv4 en verkeer. Geen Elastic IP/NAT-gateway of nieuwe VPC. |

Deploymentcredentials komen via de provider, niet via `--public-key`, `.tfvars`, logs of de VM. Schakel SDK-debuglogging uit. Voor dagelijks beheer heeft `ubuntu` alleen SSH + lokale sudo nodig, geen cloudrol. Publiceer nooit de state, plannen, kubeconfig of inhoud van je agent. Wijzig de gekopieerde configuratie en het profiel niet tussen akkoord en uitrol.

## Akkoord en eerste login

```sh
export STATE="$HOME/.local/state/manage-next-node"
onboarding/onboard.py --state "$STATE" prepare hetzner --region fsn1 --size cx23 \
  --admin-ip "$BEHEER_IPV4" --public-key "$HOME/.ssh/beheer.pub"
onboarding/onboard.py --state "$STATE" plan
onboarding/onboard.py --state "$STATE" deploy
onboarding/onboard.py --state "$STATE" status
```

`prepare` maakt alleen lokale bestanden. `plan` kan plugins downloaden en cloudmetadata lezen, maar past niets toe. `deploy` toont opnieuw de beschikbaarheidsgrens van #5 en het actuele resourceplan. Alleen `UITROL <installatienaam>` past **dat opgeslagen plan** toe. Geen `--yes`. De installatie is geen HA-opstelling; publieke ingress is beperkt tot TCP/22 vanaf je beheeradres. Kosten lopen vanaf provisioning, ook als login of K3s mislukt.

Haal de **publieke** Ed25519-hostkey uit het geauthenticeerde providerconsole-/seriële kanaal van precies deze VM (bijvoorbeeld `cat /etc/ssh/ssh_host_ed25519_key.pub` via de console). Ondersteunt de console alleen cloud-init-fingerprints, vergelijk `ssh-keygen -lf host.pub` onafhankelijk met die console voor deze instance. Een onbevestigde `ssh-keyscan` of eerste netwerkverbinding bewijst niets. Zonder betrouwbare verificatie: stop. Sla uitsluitend de geverifieerde publieke regel op als `host.pub`.

```sh
onboarding/onboard.py --state "$STATE" install --host-key /vertrouwd/pad/host.pub
```

De CLI gebruikt alleen de bedoelde publieke identiteit met de lokale agent, geen wachtwoord of agent forwarding. Eerst moeten strikte hostkeycontrole, SSH-login, cloud-init en `sudo -n` slagen. Pas dan gaat de profielmap over dezelfde gepinde SSH-verbinding naar een tijdelijke map; daar draait `sudo -n ./install --accept-single-node`. Het profiel controleert zelf node Ready. Na een onderbroken installatie: gebruik dezelfde state en herhaal `install`, niet `prepare`. Breng geen cloudcredentials de node op.

## Na een onderbreking of bij opruimen

1. `status` toont installatienaam, fase en adressen in state. Houd hetzelfde account/project, regio, installatiepad en back-up. Laat nooit twee beheerders tegelijk schrijven, ook niet via een kopie. Verifieer in de providerconsole dat de vorige API-operatie is afgelopen. Verwijder geen lock van een lopend proces.
2. Na een afgebroken `apply` blijft de fase `uncertain`. Opnieuw `deploy` of `destroy` is dan geblokkeerd: een API kan succes hebben gehad vóór de state het ID ontving. Vergelijk `tofu -chdir="$STATE" show` met **alle** objecten van de installatienaam in het project, inclusief gekoppelde volumes, NIC’s, IP’s en gedeeltelijk aangemaakte resources. Gebruik provider-ID’s en relaties (niet alleen namen). Importeer bevestigde eigen ontbrekende objecten met `tofu -chdir="$STATE" import RESOURCE_ADRES PROVIDER_ID` volgens het importformaat van de betreffende provider. Verwijder andermans of onzekere objecten niet. Bij verloren state: herstel eerst de back-up en reconcilieer met de console. Bij twijfel niet doorgaan.
3. Na volledige vergelijking: `onboarding/onboard.py --state "$STATE" reconcile`, bevestig de inventaris, dan opnieuw `deploy` of `destroy`. `deploy` plant alleen het ontbrekende werk; vervanging/verwijdering via deploy is geblokkeerd. Bij drift: controleer account en wijzigingen; gebruik alleen na menselijke vergelijking een apart beoordeelde `tofu plan/apply -refresh-only`. Een geslaagde login- of profielstap verandert de providerstate niet.
4. **Inclusief dataverlies**: maak eerst een benodigde backup. `onboarding/onboard.py --state "$STATE" destroy` toont het verwijderplan; alleen `VERWIJDER <installatienaam>` voert dat uit. Bij fout of onderbreking terug naar stap 1. Bewaar de map tot de controles klaar zijn.
5. Een lege state bewijst geen lege factuur. Controleer in hetzelfde account/regio na verwijdering per provider: Hetzner server, primaire IP, firewall en key; TransIP/Infomaniak instances, poorten/IP, security groups/regels, key en vooral Cinder `available`-volumes; Azure VM, managed disks, public IP, NIC, NSG, subnet en VNet in de resourcegroep; AWS terminated instance, losstaande EBS-disks, ENI, publieke adressen, SG en keypair. Controleer ook handmatig aangemaakte snapshots/back-ups en latere factuurregels. Laat bestaande subnetten, project en resourcegroep staan.

## Lokaal bewijs en grens

`onboarding/tests/plans.sh /pad/admin.pub /pad/profiel` valideert de vijf configuraties met de vastgepinde echte providerschema’s en controleert plannen met **gesimuleerde providerantwoorden**. Er is geen cloudlogin. `local-vm` is geen cloudprovider: het gebruikt een al opgestarte schone Ubuntu-VM met SSH alleen doorgestuurd naar `127.0.0.1`. `onboarding/tests/guest.sh NIEUWE_STATE POORT ADMIN.pub HOST.pub ANDERE_HOST.pub PROFIEL` test het werkelijke CLI-pad, weigering, verkeerde hostkey en de echte profielinstallatie. Gebruik hiervoor uitsluitend een aparte testagent en verwijder daarna VM, schijven en sleutels. De lokale destroy verwijdert niet zelf je emulator.

`python3 onboarding/tests/test_recovery.py` onderbreekt een lokale OpenTofu-apply na aanmaak, verifieert de blokkade tot inventariscontrole, behoud van hetzelfde resource-ID en opruimen. `python3 onboarding/tests/test_languages.py` controleert de handleidingen, taalbestanden en CLI-meldingen.

Voor een live proef: laat per provider **afzonderlijk** account/project, regio, concrete size/image/netwerk, maximaal aantal VM’s (één), duur, actueel berekende kosten inclusief schijf/IPv4/verkeer/belasting, plafond en opruimverantwoordelijke goedkeuren. Geen proef zonder prijs en toestemming. Leg voor elk goedgekeurd project een nulmeting vast, gebruik een vers profiel, onderbreek één apply, reconcilieer met fysieke ID’s, hervat, verifieer login/Ready en ruim op. Vergelijk de eindinventaris met de nulmeting én de latere factuur. Lokale groene tests bewijzen deze providerproeven niet.
