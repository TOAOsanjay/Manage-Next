# Bekijk platformmiddelen

[English](platform-resources.md) | Nederlands

Open de lijst en kies een middel om het type, de levenscyclus, de vastgelegde gezondheid en de diagnostiek te bekijken. De twee voorbeeldoplossingen zijn fictief. Deze weergave maakt geen verbinding met een platform, voert geen controles uit en wijzigt geen middelen.

## Start een van de oplossingen

Voer vanuit de projectmap één of beide opdrachten uit in aparte terminals:

```sh
python3 resources.py examples/workshop/resources.json --user workshop-reader
python3 resources.py examples/library/resources.json --user catalog-reader --port 8081
```

Kies bij elke vraag een tijdelijk lokaal wachtwoord en meld je aan op het getoonde adres. Gebruik geen echt wachtwoord opnieuw en stel de loopbackserver niet beschikbaar via een proxy of tunnel. Gebruik `--port 0` voor een vrije poort en Ctrl+C om te stoppen. Stel `RESOURCES_LANG=nl` in voor Nederlandstalige hulp, vragen en de startpagina. De taallink houdt het gekozen middel geopend.

## Oplossingscontract (versie 1)

Elke oplossing gebruikt de bestaande versie, naam, leestoegang en mapgrens van de [auditbouwsteen](audit-log.nl.md), met deze velden:

| Veld | Waarde |
| --- | --- |
| `adapter` | `synthetic-json`, de enige ondersteunde adapter. |
| `inventory` | Relatief pad naar een apart UTF-8-JSON-bestand in de oplossingsmap (maximaal 256 KiB). |
| `resource_ids` | Lijst met openbare ID’s binnen het toegestane bereik, zonder dubbele waarden. Gebruik 1–63 kleine ASCII-letters, cijfers of koppeltekens; begin met een letter of cijfer. |

De momentopname is een object met middel-ID’s als sleutels. Alleen ID’s uit het manifest zijn zichtbaar. Elk zichtbaar middel heeft een `kind` (`service` of `storage`) en kan `lifecycle` (`active` of `inactive`), `health` (`healthy`, `degraded` of `unhealthy`) en een `diagnostics`-lijst met bekende codes bevatten: `probe_failed`, `capacity_low`, `dependency_unavailable`, `restart_observed`, `ready`. De lijst toont alleen ID en type. De details voegen alleen deze waarnemingen toe. Ruwe logs, vrije diagnostische tekst, aanmeldgegevens en configuratie blijven buiten de pagina en de API. Gebruik geen geheimen of gevoelige namen als openbare ID’s.

Plaats voor integratie `resources.create_app(config_path)` achter een vertrouwde gateway die TLS en authenticatie afhandelt en WSGI `REMOTE_USER` instelt. Geef alleen vertrouwde beheerders schrijfrechten op het manifest en de map van de momentopname; geef de app alleen leesrechten. Bij elk verzoek is leestoegang tot die oplossing vereist voordat de adapter iets leest. Headers verlenen geen toegang. HTML (`GET /`) en JSON (`GET /api/resources`) ondersteunen `?resource=<id>` voor details en `?lang=nl` voor Nederlandstalige interfaceberichten. Andere methoden worden geweigerd.

- **Afwezig:** er zijn geen middelen binnen het toegestane bereik waargenomen, of voor een veld is niets vastgelegd. Een onbekend middel of een middel buiten het bereik levert dezelfde `404` op.
- **Onvolledig:** de lijst toont maximaal 20 toegestane middelen in de volgorde van de momentopname. Diagnostiek toont maximaal drie verschillende codes in de vastgelegde volgorde. Een middel buiten de lijstlimiet kun je nog openen via het openbare ID.
- **Niet beschikbaar:** een ontbrekende, onleesbare, ongeldige of te grote inventaris geeft `503` zonder adapterfouten prijs te geven. Een ongeldige waarneming voor levenscyclus, gezondheid of diagnostiek maakt alleen dat onderdeel onbeschikbaar.

## Lokaal toetsen

```sh
python3 -m unittest discover -s tests -p test_resources.py -v
```

De tests toetsen beide oplossingen en talen, weigering tussen oplossingen, beperking tot toegestane velden, onvolledige resultaten en adapterfalen zonder externe diensten.
