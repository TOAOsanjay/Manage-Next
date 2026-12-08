# Bekijk de back-up- en herstelstatus

[English](recovery-status.md) | Nederlands

Open de statuspagina om de back-updekking en de laatste herstelproef afzonderlijk te bekijken. De pagina voert geen back-up of herstel uit en verifieert deze ook niet. Volg **Open herstelbewijs** als die link beschikbaar is en controleer in het afzonderlijke verslag wat is hersteld en geverifieerd. Een ouder verslag blijft beschikbaar als de meting veroudert; het bewijst niet wat de huidige status is. [Back-upuitvoering en herstelproeven](backup-execution.nl.md) publiceren fictieve dekking en proefbewijs in dit contract.

Vergelijk onder **Herstelscenario’s** de vastgelegde hersteltijd en het gegevensverlies met de door de diensteigenaar goedgekeurde doelen. Volg **Open herstelproefbewijs** voor het verslag van dat scenario en die proef. Ontbrekende doelen en onbeproefde scenario’s zijn onbekend, niet geslaagd. Verlopen bewijs blijft leesbaar maar is niet meer actueel. Een scenario kan een van beide doelen missen; een onbeschikbare bron betekent niet dat er geen proef is gedaan.

## Start een van beide oplossingen

Voer vanuit de hoofdmap één of beide opdrachten in afzonderlijke terminals uit:

```sh
python3 recovery.py examples/workshop/recovery.json --user workshop-reader
python3 recovery.py examples/library/recovery.json --user catalog-reader --port 8081
```

Kies bij elke vraag een ander tijdelijk wachtwoord. Open het getoonde loopbackadres en meld je aan. Stop de server met Ctrl+C. Gebruik `--port 0` om een vrije poort te kiezen of stel `RECOVERY_LANG=nl` in voor Nederlandse hulp, vragen en startpagina. De pagina heeft ook een taallink. Gebruik de launcher alleen op een vertrouwd werkstation; stel hem niet via een proxy of tunnel beschikbaar. De voorbeeldmetingen zijn fictief en gedateerd; ze verouderen normaal en hebben geen echte herstelverslagen.

## Oplossingscontract (versie 1)

Elke oplossing gebruikt een eigen herstelconfiguratie en UTF-8-statusbestand. De configuratie gebruikt dezelfde versie, naam, lezersrechten en mapgrens als de [auditbouwsteen](audit-log.nl.md), met deze specifieke velden:

| Veld | Waarde |
| --- | --- |
| `status` | Relatief pad naar een afzonderlijk JSON-bestand in de configuratiemap. |
| `max_age_hours` | Een positief geheel aantal uren voor zowel `backup_coverage` als `recovery_test`. Een meting is actueel tot en met de ingestelde grens. |
| `scenarios` | Optionele, begrensde configuratie van herstelproeven, hieronder beschreven. |

Gebruik een vertrouwde gateway die TLS en authenticatie afhandelt en WSGI `REMOTE_USER` instelt voor `recovery.create_app(config_path)`. Voor de pagina (`GET /`) en API (`GET /api/status`) moet de gebruiker exact overeenkomen met een vermelding in `readers` voordat het bestand wordt geopend. Onbevoegde gebruikers krijgen `403`; bevoegde lezers kunnen niet schrijven (`405` voor andere methoden). Een verzoekheader kan geen toegang verlenen. Geef alleen vertrouwde beheerders schrijfrechten op de configuratie- en statusmappen en geef de app alleen leesrechten. Een bestandspad vormt geen sandbox tegen lokale gebruikers die het bestandssysteem kunnen wijzigen.

Het statusbestand bevat maximaal twee metingen:

- `backup_coverage`: `observed_at` en de aantallen `protected` en `expected`, met `0 <= protected <= expected` en `expected > 0`. Tel de volledige inventaris binnen scope; gebruik nul niet voor een onbekende inventaris. Gedeeltelijke dekking is **Mislukt**.
- `recovery_test`: `observed_at`, `result` (`passed` of `failed`) en optioneel `restore_evidence_url`, een HTTPS-adres zonder ingebouwde aanmeldgegevens. Geef alleen links die de beoogde lezers mogen zien; de host van het herstelbewijs regelt zelf de toegang. De bouwsteen haalt het herstelverslag niet op en verifieert het niet.

Gebruik UTC-tijdstempels in het formaat `YYYY-MM-DDTHH:MM:SSZ`. Een verouderde meting toont het laatst gemelde resultaat, niet een actueel succes. Laat een ontbrekende meting weg of gebruik `null` (**Geen meting vastgelegd**). Een ongeldige meting, bijvoorbeeld met een tijdstip in de toekomst, is **Niet beschikbaar** zonder de andere meting te verbergen. Een ontbrekend, onleesbaar of ongeldig statusbestand geeft `503` en toont beide controles als niet beschikbaar. Bekijk anders `state` per controle in de `200`-respons (`covered`, `passed`, `failed`, `stale`, `absent` of `unavailable`); HTTP `200` betekent niet dat een controle is geslaagd. Vastgelegde metingen geven ook `observed_at` en `last_result` terug.

### Scenariodoelen en herstelproefbewijs

Stel in `scenarios` een unieke `scope` voor deze oplossing in, een relatief `source`-pad naar een afzonderlijk JSON-waarnemingsbestand in de configuratiemap en een `definitions`-object met scenario-ID’s als sleutels. De scope en de scenario- en proef-ID’s bestaan uit 1–64 kleine letters, cijfers of koppeltekens en beginnen met een letter of cijfer.

Elke definitie heeft een `label` met `en`- en `nl`-tekst. Laat `objectives` weg of gebruik `null` totdat de diensteigenaar zowel `rto_minutes` (maximale hersteltijd) als `rpo_minutes` (maximaal gegevensverlies uitgedrukt in tijd) goedkeurt. Goedgekeurde doelen bestaan uit niet-negatieve gehele minuten en een `approval_ref` met een verwijzing naar het besluit van de eigenaar. De app toont die verwijzing, maar keurt geen doelen goed en stelt geen operationele acceptatie vast.

Het waarnemingsbestand bevat `scope`, dat exact met de configuratie moet overeenkomen, en `drills`, een object met scenario-ID’s als sleutels. Elke vermelding is de laatst vastgelegde proef, met een unieke proef-`id`, `observed_at` in UTC, niet-negatieve gehele minuten voor `restore_minutes` en `data_loss_minutes`, en een `report` met platte tekst in `en` en `nl`. Laat een scenario weg of gebruik `null` als er geen proef is vastgelegd. Alleen geconfigureerde scenario’s worden gelezen. Gebruik bij vervanging een nieuwe proef-ID; een oude link opent de vervangende proef niet.

De pagina en `/api/status` vergelijken elk scenario met de momenteel ingestelde doelen. Beide metingen moeten op of onder hun doel liggen. Het bewijs verloopt zodra de inclusieve ouderdomsgrens voor `recovery_test` is overschreden. Lees in `scenarios` van de API de velden `state` en `reason`: `unknown` (`untested` of `missing_objectives`), `expired`, `missed`, `met` of `unavailable` (bron onbeschikbaar of meting ongeldig). Als naast een ander probleem ook de doelen ontbreken, blijft `objectives` op `null`. Problemen met de proefbron verbergen de afzonderlijke controles op dekking en herstelproeven niet.

De getoonde `evidence_url` opent een alleen-lezen pagina onder `/evidence/<scope>/<scenario>/<drill>`. Daarvoor zijn dezelfde lezersrechten voor de oplossing nodig als voor de statuspagina, ook bij een gekopieerde link. De app haalt geen extern bewijs op voor scenario’s. De meegeleverde bronnen en goedkeuringskenmerken zijn fictief.

## Verifieer lokaal

```sh
python3 -m unittest discover -s tests -p test_recovery.py -v
```

De tests dekken twee onafhankelijke configuraties, alle scenario-uitkomsten en bronfouten, Engelse en Nederlandse pagina’s en rechtstreekse bewijstoegang voor lezers en onbevoegden. Er wordt geen back-up of herstel uitgevoerd.
