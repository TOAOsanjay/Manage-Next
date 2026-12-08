# Veilige aanmeld- en herstelceremonies

[English](signin-ceremonies.md)

De bouwsteen voor aanmeldceremonies levert de goedgekeurde aanmeld- en herstelceremonies van [issue #130](https://github.com/TOAOsanjay/Manage-Next/issues/130) op achter de synthetische identiteitsgrens: uitgifte en verzilvering van aanmeldcodes, sterke authenticatie met een authenticator (TOTP), een eenmalige herstelcode of een passkey, optionele tweede-factoruitdagingen, begrensde aanmelding, legitieme account-naar-scope-overdrachten, ondertekende rolhints voor navigatie, één gedeelde authenticatiesnelheidslimiet, de tijdelijke authenticatietoestandopslag en een veilig antwoord voor buiten gebruik gestelde aanmeldlinks. Hij is opgeleverd als een geïsoleerde Rust-addon (`rust/crates/addon-signin`, binary `mn-signin`, addon-ID `signin`, koppeling `/a/signin`) op de Manage-Next-kern. Geen enkele andere bouwsteen verandert; het Basic-auth-contract van de gateway en `member_access.py` blijven onaangeroerd. Alles is synthetisch en lokaal: geen live identiteitsaanbieder, geen echt aanmeldgegeven, geen externe bezorging.

## Activeringspoort

De bouwsteen activeert pas als de configuratie een identiteitseigenaar benoemt en een goedgekeurde aanmeldbeleidsreferentie en een activeringsbesluitreferentie draagt. Zonder deze gegevens weigert de starter de configuratie met afsluitcode `2`, vóór elke vraag of luisterpoort. Dit zijn door de beheerder aangeleverde verwijzingen naar elders genomen besluiten: het vastleggen van een verwijzing is nooit de goedkeuring zelf, en identiteitseigendom en beleid moeten vóór elke activering worden bevestigd. Benoemde verantwoordelijkheid en beleidsgoedkeuring blijven open in de issues [dienstoperaties](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [beveiligingsbestuur](https://github.com/TOAOsanjay/Manage-Next/issues/42).

## Start een van de twee oplossingen

Bouw vanaf de projectroot eerst de addon en start daarna een van beide opdrachten. Gebruik aparte terminals om beide tegelijk te draaien:

```sh
( cd rust && cargo build -p addon-signin )
rust/target/debug/mn-signin examples/workshop/signin.json
rust/target/debug/mn-signin examples/library/signin.json --port 8081
```

De starter valideert de configuratie, bindt alleen aan 127.0.0.1 en drukt het loopback-adres af; stop met Ctrl+C. Er is geen starterwachtwoord: deze bouwsteen is zelf de authenticatieaanbieder en zijn ceremonies zijn de enige manier om binnen te komen. Stel hem niet bloot via een proxy of tunnel. De voorbeeldoplossingen bevatten uitsluitend gepubliceerd synthetisch materiaal — de beheerderswachtzin is `synthetic-o…rase`, de herstelcodes zijn `synthetic-recovery-workshop-1`, `synthetic-recovery-workshop-2`, `synthetic-scoped-workshop-1` en `synthetic-recovery-library-1`, het authenticatorgeheim is het RFC-testgeheim en de passkey-seed ligt in `examples/workshop/passkeys-client.json`. Niets daarvan machtigt tot iets buiten deze map.

Engels is de standaard. Voor Nederlandse hulp: `SIGNIN_LANG=nl rust/target/debug/mn-signin --help`; zet `SIGNIN_LANG=nl` vóór een opdracht voor Nederlandse vragen, foutmeldingen en berichten. Gebruik `--port 0` om een beschikbare poort te kiezen.

## Ceremoniecontract voor oplossingen (versie 1)

Zet `signin.json` (UTF-8) van elke oplossing in een eigen map, met een submap `delivery/` voor de postbus. Workshop en Library gebruiken dezelfde addon zonder codewijziging. Vul alle velden op het hoogste niveau in:

| Veld | Vereiste waarde |
| --- | --- |
| `version` | Het JSON-gehele getal `1`. Geen andere versie wordt ondersteund. |
| `name` | Niet-lege weergavenaam. Deze verleent geen toegang en wijst geen opslag aan. |
| `identity_owner` | Niet-lege naam van de eigenaar die verantwoordelijk is voor deze identiteitsgrens. |
| `policy_reference` | Niet-lege verwijzing (maximaal 200 afdrukbare tekens) naar het goedgekeurde aanmeldbeleid. |
| `activation_decision` | Niet-lege verwijzing naar het activeringsbesluit. |
| `methods` | Niet-lege reeks toegestane aanmeldmethoden: `code`, `authenticator`, `recovery`, `passkey`. Een methode die niet in de lijst staat gedraagt zich precies als een onbekende identiteit. |
| `rate_limit` | `{window_seconds, max_attempts}`, beide gehele getallen ≥ 1: de gedeelde authenticatiesnelheidslimiet. |
| `code_ttl_seconds`, `session_ttl_seconds`, `handoff_ttl_seconds`, `role_hint_ttl_seconds` | Gehele TTL's ≥ 1 voor codes en tweede-factoruitdagingen, sessies, overdrachten en rolhints. |
| `delivery` | `{outbox}`: relatief pad van het postbusbestand van de lokale bezorgadapter binnen de oplossingsmap. |
| `state` | Relatief pad van de tijdelijke authenticatietoestandopslag binnen de oplossingsmap. |
| `operators` | Niet-lege map van beheerdersnaam → `{salt, verifier}` (32-hex salt, 128-hex scrypt-verifier, n=2¹⁵ r=8 p=1) voor de onderhoudsceremonie met verse authenticatie. |
| `readers` | Reeks niet-lege, exacte gebruikersnamen die in de hostmodus de toestandsmetadata mogen lezen (beheerders mogen altijd). Een lege reeks verleent niemand toegang. |
| `identities` | Map van identiteits-ID → `{workspace, role}` plus optioneel `authenticator` (base32 TOTP-geheim), `passkey` (64-hex ed25519-verificatiesleutel), `recovery_codes` (reeks 64-hex SHA-256-digests) en `second_factor` (`"authenticator"` of `"recovery"`, vereist het bijbehorende aanmeldgegeven). |
| `scopes` | Map van scope-ID → `{members, workspace}` plus optioneel `authenticator` `{holder, secret}` (de houder moet lid zijn) en `recovery_codes`. |
| `retired_links` | Reeks ID's van buiten gebruik gestelde aanmeldlinks (beslisspore; het veilige antwoord hangt er niet van af). |

ID's voldoen aan `[a-z0-9][a-z0-9-]{0,63}`. Onbekende en dubbele sleutels worden op elk niveau geweigerd; opslagpaden zijn beperkt tot de oplossingsmap (absolute paden, `..` en symlinks die erbuiten uitkomen worden geweigerd). De server bewaart factormateriaal alleen als verifiers of digests — nooit een herstelcode in klare tekst; de private helft van de passkey bereikt de server helemaal niet.

## De ceremonies

Alle ceremonieroutes antwoorden met JSON onder het ongewijzigde headercontract van de bouwsteen (no-store, nosniff, CSP). `?lang=en|nl` kiest de taal van tekstberichten. Elk mislukt aanmeldgegeven antwoordt met één uniform `401 {"outcome":"denied"}` — onbekende identiteiten, verkeerde codes, verlopen records en herhalingen zijn niet te onderscheiden, zodat de bouwsteen niet kan worden gebruikt om identiteiten op te sommen. Uitgifte antwoordt met `200 {"outcome":"sent"}` voor bekende én onbekende identiteiten.

- **Codeaanmelding**: `POST /code/request` genereert een eenmalige 8-cijferige code, bewaart alleen de digest ervan in de toestandopslag en bezorgt hem in de lokale postbus; een nieuwe uitgifte trekt de vorige actieve code in. `POST /code/redeem` verbruikt de code. De beschikbaarheid van de bezorging wordt gecontroleerd vóór identiteitsresolutie: een onbereikbare of corrupte postbus antwoordt voor iedereen met een eerlijke `503` en geeft niets uit.
- **Authenticatoraanmelding**: `POST /authenticator/signin` verifieert een TOTP-code (RFC 6238, HMAC-SHA1, stap van 30 seconden, zes cijfers, venster ±1) tegen het ingeschreven geheim.
- **Herstelaanmelding**: `POST /recovery/signin` vergelijkt de SHA-256-digest van een eenmalige herstelcode en legt het verbruik permanent vast — een herhaalde code blijft geweigerd tot codevervanging, die de [addon voor persoonlijke authenticatiefactoren](auth-factors.nl.md) levert onder [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107). Als breek-het-glas-pad slaat hij de tweede factor over.
- **Passkey-aanmelding**: `POST /passkey/challenge` geeft een eenmalige uitdaging uit (uniform, ook voor onbekende identiteiten); `POST /passkey/assert` verifieert een ed25519-handtekening over de uitdaging tegen de opgeslagen verificatiesleutel. De synthetische clienthelft bestaat uit de subopdrachten `assert` en `keygen`, die de seed in de clientkeystore van de oplossing bewaren — het lokale equivalent van een platformauthenticator.
- **Tweede factor**: een identiteit met een ingeschreven `second_factor` ontvangt nooit een sessie van een primaire stap; hij ontvangt `{"outcome":"second_factor_required","challenge":…}` en voltooit via `POST /second-factor` met een TOTP-code of een herstelcode, zoals ingeschreven. Mislukte tweede-factorpogingen antwoorden met de uniforme weigering en tellen mee tegen de snelheidslimiet.
- **Begrensde aanmelding**: `POST /scoped/authenticator` en `POST /scoped/recovery` melden een lid bij een scope aan met het eigen aanmeldmateriaal van die scope; de sessie is aan die scope gebonden en opent alleen de werkruimte van de scope.
- **Overdracht**: `POST /handoff/issue` (met een actief accountsessiecookie) ondertekent een eenmalig, tijdelijk token voor een scope waarvan het account lid is; `POST /handoff/redeem` wisselt het één keer in voor een begrensde sessie. Geen-leden en onbekende scopes antwoorden met `403 not_a_member`; herhalingen, manipulatie, verlopen en tokens uit een andere oplossing antwoorden met de uniforme weigering — overdrachts- en rolhinthandtekeningen gebruiken een per-start tijdelijke sleutel die nooit wordt opgeslagen, en elke oplossing heeft zijn eigen toestandopslag.
- **Werkruimte**: `GET /workspace` opent de werkruimte die bij de aangemelde sessie hoort (account of scope). Sessies zijn `mn_session`-cookies: `HttpOnly; SameSite=Strict; Path=/`, verlopen met `session_ttl_seconds`.
- **Rolhints**: elk `signed_in`-antwoord draagt een ondertekende, tijdelijke rolhint; `POST /role-hint/redeem` wisselt hem in voor de rol en de toegestane navigatie. Een gemanipuleerde of verlopen hint wordt geweigerd.
- **Hints**: `GET /` meldt de toegestane aanmeldmethoden van de oplossing — per ontwerp op oplossingsniveau, nooit per identiteit.
- **Buiten gebruik gestelde links**: `GET /link/<anything>` antwoordt uniform met `410` en het veilige tweetalige bericht en zet nooit een sessiecookie — voor zowel als buiten-gebruik-gestelde als onbekende ID's. Er is geen configuratieveld dat een buiten gebruik gestelde link heractiveert; heractivering vereist een expliciet besluit buiten deze bouwsteen.

**Cross-site-verzoeken**: elke `POST` waarvan de `Origin`-header niet overeenkomt met de `Host` van het verzoek wordt met `403` geweigerd voordat enige ceremonielogica draait; het sessiecookie is daarnaast `SameSite=Strict`.

**Gedeelde snelheidslimiet**: één beperker bewaakt elke route die aanmeldgegevens draagt en de codeuitgifte, met een emmer per identiteit en een globale emmer per `rate_limit`-venster. Een uitgeputte limiet antwoordt met `429`, `retry_after` en een `Retry-After`-header; het venster verloopt vanzelf en purge verwijdert verlopen vensters.

## Toestandopslag en onderhoud

Elke code, uitdaging, wachtende tweede factor, sessie, overdracht, verbruikte herstelcode en elk snelheidsvenster is een getypeerd record met een canonieke UTC-verlooptijd in het ene toestandopslagbestand, geschreven in door flock bewaakte lees-wijzig-schrijf-cycli met crashconsistentie via tijdelijk bestand + fsync + hernoeming. Een corrupte opslag faalt dicht: ceremonieverzoeken antwoorden met een eerlijke `503`, nooit een stille reset. De opslag is de enige persistentie van de bouwsteen; een opslagbestand via een symlink wordt geweigerd.

Onderhoud kan alleen via de CLI, achter de terminalceremonie (een getypt bevestigingswoord uit `/dev/tty` — `PURGE` / `VERWIJDEREN` — plus een beheerderswachtzin die in constante tijd tegen de geconfigureerde scrypt-verifiers wordt geverifieerd):

```sh
rust/target/debug/mn-signin examples/workshop/signin.json state     # metadata only, never digests or codes
rust/target/debug/mn-signin examples/workshop/signin.json purge     # removes expired codes and rate records
rust/target/debug/mn-signin examples/workshop/signin.json consume --record <id>
```

Mislukkingen laten de opslag ongewijzigd. `state` vraagt niets en toont alleen soorten, ID's, identiteiten, scopes en verlooptijden.

## Hostmodus

`mn-signin serve --config … --port …` is de out-of-process hostmodus achter de kerngateway (per-spawn `MN_HOST_TOKEN`, door de gateway geïnjecteerde `X-Remote-User`, `/healthz` + `/readyz`, alleen-loopback binding). `GET /state` vereist daar het hosttoken plus een geïnjecteerde identiteit die in `readers` of `operators` staat; vervalste identiteitsheaders worden geweigerd. De ceremonieroutes vertrouwen nooit op geïnjecteerde identiteit — ze authenticeren via hun eigen ceremonies — en door de browser aangeleverde identiteitsheaders spelen nergens een rol.

## Lokaal verifiëren

```sh
( cd rust && cargo build -p addon-signin && cargo test -p addon-signin )
python3 -m unittest discover -s tests -p test_signin.py -v
```

De tests oefenen de activeringspoort, de codeceremonie met de lokale bezorgadapter, uniformiteit bij opsomming, herhaling en verlopen, alle sterke factoren, mislukken en slagen van de tweede factor, de gedeelde snelheidslimiet, begrensde aanmelding en overdrachten, weigeringen tussen oplossingen en cross-site, buiten gebruik gestelde links, rolhints, sessieaanmaak en het openen van de werkruimte, bezorguitval, de weigering bij corrupte opslag, de onderhoudsceremonies in het Engels en Nederlands en het hostcontract. Een netwerkaccount of installatie is niet nodig.

## Grenzen (vastgelegd, niet verborgen)

- Synthetisch en alleen lokaal: dit is geen productie-identiteitsgrens en bewijst niets over uitgerold gedrag. Loopback-procesisolatie is de grens; uid-scheiding en netwerkpartitie horen bij poort G4.
- Het uniformeweigeringscontract verbergt identiteiten in inhoud, niet volledig in timing: een bekende identiteit voert bij uitgifte een toestandschrijfactie uit. Dit restpunt is vastgelegd, niet hier opgelost.
- Passkeys gebruiken ruwe ed25519-uitdaging/antwoord, geen WebAuthn-attestatie; authenticators gebruiken gedeeld-geheim TOTP. Inschrijving, hernoeming en verwijdering van persoonlijke factoren worden geleverd door de [addon voor persoonlijke authenticatiefactoren](auth-factors.nl.md) onder [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107), niet hier; accountherstelbeleid blijft in [#83](https://github.com/TOAOsanjay/Manage-Next/issues/83); de ceremonies voor begrensde beheerders blijven alleen-domein in [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138); de cookie/CSRF/step-up-sessiegateway blijft poort G7.
- Verbruikte herstelcodes worden permanent vastgelegd; vervanging wordt geleverd door de #107-factoren-addon, dus deze bouwsteen kan herhalingen alleen weigeren, nooit opnieuw uitgeven.

Voor de afstemming van de hele groep en de bestemming van elke vastgelegde handeling, zie [het groepsverslag identiteit](identity-family.nl.md).
