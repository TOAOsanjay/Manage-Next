# Bekijk de back-up- en herstelstatus

[English](recovery-status.md) | Nederlands

Open de statuspagina om de back-updekking en de laatste herstelproef afzonderlijk te bekijken. De pagina voert geen back-up of herstel uit en verifieert deze ook niet. Volg **Open herstelbewijs** als die link beschikbaar is en controleer in het afzonderlijke verslag wat is hersteld en geverifieerd. Een ouder verslag blijft beschikbaar als de meting veroudert; het bewijst niet wat de huidige status is.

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

Gebruik een vertrouwde gateway die TLS en authenticatie afhandelt en WSGI `REMOTE_USER` instelt voor `recovery.create_app(config_path)`. Voor de pagina (`GET /`) en API (`GET /api/status`) moet de gebruiker exact overeenkomen met een vermelding in `readers` voordat het bestand wordt geopend. Onbevoegde gebruikers krijgen `403`; bevoegde lezers kunnen niet schrijven (`405` voor andere methoden). Een verzoekheader kan geen toegang verlenen. Geef alleen vertrouwde beheerders schrijfrechten op de configuratie- en statusmappen en geef de app alleen leesrechten. Een bestandspad vormt geen sandbox tegen lokale gebruikers die het bestandssysteem kunnen wijzigen.

Het statusbestand bevat maximaal twee metingen:

- `backup_coverage`: `observed_at` en de aantallen `protected` en `expected`, met `0 <= protected <= expected` en `expected > 0`. Tel de volledige inventaris binnen scope; gebruik nul niet voor een onbekende inventaris. Gedeeltelijke dekking is **Mislukt**.
- `recovery_test`: `observed_at`, `result` (`passed` of `failed`) en optioneel `restore_evidence_url`, een HTTPS-adres zonder ingebouwde aanmeldgegevens. Geef alleen links die de beoogde lezers mogen zien; de host van het herstelbewijs regelt zelf de toegang. De bouwsteen haalt het herstelverslag niet op en verifieert het niet.

Gebruik UTC-tijdstempels in het formaat `YYYY-MM-DDTHH:MM:SSZ`. Een verouderde meting toont het laatst gemelde resultaat, niet een actueel succes. Laat een ontbrekende meting weg of gebruik `null` (**Geen meting vastgelegd**). Een ongeldige meting, bijvoorbeeld met een tijdstip in de toekomst, is **Niet beschikbaar** zonder de andere meting te verbergen. Een ontbrekend, onleesbaar of ongeldig statusbestand geeft `503` en toont beide controles als niet beschikbaar. Bekijk anders `state` per controle in de `200`-respons (`covered`, `passed`, `failed`, `stale`, `absent` of `unavailable`); HTTP `200` betekent niet dat een controle is geslaagd. Vastgelegde metingen geven ook `observed_at` en `last_result` terug.

## Verifieer lokaal

```sh
python3 -m unittest discover -s tests -p test_recovery.py -v
```

De tests gebruiken twee onafhankelijke configuraties, geauthenticeerde verzoeken naar beide routes, fictieve dekkings- en herstelmetingen en lokale bestanden voor bronfouten. Er wordt geen back-up of herstel uitgevoerd.
