# Bekijk alarmen en hun monitoringsbron

[Nederlands](alert-register.nl.md) | [English](alert-register.md)

Open het alarmregister om te zien wat de monitoringsbron het laatst meldde en volg links naar gerelateerde incidenten. Dit overzicht is alleen-lezen. Het bevraagt geen monitoringdiensten en wijzigt geen alarmen of incidenten.

## Start een van beide oplossingen

Voer vanuit de projectmap een van deze opdrachten uit in een eigen terminal:

```sh
python3 alerts.py examples/workshop/monitoring.json --user workshop-reader
python3 alerts.py examples/library/monitoring.json --user catalog-reader --port 8081
```

Kies bij de prompt een tijdelijk wachtwoord en meld je aan op het getoonde loopbackadres. Stop de server met Ctrl+C. Gebruik `--port 0` om een vrije poort te kiezen, of stel `ALERTS_LANG=nl` in voor Nederlandse hulp, prompts en de startpagina. De pagina heeft ook een taallink. Gebruik deze starter alleen op een vertrouwd werkstation, niet via een proxy of tunnel. Workshop en Library lezen afzonderlijke fictieve monitoringfeeds. De incidentlinks zijn fictief en de tijdstempels liggen vast, dus het register toont de waarnemingen doorgaans als verouderd.

## Oplossingscontract (versie 1)

Elke oplossing gebruikt de versie, naam, lezersrechten en mapgrens van de [auditbouwsteen](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1). De specifieke velden voor monitoring zijn:

| Veld | Waarde |
| --- | --- |
| `adapter` | `json-monitoring`: lees een goedgekeurde monitoringwaarneming van schijf. `json-snapshot`: lees een bestaande alarmexport van schijf. |
| `alerts` | Relatief pad naar het afzonderlijke UTF-8-gegevensbestand binnen de oplossingsmap. |
| `max_age_hours` | Positief geheel aantal uren als ouderdomsgrens, inclusief. |
| `incidents` | Koppeling van incident-ID’s naar HTTPS-detailpagina’s zonder ingebedde inloggegevens. Gebruik `{}` als er geen links zijn. |
| `monitoring` | Alleen voor `json-monitoring`: `source_id` identificeert de goedgekeurde feed en `checks` koppelt goedgekeurde controle-ID’s aan weergavenamen die lezers mogen zien. |

Beide formaten gebruiken `observed_at` van de bron (UTC in het formaat `YYYY-MM-DDTHH:MM:SSZ`). De `json-monitoring`-feed levert `source_id`, `status` (`available` of `unavailable`) en `checks` (een lijst). Elke controle heeft een `id`, een `status` (`alerting`, `muted` of `ok`) en optioneel een `incident_id`. Een beschikbare waarneming moet elke goedgekeurde controle precies één keer bevatten. Een afwijkende bron-ID, bronuitval of een ontbrekende, dubbele of onleesbare goedgekeurde controle maakt het register niet beschikbaar. `alerting` wordt `firing`, `muted` wordt `silenced` en `ok` levert geen alarm op. Het register toont geen ongeautoriseerde controles of ruwe metadata zoals bronnamen, diagnostische gegevens en URL’s. De API geeft die evenmin terug.

Het bestaande `json-snapshot`-formaat levert een `alerts`-lijst. Elk alarm heeft een `name`, `state` (`firing` of `silenced`) en optioneel een `incident_id`.

In beide formaten wordt een incidentverwijzing bij een getoond alarm alleen een link als het ID in het manifest van de huidige oplossing staat. Het register vraagt de bestemming niet op en verifieert deze niet. Geef links die voor deze lezers bedoeld zijn; het incidentsysteem dwingt toegang af op de bestemming.

| Brontoestand | Betekenis |
| --- | --- |
| Actief | De actuele momentopname bevat minstens één actief alarm. |
| Gedempt | De actuele momentopname bevat alarmen, die allemaal gedempt zijn. |
| Leeg | De actuele momentopname meldt geen alarmen; dit bewijst geen gezonde toestand. |
| Verouderd | De momentopname overschrijdt de ouderdomsgrens. Regels en links tonen het laatst gemelde resultaat, niet de actuele toestand. |
| Niet beschikbaar | De momentopname kon niet worden gelezen of gevalideerd; de gezondheid is niet vast te stellen. |

Gebruik voor uitrol een vertrouwde gateway die TLS en authenticatie afhandelt en WSGI `REMOTE_USER` instelt voor `alerts.create_app(config_path)`. Zowel `GET /` als `GET /api/alerts` vereist een exacte toekenning in `readers` voordat de momentopname wordt benaderd (`403` bij weigering, `405` voor andere methoden door bevoegde lezers). Een aanvraagheader kan geen toegang geven. Laat alleen vertrouwde beheerders manifesten en mappen wijzigen en geef de app alleen leesrechten. Gebruik gescheiden oplossingsmappen en vervang momentopnamen atomair. De padcontrole is geen afscherming tegen lokale gebruikers die het bestandssysteem kunnen wijzigen.

De API gebruikt de toestandswaarden `firing`, `silenced`, `empty`, `stale` en `unavailable`. Bij `stale` bevat het antwoord `last_result`; leesbare antwoorden bevatten `observed_at` en `alerts`. Ontbrekende, onleesbare of ongeldige momentopnamen geven `503` en een lege alarmlijst met de toestand `unavailable`. HTTP `200` betekent dat de export leesbaar was, niet dat de bewaakte systemen gezond zijn.

## Controleer lokaal

```sh
python3 -m unittest discover -s tests -p test_alerts.py -v
```

De tests toetsen twee onafhankelijke feeds, weigering tussen oplossingen en afwijzing van verwisselde feeds, afscherming van brongegevens, scheiding van incidentlinks, uitval en herstel, alle vijf toestanden en de Engelse en Nederlandse weergave. Dit verifieert de lokale adapter en de afhandeling van links, niet live monitoring of incidentkoppeling in productie. Er is geen monitoringdienst of virtuele machine nodig.

Voor het groepbrede acceptatiepad en de bestemming van elke vastgelegde handeling, zie [het groepsverslag monitoring](monitoring-family.nl.md).
