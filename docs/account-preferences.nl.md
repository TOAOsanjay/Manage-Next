# Accountvoorkeuren

[English](account-preferences.md) | Nederlands

Kies in **Accountvoorkeuren** de interfacetaal en of je optionele productupdates wilt ontvangen. Deze instellingen volgen je account binnen deze oplossing. Verplichte meldingen over beveiliging en accounttoegang kun je hier niet uitschakelen. De lichte of donkere weergave volgt je apparaat of browser; de oplossing slaat die keuze niet op. Met de taallink wijzig je alleen de huidige pagina totdat je een taalkeuze expliciet opslaat.

## Probeer twee onafhankelijke oplossingen

Kopieer vanuit de hoofdmap van de repository de voorbeelden naar een tijdelijke map:

```sh
trial=$(mktemp -d)
cp -R examples/workshop examples/library "$trial/"
python3 account_preferences.py "$trial/workshop/account-preferences.json" --user workshop-member --port 8080
```

Kies een tijdelijk wachtwoord wanneer daarom wordt gevraagd. Open het getoonde loopbackadres en meld je aan als `workshop-member`. Schakel **Product updates** uit, kies **Save account preferences** en open de pagina opnieuw om de opgeslagen keuze te controleren.

Stel in een andere terminal `trial` in op dezelfde map:

```sh
ACCOUNT_PREFERENCES_LANG=nl python3 account_preferences.py "$trial/library/account-preferences.json" --user catalog-member --port 8081
```

Meld je aan als `catalog-member` en herhaal dit in het Nederlands. In Library staan productupdates aanvankelijk aan, ongeacht wat je in Workshop hebt opgeslagen. Start voor een tweede account een afzonderlijke lokale instantie met `workshop-guest` of `catalog-guest`. Deze proef werkt alleen via loopback en is niet bedoeld als productieauthenticatie.

## Sluit een oplossing aan

Het versie-1-manifest bevat `name`, de exacte toegangslijst `readers` en `preferences`: een relatief pad naar een afzonderlijk JSON-bestand in de oplossingsmap. Geef elk account met toegang een regel met de exacte accountidentiteit van de gateway als sleutel, met daarin `language` (`en` of `nl`) en `product_updates` (een JSON-boolean). Gebruikers kunnen geen accounts aanmaken of rechten wijzigen. Neem geen apparaatweergave of schakelaar voor verplichte meldingen op in het bestand.

Draai `account_preferences.create_app(config_path)` op het hoofdpad achter een vertrouwde TLS- en authenticatiegateway die `REMOTE_USER` in WSGI instelt. Houd het manifest en de voorkeuren buiten publieke bestandsroutes in een vertrouwde oplossingsmap. De bouwsteen heeft schrijfrechten nodig om het voorkeurenbestand in één handeling te vervangen. Voor wijzigingen is een token nodig dat de draaiende applicatie voor dat account en die versie van de voorkeuren heeft uitgegeven. Vernieuw de pagina bij een verouderd formulier of na een herstart. Als het bestand onbeschikbaar is, meldt de pagina dit en toont ze geen standaardwaarden alsof die waren opgeslagen.

Het formulier voor accountvoorkeuren slaat keuzes op zonder berichten te versturen. Als de oplossing [apparaatmeldingen](device-notifications.nl.md) inschakelt, kun je fictieve lokale tests uitvoeren op de aparte pagina **Apparaatmeldingen beheren**.

## Controleer lokaal

```sh
python3 -m unittest discover -s tests -p test_account_preferences.py
```

De tests gebruiken de voorbeelden Workshop en Library en controleren opslaan in het Engels en Nederlands, accountscheiding, oplossingsscheiding, ondertekende formulieren, verplichte meldingen en onbeschikbare opslag. Er zijn geen externe verzending, echte identiteiten, VM of uitrol nodig.
