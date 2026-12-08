# Verbind goedgekeurde auditbronnen

[English](audit-producers.md)

De bouwsteen voor auditbronnen verbindt twee of meer goedgekeurde fictieve bronnen met één inzageweergave zonder schrijfrechten, zonder gegevens van andere oplossingen bloot te stellen. Hij is opgeleverd als een geïsoleerde Rust-addon (`rust/crates/addon-audit-producers`) op de Manage-Next-kern; het [auditlogblok](audit-log.nl.md) zelf is ongewijzigd. De weergave volgt dezelfde grammatica als het auditlog: filter op uitkomst, open een handelingsgroep, blader door treffers, lees een overzicht van de hele selectie en wissel van taal zonder de selectie te verliezen.

Kies **Toon mislukte pogingen** of **Toon geslaagde pogingen** om op uitkomst te filteren. Kies een bronnaam om één bron te bekijken; **Alle bronnen** heft dat filter op. Volg een handelsnaam om alleen de gebeurtenissen van die handeling binnen het huidige filter te zien. De kolom **Bron** en het API-veld `source` tonen welke goedgekeurde bron elke gebeurtenis heeft vastgelegd; de server kent die waarde toe, zodat brongegevens geen andere herkomst kunnen claimen.

Het **Gefilterd overzicht** dekt alle treffers, niet alleen de huidige pagina. Het toont het exact verbonden aantal met een uitsplitsing naar uitkomst. Voor elke bron met een steekproef wordt het geschatte aantal in de bron apart per bron vermeld, met het steekproefinterval; schattingen worden nooit tot één getal samengevoegd. Voor elke bron met een bewaargrens wordt onthuld hoeveel vastgelegde gebeurtenissen vóór die grens niet worden verbonden.

## Activeringspoort

De bouwsteen activeert pas als de configuratie een auditeigenaar benoemt en elke bron een goedgekeurde broncontractreferentie en een activeringsbesluitreferentie draagt. Zonder deze gegevens weigert de starter de configuratie met afsluitcode `2`, vóór elke wachtwoordvraag of luisterpoort. Dit zijn door de beheerder aangeleverde verwijzingen naar elders genomen besluiten: het vastleggen van een verwijzing is nooit de goedkeuring zelf. Benoemde verantwoordelijkheid en beleidsgoedkeuring blijven open in de issues [dienstoperaties](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [beveiligingsbestuur](https://github.com/TOAOsanjay/Manage-Next/issues/42).

## Start een van de twee oplossingen

Bouw vanaf de projectroot eerst de addon en start daarna een van beide opdrachten. Gebruik aparte terminals om beide tegelijk te draaien:

```sh
( cd rust && cargo build -p addon-audit-producers )
rust/target/debug/mn-audit-producers examples/workshop/audit-producers.json --user workshop-reader
rust/target/debug/mn-audit-producers examples/library/audit-producers.json --user catalog-reader --port 8081
```

Kies bij elke vraag een ander tijdelijk wachtwoord. Open het lokale adres dat de starter afdrukt en meld je aan met de gebruikersnaam en het wachtwoord van dat proces. Stop met Ctrl+C. De starter bewaart geen aanmeldgegevens en is alleen bedoeld voor een vertrouwd werkstation; stel hem niet bloot via een proxy of tunnel. Beide oplossingen verbinden uitsluitend fictieve bronnen.

Engels is de standaard. Voor Nederlandse hulp: `AUDIT_PRODUCERS_LANG=nl rust/target/debug/mn-audit-producers --help`; zet `AUDIT_PRODUCERS_LANG=nl` vóór een startopdracht voor Nederlandse vragen, foutmeldingen en een Nederlandse startpagina. Gebruik `--port 0` om een beschikbare poort te kiezen.

## Broncontract voor oplossingen (versie 1)

Zet `producers.json` (UTF-8) en de bronbestanden van elke oplossing in een eigen map. Workshop en Library gebruiken dezelfde addon zonder codewijziging. Vul alle vijf velden op het hoogste niveau in:

| Veld | Vereiste waarde |
| --- | --- |
| `version` | Het JSON-gehele getal `1`. Geen andere versie wordt ondersteund. |
| `name` | Niet-lege weergavenaam. Deze verleent geen toegang en wijst geen opslag aan. |
| `audit_owner` | Niet-lege naam van de auditeigenaar die verantwoordelijk is voor deze verbinding. |
| `producers` | Niet-lege reeks declaraties van goedgekeurde bronnen (hieronder). |
| `readers` | Reeks niet-lege, exacte geverifieerde gebruikersnamen. Een lege reeks verleent niemand toegang. Er zijn geen wildcard- of standaardrechten. |

Elke brondeclaratie draagt precies deze velden:

| Veld | Vereiste waarde |
| --- | --- |
| `id` | Unieke aanduiding die voldoet aan `[a-z][a-z0-9-]{0,63}`. Dit is de `source`-waarde bij de gebeurtenissen van de bron. |
| `source` | Relatief pad naar de momentopname van de bron binnen de map die het configuratiebestand bevat. Absolute paden, `..` en symlinks die buiten die map uitkomen worden geweigerd. |
| `contract` | Niet-lege verwijzing (maximaal 200 afdrukbare tekens) naar het goedgekeurde broncontract. |
| `decision` | Niet-lege verwijzing naar het activeringsbesluit. |
| `retained_from` | Optionele canonieke UTC-tijdstempel (`YYYY-MM-DDTHH:MM:SSZ`). Vastgelegde gebeurtenissen strikt vóór dit moment worden niet verbonden; het aantal wordt onthuld. |

Onbekende en dubbele sleutels worden op elk niveau geweigerd. Elk bronbestand volgt het auditmomentopname-contract: een JSON-reeks gebeurtenissen met UTC-`time`, `actor`, `action` en `outcome` (`failed` of `success`), of — voor een bron die gebeurtenissen met dezelfde opnamekans bemonstert — een object met precies `events` en `sample_every` (geheel getal `N`, 2 tot 1.000.000). Elk ander veld in de brongegevens wordt weggeprojecteerd: gebeurtenissen verlaten de bouwsteen als precies `time`, `actor`, `action`, `outcome` en de door de server toegekende `source`.

## Integriteit en beschikbaarheid

De bouwsteen leest bij elk verzoek alle goedgekeurde bronnen en herschrijft of herlaadt geen configuratie tijdens gebruik. De revisie dekt alle verbonden bronnen in gedeclareerde volgorde; pagina-, groeps- en taallinks leggen haar vast, zodat een gewijzigde bron `409` antwoordt in plaats van stilzwijgend andere records te tonen, en een groepssleutel uit een andere oplossing hier nooit werkt. Verbinden is alles-of-niets: een ontbrekende of misvormde bron geeft `503` voor een gerechtigde lezer, nooit een stilzwijgend gedeeltelijke lijst. De bewaargrens is een connectiebeperking uit het goedgekeurde contract, geen bewaarbeleid; instelbare bewaring met juridische vasthoud en archivering blijft in [een eigen issue](https://github.com/TOAOsanjay/Manage-Next/issues/50).

Beide routes controleren de geverifieerde identiteit tegen `readers` voordat een bron wordt geopend: `403` voor een aangemelde identiteit zonder recht, `401` zonder aanmelding en `405` met `Allow: GET` voor elke andere methode. `GET /api/events` geeft een platte JSON-reeks van de vastgelegde treffers (voeg `?outcome=failed` of `?source=<id>` toe); paginering, groepen en overzichten zijn beschikbaar op de pagina. De hostende gateway stelt de identiteit zelf vast; door de browser aangeleverde identiteitsheaders worden nooit vertrouwd. In de hostmodus (`mn-audit-producers serve --config … --port …`) accepteert de addon alleen de door de gateway geïnjecteerde identiteit achter het per-spawn hosttoken, en koppelt de kern hem aan `/a/audit-producers` als een geïsoleerd, onafhankelijk bij te werken proces.

## Lokaal verifiëren

```sh
( cd rust && cargo build -p addon-audit-producers && cargo test -p addon-audit-producers )
python3 -m unittest discover -s tests -p test_audit_producers.py -v
```

De tests verbinden onafhankelijke fictieve bronnen in twee oplossingen en toetsen de activeringspoort, begrensde leestoegang en de weigeringsvarianten, afscherming van vreemde brongegevens, bron- en schattingsherkomst, paginering, groepsdetails, conflicten bij een verouderde revisie, onbeschikbare bronnen, bewaargrenzen en taalpariteit. Een netwerkaccount of installatie is niet nodig.

Voor de afstemming van de hele groep en de bestemming van elke vastgelegde handeling, zie [het groepsverslag beveiliging](security-family.nl.md).
