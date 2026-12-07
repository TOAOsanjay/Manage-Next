# Promotietegoeden

[English](promotional-credits.md) | Nederlands

Bekijk, maak of deactiveer promotietegoeden en controleer de inwisselingen voor één oplossing. Dit proces gebruikt fictieve transacties. Er wordt niets betaald of in het grootboek geboekt. Financieel beleid moet worden goedgekeurd vóór productiegebruik.

## Probeer beide oplossingen lokaal

Kopieer de voorbeelden voordat je wijzigingen aanbrengt. Er is geen externe dienst nodig.

```sh
sample=$(mktemp -d)
cp -R examples/library examples/workshop "$sample/"
PROMOTIONAL_CREDITS_LANG=nl python3 promotional_credits.py "$sample/library/promotional-credits.json" --user library-reader --port 8080
```

Kies bij de prompt een lokaal testwachtwoord en meld je aan op het getoonde loopbackadres. Open **Tegoed aanmaken** en maak `sample-credit` aan voor 300 in de kleinste eenheid, met één inwisseling. Kies een vervaldatum binnen de komende 30 dagen. Bevestig de voorwaarden en voer je wachtwoord opnieuw in. Open **sample-credit inwisselen** en leg een inwisseling vast voor `sample-membership`. In de **Inwisselgeschiedenis** zie je het tegoed, de transactie, het bedrag, de gebruiker en het tijdstip in UTC. Deactiveer het tegoed vanuit het overzicht; de inwisseling blijft zichtbaar.

Herhaal dit op een andere poort met `PROMOTIONAL_CREDITS_LANG=nl python3 promotional_credits.py "$sample/workshop/promotional-credits.json" --user workshop-reader --port 8081`. Dezelfde tegoedcode is daar beschikbaar: Workshop heeft een eigen register, gebruikt EUR, accepteert `sample-start` en staat een vervaldatum binnen 14 dagen toe. Met de link onderaan wissel je de taal van de huidige pagina. Meld je bij de bijbehorende oplossing aan als `library-credit-observer` of `workshop-credit-observer` om alleen-lezen-toegang te proberen.

## Configuratie en audit

- Gebruik een apart journaal en een unieke `scope` voor elke oplossing. Initialiseer een nieuw journaal expliciet met `[]`. Houd de tegoedconfiguratie, het journaal en de financiële configuratie waarnaar je verwijst in dezelfde oplossingsmap. Bij een ontbrekend of onleesbaar journaal zijn wijzigingen geblokkeerd; de geschiedenis wordt niet opnieuw leeg gestart.
- `readers` kunnen het register en de geschiedenis bekijken. `managers` kunnen tegoeden aanmaken of deactiveren. `redeemers` kunnen fictieve inwisselingen vastleggen en moeten ook lezers zijn van de financiële configuratie. Beide schrijfrechten vallen binnen `readers`. De gateway levert de vertrouwde gebruikersidentiteit en controleert het wachtwoord opnieuw bij elke wijziging. Formulieren vragen om bevestiging en een CSRF-token dat aan de gebruiker, handeling en huidige versie is gekoppeld.
- `limits` begrenst het bedrag in de kleinste eenheid, het aantal inwisselingen per tegoed en het aantal dagen tot de vervaldatum. Een tegoed vervalt op **00:00 UTC op de vervaldatum**. Na het verlopen, deactiveren of bereiken van de inwissellimiet is inwisselen niet meer mogelijk. Codes van gedeactiveerde tegoeden kunnen niet worden hergebruikt.
- Elke inwisseling telt één keer mee voor de limiet. De transactie moet in de fictieve financiële bron van deze oplossing staan, onder een categorie in `eligible_categories` vallen en minstens zo hoog zijn als het tegoed. Een transactie-ID kan per oplossing slechts één keer worden gebruikt voor een inwisseling, ongeacht de tegoedcode. De financiële bron wordt nooit gewijzigd.
- Het journaal is ook een bron voor auditregistraties: stel de [auditweergave](audit-log.nl.md) in op hetzelfde journaalpad met een eigen expliciete lezerslijst. Aanmaken, inwisselen en deactiveren worden vastgelegd met gebruiker, UTC-tijd, handeling en uitkomst. Afgewezen verzoeken en mislukte schrijfacties registreren geen geslaagde handeling en wijzigen de bestaande geschiedenis niet.
