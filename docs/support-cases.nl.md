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

## Toegang en grenzen

- `readers` mogen de wachtrij en zaakdetails in deze oplossing bekijken. `manage` mag zaken aanmaken, toewijzen, van status veranderen, koppelen en van notities voorzien. `message` mag concepten maken en na herauthenticatie expliciet verzenden of opnieuw proberen. Een zaak kan alleen worden toegewezen aan een behandelaar met `manage` in deze oplossing. Koppelingen verwijzen naar andere zaken in hetzelfde logboek.
- De lokale launcher luistert alleen op loopback. Een WSGI-gateway moet een vertrouwde `REMOTE_USER` en `manage_next.reauthenticate` leveren. Bij elke POST controleert het register de uitvoerder, handeling, zaak en versie voordat het iets opslaat. Herstart de launcher met de bijgewerkte configuratie na wijzigingen aan toegangsrechten of bestemmingen.
- De zaakgeschiedenis en het auditcompatibele logboek leggen wijzigingen, bezorgpogingen en uitkomsten vast. Houd het logboek en postvak besloten: ze bevatten fictieve zaak- en berichtteksten. Externe ontvangers, productiegegevens en onbewaakte verzending worden niet ondersteund.

Voer vanuit de hoofdmap van de repository de gerichte tests uit: `python3 -m unittest discover -s tests -p test_support_cases.py`.
