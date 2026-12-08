# Een auditlog bekijken

[English](audit-log.md)

Kies **Toon mislukte pogingen** of **Toon geslaagde pogingen** om op uitkomst te filteren. **Toon alle gebeurtenissen** wist het uitkomstfilter. Volg een handeling in de tabel om binnen het huidige filter alleen gebeurtenissen voor die handeling te zien. **Terug naar de gebeurtenissenlijst** behoudt het uitkomstfilter en wist de gekozen handeling.

Het **Gefilterd overzicht** omvat alle gebeurtenissen die aan de selectie voldoen, niet alleen de huidige pagina. Het toont het exacte aantal in de momentopname, uitgesplitst naar uitkomst. Bij een steekproef staat het geschatte aantal in de bron er apart bij. Een steekproef zonder treffers bewijst niet dat er geen passende gebeurtenissen waren.

Blader met **Vorige pagina** en **Volgende pagina** door maximaal 20 gebeurtenissen per pagina, nieuwste eerst. Gebeurtenissen met hetzelfde tijdstip behouden de volgorde uit de momentopname. Wijzigt de momentopname tijdens het bladeren, open dan de gebeurtenissenlijst opnieuw: oude pagina- en handelingslinks tonen niet stilzwijgend andere gegevens. Kies **English** om de taal te veranderen zonder de selectie te verliezen. Namen en handelingen zijn gegevens, geen interfacetekst; ze blijven ongewijzigd.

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
| Interface | Selecteer mislukte pogingen in de lijst; wis de selectie om terug te keren. | Filter op uitkomst, open een handelingsgroep, blader door de resultaten en bekijk een overzicht van de volledige selectie. |
| API | De lijstaanvraag geeft het filter door; de server selecteert de bijbehorende regels. | `GET /api/events` geeft nog steeds een vlakke JSON-lijst van vastgelegde gebeurtenissen. Voeg `?outcome=failed` toe voor alleen mislukte pogingen. Paginering, handelingsgroepen en overzichten staan op de pagina. |
| Gegevens | Het log levert tijdstip, actor en handeling. De bron herkent fouten aan toepassingsspecifieke actienamen. | Elke oplossing levert een momentopname. Elke regel bevat `time` in UTC (`YYYY-MM-DDTHH:MM:SSZ`), `actor`, `action` en een expliciet `outcome` (`failed` of `success`). Alleen deze gebeurtenisvelden komen in het antwoord. |
| Autorisatie | De server vereist een aangemelde beheerder om het platformlog te lezen. | Beide routes controleren de aangemelde identiteit tegen de `readers` van de oplossing vóór het openen van het bestand. Dat geeft alleen leesrecht. Een aangemelde gebruiker zonder dat recht krijgt `403`. |

## Contract voor de auditbouwsteen (versie 1)

Zet het UTF-8-bestand `solution.json` en de momentopname van elke oplossing in een eigen map. Workshop en Library gebruiken dezelfde bouwsteen zonder bronwijziging. Kopieer voor een nieuwe oplossing een van hun configuraties naar een nieuwe map en vul alle vier de velden in:

| Veld | Verplichte waarde |
| --- | --- |
| `version` | Het gehele JSON-getal `1`. Andere versies worden niet ondersteund. Heeft een oudere configuratie nog geen versie, voeg dan `"version": 1` toe nadat je de andere velden aan dit contract hebt getoetst. |
| `name` | Niet-lege weergavenaam. Deze verleent geen toegang en bepaalt de opslag niet. |
| `events` | Relatief pad naar de momentopname binnen de map met het configuratiebestand. Absolute paden, `..` en symbolische koppelingen die buiten die map uitkomen, worden geweigerd. |
| `readers` | Lijst met exacte, niet-lege gebruikersnamen van aangemelde gebruikers. Een lege lijst geeft niemand toegang. Er zijn geen jokertekens of standaardrechten. |

Onbekende en dubbele configuratiesleutels worden geweigerd. `auditlog.create_app(config_path)` valideert de configuratie voordat het een WSGI-applicatie teruggeeft. De lokale starter stopt bij een ongeldige of incompatibele configuratie met afsluitcode `2`, voordat hij om inloggegevens vraagt of gaat luisteren. De applicatie wijzigt geen bestanden en herlaadt de configuratie niet tijdens gebruik. Valideer bij wijzigingen aan lezers of opslag een nieuwe applicatie voordat je de draaiende instantie vervangt.

De eigenaar van de oplossing levert en actualiseert de momentopname. Geef de applicatie alleen leesrechten op het bestandssysteem, laat alleen vertrouwde beheerders de configuratie en map wijzigen, en deel geen bestanden of mappen tussen oplossingen. De padcontrole is geen afscherming tegen lokale gebruikers die het bestandssysteem kunnen wijzigen. De bouwsteen opent de momentopname pas na de toegangscontrole, leest per aanvraag één klein JSON-document en verzamelt, schrijft of exporteert geen gebeurtenissen. Een ontbrekende of ongeldige momentopname geeft een bevoegde lezer `503`, geen leeg resultaat.

Gebruik een JSON-lijst voor een volledige momentopname. Trekt de bron een steekproef met voor elke gebeurtenis dezelfde opnamekans `1/N`, gebruik dan een object met precies `events` (de lijst met vastgelegde gebeurtenissen) en `sample_every` (het gehele getal `N`, van 2 tot en met 1.000.000). Het geschatte aantal treffers in de bron is het aantal vastgelegde treffers vermenigvuldigd met `N`. Gebruik dit formaat niet voor een afgekapt log of een steekproef waarvan de opnamekans afhangt van uitkomst of handeling. De bestaande API geeft in beide gevallen alleen vastgelegde regels terug.

De host moet TLS en authenticatie regelen en zelf WSGI `REMOTE_USER` instellen. Vertrouw nooit een door de browser opgegeven identiteitsheader. Beide routes vereisen een exacte overeenkomst met `readers` en geven anders `403`; een bevoegde lezer kan alleen `GET` gebruiken.

## Lokaal toetsen

```sh
python3 -m unittest discover -s tests -p test_auditlog.py -v
```

De tests volgen links voor filters, taalkeuze, paginering en handelingen in twee onafhankelijke oplossingen met fictieve gebeurtenissen. Ze toetsen stabiele volgorde, tellingen over meerdere pagina’s, de aanduiding van schattingen, weigering tussen oplossingen, verouderde links, ongeldige momentopnamen en de bestaande API. Ze controleren ook dat een ongeldige of incompatibele configuratie een draaiende instantie ongemoeid laat en dat de starter in beide talen foutmeldingen geeft. Een netwerkaccount of installatie van Python-pakketten is niet nodig.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag beveiligingsbeleid, risico en audit](security-family.nl.md).
