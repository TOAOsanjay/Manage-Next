# Beoordeel fictieve media voor publicatie

[English](media-review.md) | Nederlands

De wachtrij toont media-ID’s, besluitstatussen, revisies en toegestane lokale bestemmingen, maar geen rasterpixels. Een beschermd voorbeeld vereist een apart recht en nieuwe authenticatie in de terminal. Wie de wachtrij leest of een voorbeeld opent, geeft daarmee geen toestemming voor publicatie.

## Richt een oefening in

Kopieer `examples/workshop` of `examples/library` naar een privé-oefenmap. Beide hebben een ander fictief raster van 8 × 8 pixels, een eigen bereik, eigen bestemmingen en een leeg journaal. Stel `solution` in op het absolute pad naar de gekopieerde `media-review.json`. Voeg de exacte lokale accountnamen toe aan `readers` en stel `owner` bij het item in op het account dat toestemming kan geven of intrekken. Het programma gebruikt de werkelijke identiteit van het besturingssysteem, geen optie of omgevingsvariabele.

Voeg iedere beheerder toe aan `operators` met `grants` en een `credential`, aangemaakt zoals in [de lokale publicatieoefening](publications.nl.md#oefenen-met-fictieve-inhoud). Geef de eigenaar `preview` en `consent`, een ander account `preview` en `review`, en de verzender `publish`. Het recht `audit` staat uitvoer van het auditlog toe. Een lezer zonder extra rechten kan alleen de wachtrij bekijken. Houd manifesten, rasters, journalen en oefentoegangsgegevens privé: wie rechtstreeks toegang tot de bestanden heeft, kan de programmarechten omzeilen. Kopieer geen echte media naar een oefening en leg gewijzigde manifesten met toegangsgegevens niet vast in versiebeheer. Werk binnen dezelfde vertrouwde werkplekgrens als bij de lokale publicatieoefening.

Gebruik voor aparte OS-accounts een eigen groep met alleen de vertrouwde oefenbeheerders. Geef de groep leesrechten op de privébestanden en schrijfrechten in de oefenmap; zet het setgid-bit op de map zodat nieuwe journaalbestanden de groep overnemen (bijvoorbeeld mapmodus `2770`, bestanden `0640`). Gebruik geen algemene gedeelde map of map waarin iedereen kan schrijven.

## Beoordeel, verstuur of trek toestemming in

Stel voor Workshop `id=workshop-mark` en `destination=notice-board` in. Gebruik voor Library `id=library-mark` en `destination=catalog-board`. Engels is de standaard. Stel `MEDIA_REVIEW_LANG=nl` in voor Nederlandse hulp, vragen en uitkomsten. Bevestig beschermde handelingen met `BEVESTIG` (`CONFIRM` in het Engels) en voer daarna de oefenwachtzin afgeschermd in.

```sh
python3 media_review.py "$solution" list
# Eigenaar
python3 media_review.py "$solution" preview "$id"
python3 media_review.py "$solution" consent "$id" --revision 0 --destination "$destination"
# Onafhankelijke beoordelaar
python3 media_review.py "$solution" preview "$id"
python3 media_review.py "$solution" approve "$id" --revision 1 --destination "$destination"
# Verzender
python3 media_review.py "$solution" publish "$id" --revision 2
```

Een voorbeeld bekijken verhoogt de besluitrevisie niet. Toestemming geldt voor het raster dat de eigenaar heeft bekeken en voor één toegestane bestemming. De beoordelaar moet hetzelfde raster bekijken en dezelfde bestemming goedkeuren. `reject ID --revision N` legt vóór goedkeuring een onafhankelijke afwijzing vast, ook zonder toestemming. Met `withdraw ID --revision N` kan de eigenaar de gegeven toestemming beëindigen zonder het voorbeeldrecht weg te nemen. Gebruik na een conflict `list` voor de laatste revisie; herhaal een eerdere bevestiging niet zomaar. Een gewijzigd raster maakt de toestemming ongeldig voor verzending; trek de toestemming in en begin een nieuwe beoordeling met een nieuw ID. Intrekken vóór verzending blokkeert die; intrekken na lokale bezorging bewaart het ontvangstbewijs en maakt de bezorging niet ongedaan.

## Lokale uitkomst en auditlog

Gebruik in een nieuwe oefenkopie `offline-board` (Workshop) of `closed-board` (Library) om mislukking of weigering in plaats van succes te oefenen. Geen van beide levert een ontvangstbewijs op. De uitkomst wordt vastgelegd en het item kan niet opnieuw worden verzonden. De aanbieder gebruikt geen netwerk, schrijft nergens anders en verstuurt geen media; een lokaal ontvangstbewijs verwijst alleen naar een besluit dat in het oplossingsjournaal is vastgelegd.

Voer `python3 media_review.py "$solution" audit` uit met het recht `audit` om de [auditmomentopname](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1) te exporteren. De JSON-lijst bevat het openen van een voorbeeld, besluiten en bezorguitkomsten, zonder pixels, toegangsgegevens of ontvangstbewijzen. Geweigerde aanvragen en mislukte authenticatie komen niet in het journaal; mislukte of geweigerde bezorging wel. Het besloten oplossingsjournaal bewaart de besluitdetails, de digitale vingerafdruk, de gekozen bestemming en het historische ontvangstbewijs.

Afsluitcode `0` betekent succes, `1` betekent geweigerd, conflict, niet beschikbaar of niet bezorgd, en `2` betekent ongeldige argumenten of configuratie. Voer de fictieve beheertests uit met `python3 -m unittest discover -s tests -p test_media_review.py -v`.

## Gebruik een gedeelde inhoudsbibliotheek

Gebruik in de oefenkopie `shared-content.json` in plaats van `media-review.json`. Het manifest schakelt de bibliotheek in met `library: true` en gebruikt een eigen bereik en journaal. Elke oplossing bepaalt haar lezers, exacte lokale accountnamen, itemeigenaren, bestemmingen en rechten. De voorbeelden kennen standaard geen beheerrechten toe. Gebruik alleen deze voorbeeldrasters en testaccounts; de tabel beschrijft oefenbeleid, geen toestemming voor productie.

| Testrol | Rechten en grenzen |
|---|---|
| Lezer | Een account in `readers` mag `list` gebruiken en ziet metagegevens, geen inhoud. |
| Eigenaar | `preview`, `download`, `consent`, `share`, `revoke`. Alleen de eigenaar mag toestemming voor publicatie geven of het eigen item delen. |
| Onafhankelijke beoordelaar | `preview`, `review`; mag andermans item goed- of afkeuren, maar niet publiceren of downloaden. |
| Verzender | `publish`; mag alleen goedgekeurde inhoud met geldige toestemming van de huidige eigenaar versturen. |
| Archivaris | `archive`, `restore`; deze rechten zijn apart toe te wijzen. Ze geven geen toegang tot inhoud. |
| Planner | `plan`, `unplan`, `rehearse`, `reset`; alleen persoonlijk lokaal werk. |
| Ontvanger | `receive-preview`, `receive-download` of beide; de huidige eigenaar moet toegang hebben gegeven tot dit raster. |
| Auditor | `audit`; exporteert wie welke handeling uitvoerde, zonder pixels, digitale vingerafdrukken, deelbestemmingen, toegangsgegevens of ontvangstbewijzen. |

Bevestig iedere beschermde handeling in de terminal en voer opnieuw de wachtzin in. Bekijk met `list` de eigenaar, archiefstatus, het publicatiebesluit, eerdere bezorging, je eigen werkplanning en oefenuitkomst. De eigenaar ziet ook de ontvangers met wie het item is gedeeld.

* **Delen of downloaden:** Na het bekijken van het item gebruikt de eigenaar `share ID ONTVANGER` om toegang te geven tot dat raster, los van toestemming voor publicatie. `download ID` schrijft alleen rasterbytes naar de standaarduitvoer; stuur die naar een nieuw bestand in een privémap. De shell opent het uitvoerbestand al vóór bevestiging; kies een nieuwe bestandsnaam om niets te overschrijven. `revoke ID ONTVANGER` blokkeert toekomstige toegang via het deelrecht, maar trekt aparte voorbeeldrechten of al gedownloade kopieën niet in.
* **Archiveren:** `archive ID [ID ...]` vraagt bevestiging voor items die je kunt archiveren, blokkeert toegang en publicatie en trekt deelrechten in. `restore ID [ID ...]` maakt items weer actief, zonder de deelrechten te herstellen. Een bulkopdracht meldt per ID het resultaat en eindigt met code `1` als een item mislukt; geldige, ongewijzigde selecties worden wel verwerkt. Geen van beide opdrachten verwijdert inhoud of eerder auditbewijs.
* **Plannen en oefenen:** `plan ID` voegt een item toe aan je persoonlijke werkplanning. Voor `rehearse ID` moet het item in je planning staan en actueel zijn goedgekeurd voor publicatie. De oefening legt vast wat de lokale bestemming zou doen, zonder ontvangstbewijs of verzending en zonder het publicatiebesluit te wijzigen. Met `reset ID` wis je alleen je zichtbare oefenuitkomst; de audithistorie en eerder vastgelegde bezorging blijven staan. Met `unplan ID` verwijder je het item uit je planning.

Gebruik voor toestemming, beoordeling, verzending of intrekking de huidige revisie uit `list`. Archiveren, delen, plannen en oefenen verhogen die revisie ook. Het journaal moet bestaan en bij het bereik van de oplossing passen. Als opslag niet beschikbaar is, stopt elke handeling, ook downloaden. Het programma maakt nooit een vervangend journaal.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde communicatie- en moderatiehandeling, zie [het groepsverslag communicatie en moderatie](communication-family.nl.md).
