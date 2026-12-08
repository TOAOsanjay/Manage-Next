# Register voor ondersteuningszaken

[English](support-cases.md) | Nederlands

Gebruik een besloten wachtrij per oplossing voor fictieve zaken. De wachtrij toont alleen gegenereerde zaaknummers en statussen. Open een zaak om het onderwerp, de beschrijving, behandelaar, koppelingen, notities, berichten en geschiedenis te bekijken. Een lege wachtrij betekent dat het logboek leesbaar is en geen zaken bevat. Is de wachtrij niet beschikbaar, dan kon het register het logboek niet lezen of valideren. Het accepteert geen wijzigingen totdat de bron is hersteld.

## Voer een lokale oefening uit

Kopieer vanuit de hoofdmap van de repository één voorbeeld naar een korte, besloten tijdelijke map (voor Unix-socketpaden geldt een lengtelimiet):

```sh
sample=$(mktemp -d /tmp/mn-cases.XXXXXX)
cp examples/workshop/support-cases.json examples/workshop/support-case-events.json "$sample/"
printf '%s\n' "$sample/support-cases.json"
SUPPORT_CASES_LANG=nl python3 support_case_register.py "$sample/support-cases.json" --user workshop-operator
```

Kies in de terminal een tijdelijk wachtwoord en open het getoonde loopbackadres. Meld je aan als `workshop-operator`. Gebruik de taallink om naar Engels te wisselen. Gebruik voor Library de bestanden van die oplossing, `library-operator`, een aparte map en een andere `--port`.

1. Maak twee fictieve zaken aan. Open er één, wijs een behandelaar uit deze oplossing toe en koppel de andere zaak. Voeg een interne notitie toe.
2. Wijzig de status van **Open** naar **In behandeling** en daarna naar **Opgelost**. Zet de zaak terug op **In behandeling** als het werk wordt hervat. Een pagina openen wijzigt de zaak nooit.
3. Sla een uitgaand concept op en bevestig bezorging met het huidige lokale wachtwoord. Als de ontvanger niet draait, toont de zaak **Ontvangst niet bevestigd** en markeert het register het bericht niet als bezorgd.
4. Start de ontvanger in een aparte terminal met het configuratiepad uit het installatiecommando hierboven:

   ```sh
   SUPPORT_CASES_LANG=nl python3 support_case_receiver.py /tmp/mn-cases.XXXXXX/support-cases.json
   ```

   Open de zaak opnieuw en probeer hetzelfde bericht nog eens. **Ontvangen door de lokale ontvanger** betekent dat de ontvanger het bericht heeft opgeslagen in een besloten SQLite-postvak. Er wordt niets doorgestuurd. Bij een nieuwe poging blijft de bezorgsleutel gelijk, ook na een verloren bevestiging. Bewaar het logboek en het postvak samen: een ontbrekende bevestiging bewijst niet dat het bericht niet is ontvangen.

## Bekijk termijnen en handel op verzoeken

Kies bij het aanmaken van een lokale zaak **Pauzeerbare operationele klok** of **Niet-pauzeerbare operationele klok** onder **Fictief termijnscenario**. Open de zaak en kijk bij **Termijnen van het verzoek**. Beide scenario’s starten met een operationeel uiterste tijdstip 24 uur na aanmaak en een afzonderlijke, vaste fictieve wettelijke termijn na 72 uur. Dit zijn oefenwaarden, geen beleid of uitleg van de wet. Zaken zonder scenario, ook zaken via inname door de verzoeker, tonen **Geen termijn vastgelegd**.

Met het projectrecht `deadline` kun je één keer vastleggen dat je de termijnen hebt gezien, een pauzeerbare operationele klok vóór het verstrijken pauzeren of een gepauzeerde klok hervatten. Bij elke handeling zijn een fictieve reden en het huidige lokale wachtwoord nodig. **Wacht op de klant** beschrijft de zaak, niet de klok: die status instellen of verlaten pauzeert of hervat niets. Tijdens de pauze blijft de beschikbare operationele tijd gelijk. Bij hervatting schuift alleen het operationele uiterste tijdstip op met de duur van de pauze. Hervat de klok voordat je de zaak als opgelost markeert. Geen handeling verandert de fictieve wettelijke termijn, ook niet als die tijdens de pauze verstrijkt.

De zaakgeschiedenis legt elke uitgevoerde handeling vast met uitvoerder, UTC-tijd en reden. Een herhaald of verouderd formulier voegt geen gebeurtenis toe; open de zaak opnieuw en beoordeel de actuele status. Het termijnrecht staat los van zaakbeheer en berichten. Lezers mogen binnen hun eigen project termijnen inzien, maar niet wijzigen. Verzoekers krijgen geen termijnen of redenen te zien. Deze oefening kan geen echte wettelijke verplichting opschorten of beleid goedkeuren.

## Toegang en grenzen

- `readers` mogen de wachtrij en zaakdetails in deze oplossing bekijken. `manage` mag zaken aanmaken, toewijzen, van status veranderen, koppelen en van notities voorzien. `message` mag concepten maken en na herauthenticatie expliciet verzenden of opnieuw proberen. Een zaak kan alleen worden toegewezen aan een behandelaar met `manage` in deze oplossing. Koppelingen verwijzen naar andere zaken in hetzelfde logboek.
- De lokale launcher luistert alleen op loopback. Een WSGI-gateway moet een vertrouwde `REMOTE_USER` en `manage_next.reauthenticate` leveren. Bij elke POST controleert het register de uitvoerder, handeling, zaak en versie voordat het iets opslaat. Herstart de launcher met de bijgewerkte configuratie na wijzigingen aan toegangsrechten of bestemmingen.
- De zaakgeschiedenis en het auditcompatibele logboek leggen wijzigingen, bezorgpogingen en uitkomsten vast. Houd het logboek en postvak besloten: ze bevatten fictieve zaak- en berichtteksten. Externe ontvangers, productiegegevens en onbewaakte verzending worden niet ondersteund.

## Oefen verzoekerstoegang zonder luisterende server

Gebruik de WSGI-adapter `support_intake.create_app(config_path, signing_key)` binnen hetzelfde proces met een tijdelijke privékopie van een oplossing. De adapter is niet op het zaakregister aangesloten. Maak met `secrets.token_bytes(32)` een integratiesleutel voor de test; gebruik nooit productiegegevens. Verzoeken gebruiken UTF-8 en `application/json`. Voeg `?lang=nl` toe voor Nederlandstalige antwoorden.

| Verzoek | Werking |
| --- | --- |
| `POST /intake` | Stuur `subject`, `description` en een geheime eenmalige waarde `request` (`secrets.token_hex(32)`). Zet `X-Intake-Signature` op de hexadecimale HMAC-SHA256 van `b'intake:' + scope.encode() + b':' + raw_body` met de integratiesleutel. |
| `POST /contact` | Dezelfde inhoud, zonder handtekening. De hele oplossing deelt drie pogingen per voortschrijdende minuut, inclusief ongeldige invoer en herhalingen. Het besloten bestand `.contact-window` naast het logboek bewaart de limiet bij een herstart. |
| `GET /conversation/{case}` | Stuur het ontvangen token in `Authorization: Bearer …`, nooit in de URL. Lees het oorspronkelijke verzoek, de status en het gesprek, niet de wachtrij of de geschiedenis van de behandelaar. |
| `POST /conversation/{case}` | Zelfde autorisatie; stuur `text` en een nieuw `request`-nummer (`secrets.token_hex(16)`). Gebruik bij een nieuwe poging hetzelfde nummer en dezelfde inhoud. |

Houd de eenmalige waarde bij inname net zo geheim als het token. Ontvangstbewijs kwijt? Herhaal het verzoek bij dezelfde ingang met dezelfde waarde en inhoud. Zaak en vervaltijd blijven gelijk; afwijkende inhoud geeft een conflict. De toegang duurt 24 uur. Behandelaars met `manage` kunnen deze in de zaakdetails intrekken; het oorspronkelijke verzoek herhalen herstelt de toegang niet. Een opgeloste zaak blijft leesbaar maar accepteert geen nieuwe berichten.

Maak een **Antwoord aan de verzoeker** en bevestig de lokale bezorging. Alleen na bevestigde ontvangst verschijnt dit antwoord in het gesprek. Gewone uitgaande berichten, ook na ontvangst, en interne notities blijven besloten. De wachtrij toont de ingestelde ontvanger apart van tijdstip en resultaat van de laatste lokale poging. Geen van beide is een livecontrole.

Voer `python3 -m unittest discover -s tests -p test_support_cases.py` uit voor beide taalpaden, ondertekende inname, contactlimieten en de lokale bezorgoefening. Er is geen publieke server of externe bezorging bij betrokken.

## Bewaarbeleid vooraf controleren en toepassen op een wegwerpkopie

De voorbeelden bevatten **geen bewaarbeleid en geen behandelaar met verwijderrechten**. Laat de eigenaar van de testgegevens uitdrukkelijk een bewaartermijn voor deze dienst kiezen. Voeg alleen in de privékopie `retention` toe aan de rechten van de aangewezen behandelaar en een object `retention` op het hoogste niveau van de oplossingsconfiguratie:

| Veld | Vereiste waarde |
| --- | --- |
| `scope` | De exacte scope van deze oplossing. |
| `approval` | `synthetic-test-only`: toestemming voor deze test, geen goedkeuring voor productie. |
| `days` | Een positief geheel getal voor deze test. Tel volledige perioden van 24 uur vanaf de **laatste overgang naar Opgelost**, niet vanaf de aanmaak. |
| `holds` | Lijst met zaaknummers waarvoor een juridische bewaarplicht geldt; geef uitdrukkelijk `[]` op als er geen zijn. |

Gebruik `support_retention.create_app(config_path)` binnen hetzelfde proces; de adapter is niet op een server aangesloten. Geef de aangemelde behandelaar door via de vertrouwde `REMOTE_USER`, niet via de JSON-inhoud. Wijzig de configuratie terwijl de testomgeving niet in gebruik is. Stop de lokale ontvangers en laat ze uit tot de bevestigde actie is voltooid. Beide aanroepen gebruiken `application/json`; voeg `?lang=nl` toe voor Nederlands.

1. Stuur `POST /preview` met `{"limit": 1}` (toegestaan: 1–100). Controleer het UTC-tijdstip `as_of`, de testtermijn `days` en de selectie `cases`, met de langst afgesloten zaak eerst. Het logboek vermeldt wie welke zaaknummers heeft bekeken; zaakinhoud en postvakken veranderen niet. Open zaken, zaken in behandeling, zaken met bewaarplicht en te recent opgeloste zaken vallen buiten de selectie.
2. Om **alleen** die zaken te verwijderen, stuurt dezelfde behandelaar `POST /apply` met `{"confirm": "<voorbeeld-ID>"}` en de ontvangen waarde van `preview`. Na een nieuw voorbeeld, een tussentijdse zaakwijziging of gewijzigd beleid moet je de selectie opnieuw controleren. Dezelfde voltooide actie opnieuw bevestigen selecteert nooit de volgende groep.
3. Bij een onderbreking na bevestiging zijn de zaken al ontoegankelijk. Laat de ontvanger uit, herstel zo nodig het testpostvak en herhaal **dezelfde bevestiging** om de verwijdering af te ronden. Zolang die niet klaar is, kun je geen nieuw voorbeeld opvragen. Pas na een voltooiingsbericht zijn ook de geselecteerde postvakberichten verwijderd.

Zaaktekst, reacties, conceptberichten, kopieën bij de ontvanger en toegangsgegevens van de verzoeker verdwijnen uit de huidige testopslag. Markeringen zonder zaakinhoud bewaren de berichtnummers van andere zaken en voorkomen dat een oud ontvangstbewijs opnieuw toegang geeft. Het auditlogboek bewaart zaak- en groepsnummers, uitvoerder, tijdstip en resultaat. Dit is logische verwijdering, geen veilige vernietiging van schijfgegevens of back-ups. Er is geen planner, publieke route of verwijdering in productie.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag ondersteuning en kennis](support-family.nl.md).
