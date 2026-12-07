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
