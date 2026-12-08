# Persoonlijke authenticatiefactoren

[English](auth-factors.md)

Eén oplossingsgebonden blok voor de levenscyclus van persoonlijke authenticatiefactoren uit issue [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107): bekijk je factoren, meld een passkey aan en verifieer die, meld een authenticator aan en schakel die uit, zet de tweede factor aan en uit, vervang herstelcodes, doorloop een verse authenticatie-uitdaging, bekijk persoonlijke beveiligingsgebeurtenissen en schakel de verouderde scoped authenticator uit. Het blok is Rust-native: het verschijnt als de geïsoleerde out-of-process addon `rust/crates/addon-factors` (binary `mn-factors`) op het vaste addon-contract, zonder Python-module. Alles hier is een synthetische oefening met fictieve identiteiten op de loopback-interface; er is geen echte credential, echte identiteitsprovider, externe dienst of productiedata bij betrokken, en de passkey-ceremonie is een gedocumenteerde synthetische vervanging van WebAuthn, geen WebAuthn-implementatie.

Het [familieoverzicht](identity-family.nl.md) koppelt elk van de twaalf operaties aan dit blok en vermeldt welke gekoppelde issues de rest bezitten.

## Probeer Workshop en Library lokaal

Bouw vanaf de repository-root één keer de addon en kopieer een voorbeeld naar een private tijdelijke map. De voorbeelden bevatten alleen fictieve identiteiten.

```sh
(cd rust && cargo build --workspace)
solution=workshop
operator=workshop-owner
scratch=$(mktemp -d)
cp "examples/$solution/"auth-factors*.json "$scratch/"
rust/target/debug/mn-factors "$scratch/auth-factors.json" --user "$operator"
```

Kies een tijdelijk lokaal wachtwoord wanneer daarom wordt gevraagd. Open het getoonde loopback-adres en meld je aan. Kies voor het Nederlands **Nederlands** of start met `AUTH_FACTORS_LANG=nl`. Herhaal met `library`, `auth-factors.json` en `catalog-owner` voor het onafhankelijke Nederlandse voorbeeld, waarvan het beleid de tweede factor verplicht stelt. Elke lezersidentiteit beheert alleen haar eigen factoren; er is geen cross-account oppervlak.

Om twee accounts naast elkaar te doorlopen, start je een tweede proces voor een andere lezer tegen dezelfde gekopieerde map op een andere poort, bijvoorbeeld `rust/target/debug/mn-factors "$scratch/auth-factors.json" --user workshop-member --port 8081`. Beide processen vergrendelen dezelfde oplossingsmap; elk vertrouwt alleen zijn eigen geauthenticeerde identiteit.

## Het acceptatiepad

1. **Bekijk** de factorstatuspagina: je toegangssleutels, de authenticatorstatus, de tweede factor, de herstelcodestatus, open uitdagingen en de verouderde scoped authenticator. `GET /api/factors` geeft dezelfde status als JSON — alleen identifiers, statussen en tijdstempels, nooit geheimen.
2. **Meld een passkey aan**: de credential-identifier, het geheim en een attestatie-nonce worden precies één keer getoond. Het credential blijft *pending* — het telt voor niets tot het is geverifieerd.
3. **Verifieer de aanmelding**: bereken `hex(HMAC-SHA256(geheim, nonce-als-tekst))` en stuur die in voordat de nonce verloopt. Een onjuist antwoord wordt geweigerd en vastgelegd; een verlopen nonce trekt het wachtende credential in en er is een nieuwe aanmelding nodig. Alleen een *actieve* passkey is een sterke factor.
4. **Meld een authenticator aan**: een base32 TOTP-geheim (RFC 6238, SHA-1, 30 seconden per stap, zes cijfers) wordt precies één keer getoond. Activering vereist een actuele code; het geaccepteerde venster is de vorige, huidige en volgende stap, dus een verlopen code wordt geweigerd en vastgelegd terwijl de aanmelding blijft wachten.
5. **Schakel de tweede factor in**: dit vereist minstens één actieve sterke factor. Onder een beleid met `second_factor_required` wordt uitschakelen geweigerd.
6. **Verwijder of schakel uit**: een passkey verwijderen of de authenticator uitschakelen wordt geweigerd zolang het de laatste factor is die het beleid vereist (`required_strong`). Verwijderen trekt het credential in en vergeet het verificatiemateriaal.
7. **Vervang herstelcodes**: acht gegroepeerde codes worden precies één keer getoond — alleen in dat antwoord. Het blok bewaart slechts hun SHA-256-digests; geen latere pagina, geen API-antwoord, geen statusbestand en geen journaalregel bevat ooit een code. Vervangen laat elke eerdere code vallen.
8. **Doorloop een verse authenticatie-uitdaging**: start een tijdsgebonden uitdaging en voltooi die met het huidige gateway-wachtwoord voordat hij verloopt. Verlopen, herhaalde en onbekende uitdagingen worden geweigerd; voltooiing wordt vastgelegd als persoonlijke beveiligingsgebeurtenis.
9. **Bekijk persoonlijke beveiligingsgebeurtenissen**: `GET /events` en `GET /api/events` tonen alleen je eigen gebeurtenissen — tijd, actor, actie, uitkomst en doel — nooit de geschiedenis van een ander account en nooit geheim materiaal.
10. **Schakel de verouderde scoped authenticator uit** wanneer de accountstatus er bij het uitgangspunt een bevat. Hij schakelt één keer uit; een tweede poging wordt geweigerd. (Aanmelden *met* scoped authenticators hoort bij [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130).)

Elke gevoelige wijziging — een passkey verwijderen, de authenticator of de tweede factor uitschakelen, herstelcodes vervangen, een uitdaging voltooien, het verouderde credential uitschakelen — vereist zowel een expliciete bevestiging als verse authenticatie: het huidige gateway-wachtwoord, opnieuw ingevoerd in het formulier en constant-time vergeleken via de herauthenticatie-hook van de launcher, precies zoals `member_access.py`. Formulieren zijn gebonden aan het account en aan de statusrevisie met een HMAC-token; een verouderd formulier wordt geweigerd met een conflict en kan een latere beslissing niet overschrijven. Een formulier dat een ander account noemt wordt geweigerd en vastgelegd als cross-account-poging.

## Wat elke oplossing bezit

- `factors` en `events` zijn aparte relatieve paden binnen de oplossingsmap; ze moeten van elkaar en van de configuratie verschillen, mogen geen `..` bevatten en mogen niet via symlinks uit de map ontsnappen.
- `readers` somt de accountidentiteiten (kleine letters, `[a-z0-9][a-z0-9-]{0,63}`) die mogen aanmelden en zelf beheren.
- `policy` is het goedgekeurde identiteitsbeleid: `required_strong` (1–4) is het minimum aantal actieve sterke factoren dat een account moet houden, en `second_factor_required` verbiedt het uitschakelen van de tweede factor.
- Schrijven is crash-consistent: een exclusieve flock op de oplossingsmap dekt de hele lees-wijzig-schrijf-transactie en elk bestand wordt vervangen via een tijdelijk bestand met `fsync(file)` vóór en `fsync(dir)` ná de atomische rename.
- Een ontbrekend, onleesbaar of ongeldig status- of journaalbestand is een 503 voor een geautoriseerde lezer — nooit een lege pagina, nooit een stille reset.

## Hosted-modus en de core-gateway

`mn-factors serve --config … --port …` draait het blok achter de mn-gateway-core (hosttoken plus geïnjecteerde identiteit, manifest `rust/crates/addon-factors/addon.json`). De core-gateway van de pariteitsfase heeft geen herauthenticatie-hook, dus de hosted-adapter **faalt gesloten**: gevoelige overgangen antwoorden met 503 (`verse authenticatie niet beschikbaar`) in plaats van de verse-authenticatie-eis te verzwakken. De portal-fase step-up (ontwerprapport D4/G7) heft dit op; het leesoppervlak, de JSON-API en de niet-gevoelige ceremonies werken al achter de core.

## Grenzen en beperkingen

- Synthetische passkeys: het credential is een gedeeld-geheim-HMAC-vervanging van een WebAuthn-assertie. Geen platform-authenticator, geen attestatieketen, geen live credential — per ontwerp van de oefening.
- Verlooptijd wordt afgedwongen wanneer een pagina wordt gelezen en wanneer een beslissing wordt genomen (nonces, uitdagingen, gebeurtenisweergaven). Er is geen achtergrond-purge; verlopen wachtende passkeys worden ingetrokken bij hun verificatiepoging, gebruikte en verlopen uitdagingen worden bij de volgende schrijfactie verzameld.
- Het *verzilveren* van herstelcodes, aanmeldceremonies, rate limiting en aanmelden met een scoped authenticator zijn geen onderdeel van dit blok; ze blijven bij [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130). Beheerlijke factor-reset en het bekijken van de factorstatus van andere accounts blijven bij [#83](https://github.com/TOAOsanjay/Manage-Next/issues/83).
- Debug-builds honoreren `MN_TIME_OFFSET` (seconden) als een test-only kloknaad zodat verlooppaden deterministisch testbaar zijn; release-builds negeren de variabele.
- Het journaal legt actoren, acties, uitkomsten, doelen en redencodes vast — nooit geheimen, codes, nonces of wachtwoorden.
- Host `mn-factors` op de origin-root achter een vertrouwde gateway die elk verzoek authenticeert en de identiteit injecteert; houd de statusbestanden buiten publieke bestandsroutes.

## Verifieer lokaal

```sh
python3 -m unittest discover -s tests -p test_auth_factors.py
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_auth_factors.py
(cd rust && cargo test -p addon-factors)
```

De tests doorlopen de hele levenscyclus in het Engels en Nederlands met synthetische identiteiten: geverifieerde aanmelding, onjuiste en verlopen attestatie-antwoorden, verlopen TOTP-codes, de laatste-vereiste-factor-bewaking in beide richtingen, het verplichte-tweede-factor-beleid, eenmalig hersteelmateriaal (afwezigheid wordt in elke latere pagina, het statusbestand en het journaal geasserteerd), verse authenticatie-uitdagingen inclusief verlopen en herhaling, cross-account-weigering, CSRF- en verouderde-revisie-weigering, vervalste identiteitsheaders, weigering van niet-lezers, de 401/403/404/405/409/503-paden, de JSON-projecties, het CLI-oppervlak en het hosted-contract met zijn gesloten falen voor gevoelige overgangen. Geen VM, netwerk of cloud is nodig.
