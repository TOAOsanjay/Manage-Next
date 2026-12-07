# Plannen en limieten

[English](plans-and-limits.md) | Nederlands

Vergelijk fictieve plannen, bekijk de gevolgen voor het gebruik van één oplossing en keur een wijziging goed zonder echte gebruiksrechten aan te passen. Prijzen en bewaarbeleid vallen buiten dit proces en vereisen goedkeuring van de verantwoordelijke.

## Lokaal proberen

Kopieer vanuit de checkout de voorbeelden naar een tijdelijke map zodat de voorbeeldhistorie ongewijzigd blijft:

```sh
trial=$(mktemp -d)
cp -R examples "$trial/"
PLANS_LANG=nl python3 plans.py "$trial/examples/library/plans.json" --user library-plan-approver --port 0
```

Kies bij de prompt een tijdelijk lokaal wachtwoord. Open de getoonde loopback-URL en meld je aan met die identiteit en dat wachtwoord. Kies bij **Plannen en limieten**, **Plannencatalogus** of **Wijzigingshistorie** de optie **Plan of limieten wijzigen**. Kies **Klein**, controleer de oude limiet, de nieuwe limiet, het verschil, het gebruik en de eventuele overschrijding. Bevestig de wijziging en voer je wachtwoord opnieuw in om die goed te keuren. Library gebruikt acht plaatsen en Klein staat er vijf toe, dus het overzicht toont een overschrijding van drie plaatsen. De goedkeuring legt die overschrijding vast, maar verwijdert geen plaatsen. Na goedkeuring toont **Wijzigingshistorie** wie welke limieten wanneer heeft goedgekeurd en welk gebruik toen is beoordeeld.

Gebruik voor het onafhankelijke Workshop-voorbeeld `PLANS_LANG=nl python3 plans.py "$trial/examples/workshop/plans.json" --user workshop-plan-approver --port 0`. Beide voorbeelden lezen dezelfde catalogus; goedkeuringen gelden alleen voor de geselecteerde oplossing. De identiteiten `library-plan-reader` en `workshop-plan-reader` kunnen het overzicht, de catalogus en de historie van hun eigen oplossing bekijken, maar niets goedkeuren. Stel de werkstationserver niet via het netwerk beschikbaar.

## Een oplossing configureren

- Gebruik een aparte map per oplossing en plaats de gedeelde catalogus één mapniveau boven die mappen. Zet in `plans.json` bij `catalog` de bestandsnaam zonder `.json`. `plans` bevat de plan-ID's die deze oplossing mag gebruiken. Het catalogusbestand bevat de Engelse en Nederlandse plannamen en de limieten voor plaatsen en projecten.
- Stel een unieke `scope`, een weergavenaam (`name`) en de lokale lezers (`readers`) en goedkeurders (`approvers`) in. Elke goedkeurder moet ook lezer zijn. Laat de modus op `synthetic-test-only` staan.
- Stel `initial` in op het beginplan met de beginlimieten en `usage` op de huidige fictieve aantallen. Maak voor een nieuwe oplossing in dezelfde map het eigen `journal`-bestand aan met `[]`. De laatste goedgekeurde toewijzing komt uit de historie; cataloguslimieten veranderen deze niet automatisch. Pas bij nieuwe limieten de catalogusvermelding aan en keur daarna de nieuwe limieten goed. Pas de begintoewijzing niet aan nadat goedkeuringen zijn vastgelegd.
- Vervang configuratie- en catalogusbestanden atomair. Als de toewijzing, het geselecteerde catalogusplan of het gebruik tijdens de beoordeling verandert, open dan een nieuw impactoverzicht. Een ontbrekende of ongeldige catalogus blokkeert goedkeuring. De huidige toewijzing en historie blijven beschikbaar zolang hun bronnen beschikbaar zijn.

Voer de lokale tests uit met `python3 -m unittest discover -s tests -p test_plans.py`.
