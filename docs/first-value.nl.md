# Protocol voor de eerste waarde

[English](first-value.md)

Dit protocol ondersteunt de vroege nulmeting in [roadmap #58](https://github.com/TOAOsanjay/Manage-Next/issues/58) en [PRD R03](https://github.com/TOAOsanjay/Manage-Next/issues/62). Het is niet de uiteindelijke opleveroefening met twee beheerders. Een onbekende beheerder gebruikt uitsluitend de gids; een auteur of script is geen onafhankelijke observatie.

## Meetregels (vóór de proef vastgelegd)

Start een monotone timer direct vóór het aanmaken van de lege projectmap. Stop zodra de beheerder de fictieve mislukte gebeurtenis in de draaiende oplossing ziet, niet bij het starten van het proces. Noteer werkelijke begin- en eindtijd, verstreken tijd, ervaring, taal, machine en platformversies. Meet installatie afzonderlijk, van de start tot een gezond geïnstalleerd platform; tel die tijd niet bij de eerste waarde. Is er geen geïnstalleerd platform, vermeld dat dan en claim geen geslaagde R03-proef.

Tel elke door de beheerder gestarte opdracht, bestandsbewerking, invoer van inloggegevens, navigatie of selectie als één handmatige ingreep, inclusief herhalingen. Het lezen van de gids en passief wachten tellen niet mee. Noteer elke handeling en herhaling, onderbrekingen, verrassingen en hulp; verplaats de grens niet na een overschrijding. De voorlopige ontwerpdoelen zijn maximaal 30 minuten en vijf ingrepen. Een overschrijding is een bevinding, geen reden om anders te tellen. Toets foutherstel en isolatie na het stoppen van de timer en rapporteer hun handelingen afzonderlijk.

## Lokale voorbereiding en hersteloefening

De bestaande [gids voor de auditbouwsteen](audit-log.nl.md) beschrijft het manifest, de scheiding en de starter. Begin op een vertrouwd werkstation met Python 3 met een lege map buiten deze checkout; gebruik alleen fictieve gegevens. Maak hierin `solution.json` en `events.json` volgens het contract in de gids. Neem één gebeurtenis met `failed` op en geef alleen `trial-reader` toegang. Start vanuit de repositoryroot `python3 auditlog.py /path/to/solution.json --user trial-reader --port 0`, voer afgeschermd een tijdelijk wachtwoord in, open het getoonde loopbackadres, meld je aan en kies **Toon mislukte pogingen**. Noteer de getoonde gebeurtenis. Deze loopbackstarter is geen geïnstalleerd platform of productiegateway.

Zet bijvoorbeeld na het aanmaken van de lege map de volgende fictieve gegevens in de twee bestanden:

```json
{"version":1,"name":"Trial","events":"events.json","readers":["trial-reader"]}
```

```json
[{"time":"2026-01-01T00:00:00Z","actor":"fictional","action":"trial failure","outcome":"failed"}]
```


Stop voor herstel de starter, maak de manifestversie tijdelijk ongeldig, start opnieuw en noteer de weigering. Herstel versie `1`, start opnieuw en controleer of dezelfde gebeurtenis zichtbaar is. Wijzig de bouwsteen niet om dit te herstellen. Maak voor een leesproef tussen projecten een aparte tweede oplossingsmap en identiteit; start de eerste oplossing met `--user` ingesteld op de tweede identiteit, meld je bij dat proces aan en vraag `/api/events` op. Noteer de verwachte `403`. Dit toetst de lezerscontrole van de bouwsteen, niet de scheiding van het bestandssysteem of een productie-identiteitsprovider. Stop beide processen en verwijder uitsluitend de wegwerpmappen van de proef.

Publiceer opgeschoonde observaties: actielog en aantallen, tijden, zichtbaar resultaat, fout en herstel, geweigerd verzoek, grootste waargenomen knelpunt en oplossing of bijgehouden vervolgactie. Publiceer nooit wachtwoorden, echte klantgebeurtenissen of inloggegevens. Vermeld het als de proef door een script of de auteur is uitgevoerd en laat onafhankelijke observatie open.

## Lokaal scriptbewijs

Op 2026-12-07 voerde een auteur een geautomatiseerde lokale oefening uit tegen commit `6f8804481c4edf43074179df26ec58d72080b8b2`, Linux x86-64 en Python 3.14.4. Er was geen geïnstalleerd platform of installatie betrokken. Van mapaanmaak tot een HTTP 200-pagina met de fictieve mislukte gebeurtenis duurde 0,087 seconde. Dit is scriptlooptijd, geen meting van de eerste gebruikerswaarde; handmatige ingrepen, gebruikerservaring en menselijke knelpunten zijn niet geobserveerd.

Daarna werd versie `2` geweigerd met afsluitcode 2 vóór de inlogvraag; na herstel van versie `1` gaf de pagina HTTP 200 met de gebeurtenis. Een aangemelde tweede identiteit kreeg bij een API-verzoek aan de eerste oplossing 403 zonder de gebeurtenis. Dit gebruikt de lokale starter en een aparte tweede oplossingsmap; het bewijst geen isolatie op platformniveau. Het meest zichtbare voorbereidingsobstakel is het vertalen van het contract naar twee geldige bestanden; de voorbeelden hierboven verminderen die last, maar hun effect is niet onafhankelijk gemeten. Een onbekende beheerder op een geïnstalleerd wegwerpplatform, onafhankelijke tijden en ingrepen, en het grootste *waargenomen* knelpunt met oplossing staan nog open.
