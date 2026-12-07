plan_text='K3s op één VPS — één server draait het control plane én de workloads.
Reserveer minstens 2 vCPU en 2 GiB RAM voor K3s, plus ruimte voor je workloads en een SSD voor etcd. Dit profiel maakt geen providerresources aan.

Wat gebeurt er bij uitval?
• Eén pod valt weg: bij meerdere gezonde replica’s achter dezelfde Service kan een andere pod nieuwe verzoeken afhandelen. Een lopend verzoek kan mislukken.
• De VPS valt weg: alle replica’s en het control plane vallen tegelijk uit. Er is geen tweede VPS.
• Het control plane valt weg: er is geen tweede API-server of datastorelid om wijzigingen of herstel van pods over te nemen.
• De netwerkverbinding valt weg: er is geen tweede route naar de dienst. Replica’s maken lokale opslag evenmin redundant.

Dit is geen hoogbeschikbaar cluster. We starten met één embedded-etcd-lid; later kunnen servers aan hetzelfde cluster worden toegevoegd. Er worden nu geen extra nodes ingericht.
Beperk toegang tot de node vooraf met een firewall: alleen SSH vanaf het beheeradres; stel de clusterpoorten niet publiek open. Beoordeel dit plan vóór je akkoord geeft voor uitrol en kosten.'
consent_required='Geen installatie. Gebruik na akkoord: ./install --accept-single-node'
root_required='Voer de installatie uit als root op de doelnode.'
systemd_required='Een Linux-node met systemd is vereist.'
unsupported_arch='Ondersteund: amd64 of arm64.'
existing_install='Bestaande installatie aangetroffen (%s); niets gewijzigd.'
checksum_error='SHA-256 van K3s of install.sh wijkt af; installatie afgebroken.'
expansion_plan='De uitbreiding voegt twee servernodes toe aan dit cluster. Begroot per node minstens 2 vCPU, 2 GiB RAM en een SSD, naast kosten voor workloads, back-ups en de loadbalancer. Bereid een via TLS gecontroleerd API-eindpunt voor en oefen het herstel van zowel de datastore als de applicatiegegevens. Twee stemgerechtigde leden verdragen geen uitval. Drie beschermen het control plane, niet de lokale schijven of externe verbinding.
Na het lezen van de uitbreidingshandleiding en goedkeuring van de topologie en kosten:
./expand --accept-expansion API_DNS BACKUP_DIRECTORY PEER_2_IPV4 PEER_3_IPV4'
bad_seed='Voer dit als root uit op het oorspronkelijke embedded-etcd-profiel met de juiste versie.'
bad_endpoint='Het API-eindpunt moet onafhankelijk zijn van alle drie de nodes, via TLS gecontroleerd en gereed in hetzelfde cluster.'
bad_backup='Herstelcontrole mislukt. Controleer het afgeschermde snapshot, het bijbehorende token en het bewijs van geïsoleerd herstel.'
bad_restore_token='Het opgeslagen servertoken kan niet worden klaargezet. Controleer het afgeschermde back-uptoken, de schone datamap en een eventueel bestaand token; overschrijf het niet.'
bad_members='Onverwacht of ongezond etcd-lidmaatschap of afwijkende node-identiteit. Initialiseer geen nieuw cluster.'
bad_claim='Het uitbreidingsplan botst met een bestaande claim, node of gelijktijdige bewerking.'
bad_capacity='Elke nieuwe server heeft minstens 2 vCPU en 2 GiB RAM nodig, plus capaciteit voor workloads.'
expanded='Drie gezonde stemgerechtigde etcd-leden en de oorspronkelijke API-identiteit bevestigd. Voor failover is een aparte uitvaltest nodig.'
outage_pass='GESLAAGD: applicatie, configuratie, Secret en volumegegevens behouden; nieuwe ConfigMap via de vaste API geschreven en gelezen terwijl de eerste server was gestopt.'
