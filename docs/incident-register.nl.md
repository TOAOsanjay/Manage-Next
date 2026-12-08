# Incidentenregister

[English](incident-register.md) | Nederlands

Maak fictieve incidenten aan en bekijk ze in het privéregister van een oplossing. Het openen van een link of het opvragen van een linkvoorbeeld erkent geen incident. Een behandelaar erkent het incident uitdrukkelijk, start het onderzoek en sluit het af met een reden bij elke stap. Een behandelaar kan ook notities toevoegen en een mogelijk datalek markeren zonder een datalek vast te stellen.

## Een lokale oefening uitvoeren

Kopieer vanuit de hoofdmap van de repository één voorbeeld naar een korte, afgeschermde tijdelijke map (Unix-socketpaden hebben een maximale lengte):

```sh
sample=$(mktemp -d /tmp/mn-inc.XXXXXX)
cp examples/workshop/incident-{register,audience,events}.json "$sample/"
INCIDENTS_LANG=nl python3 incident_register.py "$sample/incident-register.json" --user workshop-operator
```

Kies in de terminal een tijdelijk wachtwoord. Open het getoonde loopbackadres en meld je aan als `workshop-operator`. Gebruik de taallink om naar Engels te wisselen. Laat `INCIDENTS_LANG=nl` weg om in het Engels te starten. Kopieer voor het onafhankelijke Library-voorbeeld vanuit `examples/library/` en gebruik `library-operator`. Gebruik een andere map en `--port` om beide tegelijk te draaien.

1. Maak incident `sample-export` aan, voeg een notitie toe, erken het incident en start het onderzoek. Markeer een mogelijk datalek met een fictieve reden.
2. Sla een Engels en Nederlands bericht op. De vaste brontijd maakt de waarschuwing voor verouderde gegevens zichtbaar. Werk `observed_at` in de gekopieerde `incident-audience.json` bij naar de huidige UTC-tijd (`date -u +%Y-%m-%dT%H:%M:%SZ`) om een nieuwe **fictieve** waarneming te simuleren. Herlaad daarna de incidentpagina.
3. Lees beide versies en controleer de lijst met betrokkenen voordat je het bericht uitdrukkelijk goedkeurt. Het register controleert de bron opnieuw bij goedkeuring en bezorging. Een ontbrekende, ongeldige, verouderde of niet bij de oplossing horende waarneming kan geen bericht autoriseren.
4. Start in een aparte terminal één ontvanger. Gebruik het absolute configuratiepad uit `printf '%s\n' "$sample/incident-register.json"`:

   ```sh
   python3 incident_receiver.py /tmp/mn-inc.XXXXXX/incident-register.json synthetic-studio
   ```

   Bevestig met je huidige wachtwoord en verstuur het bericht. Eén ontvangst wordt bevestigd en één acceptatie blijft onbevestigd. Start een tweede ontvanger voor `synthetic-makers` en verstuur opnieuw om de bezorging af te ronden. Gebruik voor Library in plaats daarvan `synthetic-archives` en `synthetic-readers`. Elke ontvanger bewaart alleen de ingestelde taal in een lokaal `*.sock.sqlite3`-postvak. Niets wordt verder doorgestuurd. Los het incident op als de onderzoeksoefening klaar is.

## Rechten en uitkomsten

- `readers` kunnen alleen deze oplossing bekijken. `respond` mag incidenten aanmaken, noteren, overgangen uitvoeren, markeren en berichten opstellen; `review` mag een specifiek concept en de actuele betrokkenen goedkeuren; `send` mag een goedgekeurd bericht na herauthenticatie uitdrukkelijk bezorgen. De voorbeeldoperator combineert alle drie voor een lokale oefening. De aparte voorbeeldaccounts laten zien hoe je rechten beperkt. De WSGI-gateway levert een vertrouwde `REMOTE_USER` en `manage_next.reauthenticate`; de zelfstandige starter luistert alleen op loopback.
- De waarneming bevat per incident de fictieve ID's binnen de oplossing. De vertrouwde oplossingsconfiguratie koppelt elke ID aan een taal en een afzonderlijke Unix-socket binnen de oplossing. Gewijzigde betrokkenen of bezorgroutes vereisen een nieuwe beoordeling. Vóór de eerste poging wist een nieuw concept de goedkeuring; na een poging blijft de reeks gebonden aan het oorspronkelijke concept en de betrokkenen. Wijzigt de groep betrokkenen, dan stopt verdere bezorging onder die goedkeuring.
- De geschiedenis legt vast wie wat wanneer wijzigde, inclusief pogingen en bevestigingen van ontvangers. Een time-out, weigering of verloren bevestiging betekent **onbevestigd**, niet dat er niets is bezorgd. Een nieuwe poging slaat bevestigde betrokkenen over en gebruikt dezelfde sleutels voor de rest. De meegeleverde ontvanger ontdubbelt op die sleutel. Verwijder het postvak of het logboek niet zolang de bevestigingen nodig zijn. Bij een logboekfout stopt de verwerking; laad de pagina opnieuw om de vastgelegde uitkomsten te zien voor je het opnieuw probeert.
- Het JSON-logboek werkt als `events`-bron voor de auditviewer. Houd het logboek en de besloten notities binnen de oefenoplossing en voer geen echte persoonsgegevens in. Dit proces benadert geen echte betrokkenen, stelt geen datalek vast en schrijft niets naar het publieke dienststatusproces.

Voer de gerichte controles uit vanuit de hoofdmap van de repository: `python3 -m unittest discover -s tests -p test_incident_register.py`.

Voor het groepbrede acceptatiepad en de bestemming van elke vastgelegde handeling, zie [het groepsverslag monitoring](monitoring-family.nl.md).
