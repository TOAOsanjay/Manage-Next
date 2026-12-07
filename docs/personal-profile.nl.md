# Persoonlijk profiel en activiteiten

[English](personal-profile.md) | Nederlands

Gebruik **Mijn account** om je weergavenaam te wijzigen en je eigen recente activiteiten te bekijken. Je aanmeldidentiteit verandert niet als je je weergavenaam wijzigt. Vanuit dit scherm kun je geen accounts beheren, aanmeldgegevens wijzigen of toegang herstellen.

## Probeer twee onafhankelijke oplossingen

Kopieer vanuit de hoofdmap van de repository de voorbeelden naar een tijdelijke map. Zo wijzigen opgeslagen namen de ingecheckte voorbeelden niet:

```sh
trial=$(mktemp -d)
cp -R examples/workshop examples/library "$trial/"
python3 personal_profile.py "$trial/workshop/personal-profile.json" --user workshop-member --port 8080
```

Kies bij de prompt een tijdelijk wachtwoord. Open het getoonde loopbackadres, meld je aan als `workshop-member` en controleer het account en de recente activiteiten. Wijzig **Display name**, kies **Save display name** en controleer de bevestiging. Met **Nederlands** wissel je van taal, niet van account.

Open een tweede terminal en gebruik dezelfde tijdelijke map:

```sh
PERSONAL_PROFILE_LANG=nl python3 personal_profile.py "$trial/library/personal-profile.json" --user catalog-member --port 8081
```

Meld je aan als `catalog-member` en herhaal de stappen in het Nederlands. Library heeft eigen namen en activiteiten; een wijziging in Workshop heeft daar geen invloed op. Start een aparte lokale instantie als `workshop-guest` of `catalog-guest` om het tweede fictieve account van een oplossing te gebruiken. Deze starters dienen voor lokale proeven via loopback, niet voor productieauthenticatie.

## Sluit een oplossing aan

Het versie-1-manifest bevat `name`, de exacte toegangslijst `readers` en twee afzonderlijke JSON-paden binnen de oplossing. Beide bestanden gebruiken de exacte accountidentiteit van de gateway als sleutel:

- `profiles`: bestaande weergavenamen als tekst. Via zelfbediening kun je alleen een bestaande naam vervangen; je kunt geen profiel aanmaken of leesrechten wijzigen.
- `activity`: een lijst per account met `date` (`JJJJ-MM-DD` in UTC) en `kind` (`sign_in` of `profile_updated`). Gebruik een vertrouwde bron die gebeurtenissen al aan het juiste account koppelt. De pagina toont hoogstens de tien nieuwste gebeurtenissen, met alleen de dag en vertaalde categorie. De pagina toont geen ruwe auditdetails en schrijft niet naar de activiteitenbron. De voorbeelden zijn statische exports; het opslaan van een naam voegt er geen gebeurtenis aan toe.

Draai `personal_profile.create_app(config_path)` op het hoofdpad van de origin achter een vertrouwde TLS- en authenticatiegateway die WSGI `REMOTE_USER` instelt. Browserheaders, routeparameters en formuliervelden kunnen geen account kiezen. Wijzigingen vereisen een token dat de draaiende applicatie voor die identiteit en profielversie uitgaf. Vernieuw een verouderd formulier. Laat vertrouwde beheerders de manifesten en activiteitenbestanden beheren en houd beide bronnen buiten publieke bestandsroutes. De applicatie heeft alleen schrijfrechten nodig op de profielopslag.

Als de activiteitenbron niet beschikbaar is, meldt de pagina dat en kun je je profiel nog steeds wijzigen. Is de profielopslag niet beschikbaar, dan worden wijzigingen geweigerd. Een leeg activiteitenoverzicht betekent dat de bron geen gebeurtenissen voor het aangemelde account bevat; het vervangt geen foutmelding over een onbeschikbare bron.

## Controleer lokaal

```sh
python3 -m unittest discover -s tests -p test_personal_profile.py
```

De tests doorlopen beide voorbeelden, taalkeuze, opslag, begrenzing van activiteiten, weigering tussen accounts en oplossingen, CSRF, verouderde formulieren en onbeschikbare bronnen. Er zijn geen echte identiteiten, echte gegevens, VM of clouddiensten nodig.
