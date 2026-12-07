# Apparaatmeldingen

[English](device-notifications.md) | Nederlands

Open in **Accountvoorkeuren** de pagina **Apparaatmeldingen beheren**. Je ziet alleen goedgekeurde fictieve apparaten voor het aangemelde account. Vink voor een apparaat het toestemmingsvakje aan en kies **Apparaat registreren**. Registratie verstuurt niets. Optionele tests staan uit totdat je een minimale ernst opslaat. Die voorkeur filtert geen verplichte tests over beveiliging of accounttoegang voor een geregistreerd apparaat.

Kies **Lokale test uitvoeren** om alle geregistreerde apparaten op de gekozen ernst te testen. Je ziet per apparaat of de lokale ontvanger de test heeft bevestigd, of de ernstvoorkeur de test heeft overgeslagen, of dat er geen bevestiging kwam. Een bevestiging komt van de lokale ontvanger, niet van een echt apparaat. Met **Registratie intrekken** verwijder je de registratie en ernstvoorkeur van dat apparaat en stop je latere tests. Daarmee haal je een al overgedragen test niet terug en wijzig je geen verplichte accountmeldingen.

## Probeer het lokaal

Kopieer vanuit de hoofdmap van de repository het Workshop-voorbeeld naar een tijdelijke map en start de voorkeurenpagina:

```sh
trial=$(mktemp -d)
cp -R examples/workshop "$trial/"
ACCOUNT_PREFERENCES_LANG=nl python3 account_preferences.py "$trial/workshop/account-preferences.json" --user workshop-member --port 0
```

Kies een tijdelijk wachtwoord en meld je aan op het getoonde loopbackadres. Stel in een andere terminal `trial` in op dezelfde map en start één lokale ontvanger:

```sh
ACCOUNT_PREFERENCES_LANG=nl python3 device_notification_receiver.py "$trial/workshop/account-preferences.json" workshop-phone
```

Registreer `workshop-phone` en `workshop-tablet` en voer een verplichte test uit. De telefoonontvanger toont een JSON-bevestiging; de pagina meldt dat de tablet niets heeft bevestigd. Sla **Waarschuwing** op voor de telefoon en voer een test met **Informatie** uit om het filter te zien. Trek de registratie voor de telefoon in en voer nog een verplichte test uit om te controleren dat de telefoon niet meer in de resultaten staat. Je kunt via de taallink naar Engels schakelen. Stop beide processen voordat je de tijdelijke kopie verwijdert.

## Stel een oplossing in

Het manifest voor accountvoorkeuren kan het onderdeel `device_notifications` bevatten met twee velden: `state`, een afzonderlijke JSON-bestandsnaam in de oplossingsmap, en `accounts`, een lijst van maximaal vier fictieve apparaat-ID’s per account met toegang. Elk ID is uniek binnen de oplossing, bevat 1–24 kleine ASCII-letters, cijfers of koppeltekens en begint met een letter of cijfer. Hergebruik een ID niet voor een ander apparaat. Zonder deze configuratie is er geen apparaatpagina of bezorgroute.

Geef alleen vertrouwde beheerders en lokale bouwstenen schrijfrechten in de oplossingsmap. Laat het statusbestand bij de eerste start weg; de bouwsteen maakt het bij de eerste wijziging met beperkte rechten aan. De lokale bestemming is `device-<id>.sock` in die map. De ontvanger accepteert alleen een vast fictief testbericht voor het ingestelde ID. De bouwsteen accepteert of bewaart geen provider-URL’s, abonnementsgegevens of echte apparaattokens. Er is geen extern transport of automatische herhaling. Dit is een lokale acceptatieproef, geen koppeling voor live pushmeldingen.

```sh
python3 -m unittest discover -s tests -p test_device_notifications.py
```
