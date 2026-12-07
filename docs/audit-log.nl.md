# Mislukte pogingen terugvinden in een auditlog

[English](audit-log.md)

Kies **Toon mislukte pogingen** om te zien wie welke handeling probeerde en wanneer. **Toon alle gebeurtenissen** wist de selectie. Kies **English** om de taal te veranderen zonder de selectie te verliezen. Namen en handelingen zijn gegevens, geen interfacetekst; ze blijven ongewijzigd.

## Een van de oplossingen starten

Voer een van deze opdrachten uit vanuit de projectroot. Gebruik twee terminals als je beide oplossingen tegelijk wilt starten:

```sh
python3 auditlog.py examples/workshop/solution.json --user workshop-reader
python3 auditlog.py examples/library/solution.json --user catalog-reader --port 8081
```

Kies bij elke wachtwoordvraag een ander tijdelijk wachtwoord. Open het getoonde loopbackadres en meld je aan met de gebruikersnaam en het wachtwoord van dat proces. Stop het met Ctrl+C. De starter slaat geen inloggegevens op en is uitsluitend bedoeld voor een vertrouwd werkstation. Stel hem niet bloot via een proxy of tunnel. Beide oplossingen bevatten uitsluitend fictieve gebeurtenissen.

Engels is de standaardtaal van de starter en de pagina. Vraag Nederlandstalige hulp op met `AUDITLOG_LANG=nl python3 auditlog.py --help`. Zet `AUDITLOG_LANG=nl` vóór een van de startopdrachten voor Nederlandstalige vragen, foutmeldingen en een Nederlandstalige startpagina. Kan de starter de poort niet openen, gebruik dan `--port 0` om een beschikbare poort te kiezen. Kan het wachtwoord niet afgeschermd worden ingevoerd, start dan opnieuw in een interactieve terminal.

## Wat is losgemaakt?

| Onderdeel | Bestaande beheerhandeling | Herbruikbare afspraak |
| --- | --- | --- |
| Interface | Selecteer mislukte pogingen in de lijst; wis de selectie om terug te keren. | Eén toegankelijke tabel, nieuwste eerst. Als niets voldoet, meldt de pagina dat er geen mislukte pogingen zijn gevonden. |
| API | De lijstaanvraag geeft het filter door; de server selecteert de bijbehorende regels. | `GET /api/events` geeft een JSON-lijst. Voeg `?outcome=failed` toe voor alleen mislukte pogingen. Pagina en API gebruiken dezelfde selectie. |
| Gegevens | Het log levert tijdstip, actor en handeling. De bron herkent fouten aan toepassingsspecifieke actienamen. | Elke oplossing levert een gebeurtenissenbestand. Elke regel bevat `time` in UTC (`YYYY-MM-DDTHH:MM:SSZ`), `actor`, `action` en een expliciet `outcome` (`failed` of `success`). Alleen deze velden komen in het antwoord. |
| Autorisatie | De server vereist een aangemelde beheerder om het platformlog te lezen. | Beide routes controleren de aangemelde identiteit tegen de `readers` van de oplossing vóór het openen van het bestand. Dat geeft alleen leesrecht. Een aangemelde gebruiker zonder dat recht krijgt `403`. |

Een derde oplossing heeft alleen een eigen `solution.json` en gebeurtenissenbestand nodig. Stel `name`, `readers` en `events` in (het pad is relatief aan de configuratie). Bescherm beide bestanden met lokale bestandsrechten. De bouwsteen leest per aanvraag één kleine JSON-momentopname; hij verzamelt geen gebeurtenissen en verwerkt geen onbegrensde logstromen. Een ontbrekend of ongeldig bestand geeft `503`, geen leeg resultaat.

Voor integratie geeft `auditlog.create_app(config_path)` een WSGI-applicatie terug. De host moet TLS en authenticatie regelen en zelf `REMOTE_USER` instellen. Vertrouw nooit een door de browser opgegeven identiteitsheader. Exporteren en schrijven zijn niet beschikbaar.

## Lokaal toetsen

```sh
python3 -m unittest discover -s tests -p test_auditlog.py -v
```

De tests volgen in beide oplossingen de links voor filteren, taalkeuze en herstel van de selectie. Ze controleren de gefilterde API-uitkomst, de scheiding tussen lezers, het onderscheid tussen geen treffers en een onleesbare bron, en gelijkwaardige meldingen en opdrachtregeluitvoer in beide talen. Een broninstallatie, netwerkaccount of installatie van Python-pakketten is niet nodig.
