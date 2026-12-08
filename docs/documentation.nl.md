# Lees en exporteer een goedgekeurde documentatiemomentopname

[English](documentation.md) | Nederlands

Goedgekeurde documentatie staat los van de kenniscatalogus voor ondersteuning. De publicatiedigest identificeert de goedgekeurde momentopname en zegt niets over de actuele servicestatus of de werking van een maatregel.

## Probeer het lokaal

Gebruik de onafhankelijke voorbeelden Workshop en Library. Beide bevatten fictieve documenten. Voer deze opdrachten uit in aparte terminals en kies een tijdelijk lokaal wachtwoord wanneer daarom wordt gevraagd:

```sh
python3 documentation.py examples/workshop/documentation.json --user workshop-reader --port 0
DOCUMENTATION_LANG=nl python3 documentation.py examples/library/documentation.json --user catalog-reader --port 0
```

Open de getoonde loopback-URL en meld je aan als lezer van dat voorbeeld. Kies een document, wissel tussen Engels en Nederlands of download de gekozen vertaling als UTF-8-tekstbestand. Alleen lezers die voor die oplossing zijn vermeld, kunnen een pagina openen of een document downloaden. Antwoorden mogen niet worden gecachet; een gedownload bestand is een lokale kopie die je apart moet beheren.

## Keur een fictieve momentopname goed

Gebruik het [lezerscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), `mode: synthetic-test-only` en een unieke `scope`. Plaats de JSON-inventaris en de tekstbestanden in een privémap van de oplossing, buiten mappen die de webserver rechtstreeks aanbiedt. In de configuratie van de oplossing is `snapshot` het relatieve pad van de inventaris en legt `approved_sha256` de exacte, beoordeelde inventarisbytes vast. De inventaris moet dezelfde `scope` en een `documents`-object bevatten. Elke document-ID bestaat uit kleine ASCII-letters, cijfers en koppeltekens, begint met een letter en telt maximaal 64 tekens. Elke ID heeft een `en`- en een `nl`-vermelding met een `title` en `sha256` voor de exacte UTF-8-bytes van `<id>.<lang>.txt` naast de inventaris. Elk bestand en de inventaris zijn beperkt tot 1 MiB. Een digest identificeert bytes; alleen een vertrouwde beheerder kan die goedkeuren door de beoordeelde inventaris vast te leggen. Start de lezer opnieuw na een configuratiewijziging.

Laat alleen vertrouwde beheerders de configuratie en publicatiebestanden beheren. De lokale aanmelding is bedoeld voor oefeningen via loopback; bij WSGI-integratie moet de gateway een geauthenticeerde `REMOTE_USER` doorgeven, niet een waarde uit aanvraagheaders. Bied de bronbestanden niet apart aan en gebruik deze voorbeelden niet met echte inhoud of bij een publieke uitrol.

Een verouderde link of gewijzigde kopie geeft 409, een ontbrekend document geeft 404 en een ontbrekende of ongeldige inventaris of onleesbaar document geeft 503. Het systeem wijkt niet uit naar livebestanden of een andere publicatie. Open de lijst opnieuw om de huidige goedkeuring te volgen. Vraag de publicatiebeheerder de momentopname te controleren als die nog steeds niet beschikbaar is.

Voer de lokale controle uit met `python3 -m unittest discover -s tests -p test_documentation.py -v`.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag ondersteuning en kennis](support-family.nl.md).
