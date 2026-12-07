# Lokale releasenotities beoordelen en publiceren

[English](release-notes.md) | Nederlands

Gebruik de terminal om tweetalige notities te schrijven, door een andere operator te laten beoordelen en lokaal te publiceren of in te trekken. Een gepubliceerde notitie is **geen bewijs van uitrol**. Deze oefening kan geen release bouwen of uploaden, geen aanbieder benaderen, geen notities versturen en geen installatie uitvoeren of verifiëren.

## Een afgeschermde oefening opzetten

1. Kopieer `examples/workshop` of `examples/library` naar een afgeschermde map. Gebruik verschillende lokale OS-accounts voor de auteur en de beoordelaar. Gebruik de beoordelaar of een ander account voor publicatie en intrekking. De identiteit komt van het besturingssysteem, niet van een opdrachtoptie.
2. Neem alle oefenaccounts op in `readers` in het gekopieerde `release-notes.json`. Voeg elk schrijvend account met `grants` en een `credential`-object toe aan `operators`. De rechten zijn `author` (concept maken, bewerken, indienen), `review` (goedkeuren, afwijzen), `publish` en `withdraw`. Maak de verificatiegegevens met het [recept voor lokale publicatie](publications.nl.md). Commit het aangepaste manifest niet.
3. Geef `release-note-journal.json` modus `0600` voor inzage door één account, of `0660` in een map met modus `2770` van een aparte, vertrouwde oefengroep voor meerdere accounts. Het logboek en de bovenliggende map moeten dezelfde groep hebben; geef alleen vertrouwde operators schrijfrechten in die map. Ruwe bestanden zijn niet bedoeld voor lezers: bestandstoegang kan filters omzeilen en manipulatie mogelijk maken. Geef een algemeen publiek geen toegang tot de oefenmap of het logboek. Gebruik alleen fictieve notities, bewijsgegevens en artefacten.

Stel `solution` en `copy` in de shell van elke operator in op de paden van de gekopieerde bestanden `release-notes.json` en `release-note-copy.json`. Gebruik `tools-v1` voor Workshop en `shelf-v2` voor Library. Stel `RELEASE_NOTES_LANG=nl` in voor Nederlands. Controleer beide vertalingen en het aangekondigde besluit, typ `BEVESTIG` (`CONFIRM` in het Engels) en voer de oefenwachtzin opnieuw in zonder zichtbare invoer.

```sh
# Auteur (Workshop)
python3 release_notes.py "$solution" draft practice --release tools-v1 --copy "$copy"
python3 release_notes.py "$solution" submit practice --revision 1
# Beoordelaar, een ander account
python3 release_notes.py "$solution" review-show practice
python3 release_notes.py "$solution" approve practice --revision 2
# Publicerende operator
python3 release_notes.py "$solution" publish practice --revision 3
python3 release_notes.py "$solution" show practice
# Operator met het recht withdraw
python3 release_notes.py "$solution" withdraw practice --revision 4
python3 release_notes.py "$solution" list
```

Alleen de auteur kan een nog niet ingediend concept in de operatorweergave bekijken, bewerken of indienen. Een bewerking vervangt beide vertalingen en de releaseverwijzing en verhoogt de revisie. Na indiening kunnen operators de onveranderlijke tekst en besluitgeschiedenis bekijken met `review-list` en `review-show`. Na afwijzing of intrekking is het proces voor dat ID afgelopen. `list` en `show` tonen alleen momenteel gepubliceerde notities in de gekozen taal. Intrekking verwijdert beide talen uit die weergave, maar haalt al gelezen kopieën niet terug. Bij conflicterende besluiten moet je de notitie opnieuw bekijken en bevestigen.

## Bewijs en audit

Het manifest breidt het [toegangscontract versie 1](audit-log.nl.md) uit met `mode: synthetic-test-only`, `scope`, `evidence` en `operators`. Een afzonderlijk JSON-bewijsbestand bevat dezelfde `mode` en `scope`, en `releases` met release-ID's als sleutels. Elk record noemt een `artifact` met een pad relatief aan de oplossing, een broncommit `commit` (40 kleine hexadecimale tekens) en de verwachte `sha256` (64 kleine hexadecimale tekens). Beheer het bewijsbestand onafhankelijk van het schrijven van notities. De voorbeeldcommits zijn fictieve labels, geen echte Git-herkomstgegevens.

Indienen legt de commit en controlesom van het bijbehorende bewijs vast. Goedkeuren en publiceren vereisen hetzelfde bewijs en een huidig artefact met een overeenkomende controlesom. Bij ontbrekend of gewijzigd bewijs wordt het besluit geblokkeerd. Maak een nieuw concept als het bewijs na indiening moet wijzigen. Voor intrekking is het artefact niet nodig. De gepubliceerde weergave toont vastgelegd bewijs, geen nieuwe controle of bewijs van uitrol.

Het afgeschermde logboek bevat per vastgelegd besluit de actor, UTC-tijd, handeling en uitkomst, naast besloten procesgegevens. Het gebruikt dezelfde JSON-lijst van gebeurtenissen als de auditweergave, die alleen die vier auditvelden laat zien. Deel het ruwe logboek niet. Geweigerde, verouderde en onbevestigde pogingen wijzigen het niet.

Afsluitcode `0` betekent geslaagd, `1` geweigerd of niet beschikbaar, en `2` ongeldige opdrachtargumenten, teksten of configuratie. Voer de fictieve operatorcontroles uit met `python3 -m unittest discover -s tests -p test_release_notes.py -v`.
