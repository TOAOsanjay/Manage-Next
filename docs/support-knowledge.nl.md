# Ondersteuningskennis lezen en beheren

[Nederlands] | [English](support-knowledge.md)

Zoek een kennisartikel of open een antwoordsjabloon en kopieer de tekst voor hergebruik. De catalogus verstuurt geen berichten. Redacteurs kunnen een item toevoegen of wijzigen en de doelgroep en publicatiestatus kiezen. Vóór het opslaan zijn zowel Engelse als Nederlandse teksten verplicht.

## Probeer de twee fictieve oplossingen

Kopieer vanuit de projectmap de voorbeelden naar een tijdelijke map, zodat wijzigingen de ingecheckte voorbeelden niet aanpassen:

```sh
samples=$(mktemp -d)
cp -R examples/workshop examples/library "$samples/"
KNOWLEDGE_LANG=nl python3 knowledge.py "$samples/workshop/knowledge.json" --user workshop-editor
```

Kies bij de prompt een tijdelijk wachtwoord en meld je aan op het getoonde loopbackadres. Open **Antwoord over een andere werkbank**, bewerk beide vertalingen, kies **Klant** en **Gepubliceerd** en sla het item op. Lees de Engelse versie via de taallink. Start voor de klantweergave een tweede instantie op een andere poort met de afzonderlijke identiteit `workshop-customer`:

```sh
python3 knowledge.py "$samples/workshop/knowledge.json" --user workshop-customer --port 8081
python3 knowledge.py "$samples/library/knowledge.json" --user catalog-editor --port 8082
```

Start elke instantie in een afzonderlijke terminal. Library heeft eigen items en rechten, waaronder `catalog-customer`. Gebruik `--port 0` voor een vrije poort, `KNOWLEDGE_LANG=nl` voor Nederlandstalige hulp en de Nederlandse startpagina, en Ctrl+C om de server te stoppen. Gebruik de lokale starter alleen op een vertrouwd werkstation; stel hem niet bloot via een proxy of tunnel.

## Oplossingscontract (versie 1)

Het manifest gebruikt dezelfde versie, naam, leesrechten en mapgrens als de [auditbouwsteen](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1). Het veld `knowledge` wijst naar een afzonderlijk UTF-8 JSON-bestand binnen de oplossingsmap. `internal_readers` is een deelverzameling van `readers`; `editors` is een deelverzameling van `internal_readers`.

| Recht | Zichtbare items | Kan opslaan |
| --- | --- | --- |
| Alleen lezer | Gepubliceerde klantitems | Nee |
| Interne lezer | Gepubliceerde klantitems en interne items | Nee |
| Redacteur | Gepubliceerde items en concepten voor beide doelgroepen | Ja |

De catalogus is een JSON-object met stabiele item-ID's als sleutels (1–64 kleine letters, cijfers of koppeltekens, beginnend met een letter of cijfer). Elk item heeft `kind` (`article` of `template`), `audience` (`internal` of `customer`), `status` (`draft` of `published`) en `content` met een `en`- en een `nl`-object. Elke taal heeft een `title` (maximaal 120 tekens) en een `body` (maximaal 4.000 tekens) in platte tekst nodig. `{}` is een lege catalogus.

Gebruik bij uitrol een vertrouwde gateway die TLS en authenticatie afhandelt en WSGI `REMOTE_USER` doorgeeft aan `knowledge.create_app(config_path)` op het hoofdpad van de origin. Browserheaders kunnen geen toegang verlenen. `GET /` en `GET /api/knowledge` gebruiken hetzelfde beleid voor lijsten en details via `?id=…`: `403` bij gebrek aan toegang en `404` voor een item dat de lezer niet mag zien. Voeg `lang=nl` toe voor Nederlands. JSON bevat alleen de gekozen vertaling; een onbeschikbare catalogus geeft `503`, geen lege lijst. `GET /edit` en `POST /edit` vereisen redactierechten. Het formulier bevat een CSRF-token dat aan de identiteit, het item en de catalogusversie is gekoppeld. Gelijktijdige wijzigingen via de app worden na elkaar opgeslagen; open het bewerkscherm opnieuw als de catalogus intussen is gewijzigd. Geef alle WSGI-workers van dezelfde oplossing hetzelfde veilig gegenereerde `csrf_secret` (minstens 32 willekeurige bytes, buiten de repository) en hetzelfde absolute manifestpad. De lokale starter genereert een afzonderlijk geheim per proces.

Houd het manifest en de catalogus buiten statische webmappen. Geef de app schrijfrechten in de catalogusmap om atomair op te slaan en houd manifest en catalogus onder vertrouwd lokaal beheer. Gebruik afzonderlijke oplossingsmappen en geef de app beheer over de catalogus; wijzig het bestand niet extern terwijl de app aan het opslaan is. Maak een back-up van het catalogusbestand om wijzigingen te bewaren.

## Lokaal controleren

```sh
python3 -m unittest discover -s tests -p test_knowledge.py -v
```

De tests toetsen beide afzonderlijke fictieve catalogi, beide talen, hergebruik van sjablonen, wijzigingen in publicatiestatus, weigeringen bij ontbrekende rechten en CSRF, verouderde wijzigingen en onbeschikbare bronnen. Ze gebruiken geen klantgegevens, berichtensysteem, clouddienst of VM.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag ondersteuning en kennis](support-family.nl.md).
