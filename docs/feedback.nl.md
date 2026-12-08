# Feedback lokaal beoordelen

[English](feedback.md) | Nederlands

Een voorstel aanvaarden legt een menselijk besluit vast. Het maakt geen werkitem aan, voert het voorstel niet uit en bewijst geen oplevering. De inbox toont oplevering afzonderlijk, en alleen zolang er een passende onafhankelijke verificatie beschikbaar is.

## Twee fictieve oplossingen uitproberen

```sh
trial=$(mktemp -d)
cp -R examples/library examples/workshop "$trial/"
python3 feedback.py "$trial/library/feedback.json" --user catalog-reviewer --port 8080
```

Kies in de terminal een tijdelijk wachtwoord. Open het getoonde loopbackadres om ingelogd feedback in te dienen, of `/public` zonder aanmelding. Gebruik uitsluitend fictieve tekst. **Een bijlage markeren** legt alleen vast dat een bestand is afgeschermd. De browser uploadt het bestand niet; de toepassing bewaart de naam niet en weigert multipart-uploads. Geen van beide ontvangstbevestigingen toont de inhoud van de inbox. Per oplossing zijn maximaal drie openbare inzendingen per voortschrijdende minuut toegestaan, over alle bezoekers en herstarts heen. Ingelogde inzendingen tellen niet mee voor deze limiet.

Open **Feedbackinbox**, kies een inzending, lees de voorgestelde wijziging en kies een classificatie en besluit. Bevestig en voer je wachtwoord opnieuw in. Een verouderd formulier kan geen andere beoordeling overschrijven. Het bibliotheekvoorbeeld bevat al een aanvaard besluit met bijpassend testbewijs: **Geverifieerd bewijs koppelen** legt het verband vast. Na een nieuw besluit is het oude bewijs niet meer van toepassing.

In een andere terminal, met dezelfde proefmap:

```sh
FEEDBACK_LANG=nl python3 feedback.py "$trial/workshop/feedback.json" --user workshop-reviewer --port 8081
```

De werkplaats heeft een eigen inzending, bewijs en rechten. Wissel van taal met de taallink op het formulier of in de inbox zonder gegevens te wijzigen. Herstart met `catalog-member` / `workshop-member` om alleen in te dienen, of met `catalog-steward` / `workshop-steward` voor het extra recht om fictieve gegevens te wissen. Gebruik de loopbackstarters op een vertrouwd werkstation, niet achter een proxy of tunnel.

## Afbakening en bewijs

- Eén versie-1-manifest per afgeschermde oplossingsmap. `readers` mogen indienen; `reviewers` zijn lezers met inbox- en beslisrechten; `erasers` zijn ook beoordelaars. Alleen het exacte pad `/public` kan de lokale aanmelding overslaan; inzenden kan daar alleen als `public_intake` waar is. `journal` is een relatief pad binnen de oplossing. De gateway levert de identiteit als WSGI `REMOTE_USER`, nooit via een formulierveld of aanvraagheader. Besluiten, bewijskoppelingen en het wissen van fictieve gegevens vereisen expliciete bevestiging en een nieuwe wachtwoordcontrole via `manage_next.reauthenticate` voor dezelfde identiteit en aanvraag. De starter gebruikt hiervoor de bestaande lokale gateway.
- `feedback-journal.json` bevat afgeschermde inzendingen en gebeurtenissen voor het auditlog. Bij schrijven vergrendelt de toepassing de oplossingsmap, leest het journaal opnieuw, controleert het beoordeelde record en vervangt het bestand atomair. Bekijk het controlespoor zonder inzendingstekst met `python3 auditlog.py "$trial/library/feedback-audit.json" --user catalog-auditor --port 0` (werkplaats: `workshop-auditor`). Publiceer geen bronbestanden. Een onleesbaar journaal blokkeert beoordelen en indienen; het wordt nooit vervangen door een lege inbox.
- `feedback-evidence.json` is een vertrouwde, **alleen-lezen bron**, niet gemaakt door de inbox. De lokale referentie, verificateur, uitkomst (`passed`/`failed`) en `review`-vingerafdruk horen bij het record-ID. `review` is de SHA-256 van `json.dumps([submission_event, decision_event], sort_keys=True).encode('ascii')`. Een aanvaard besluit, geslaagde toets, een andere verificateur dan de beslisser en een passende vingerafdruk zijn allemaal vereist. De bevestiging geldt voor het getoonde bewijs. Als de bron wijzigt, wegvalt of faalt, meldt de inbox geen gekoppelde oplevering. De voorbeeldreferenties duiden fictieve toetsen aan, geen externe uitrol.
- Er is geen bewaartermijn, automatische opschoning of operationele verwijdering ingeschakeld. Alleen vooraf geladen `feedback.fixture`-records die de beheerder in `feedback-policy.json` onder `synthetic_erasures` opneemt, komen in aanmerking. Ingezonden records worden **nooit** voorbeeldrecords. De toepassing kan het beleid niet wijzigen. Bij wissen worden de rechten en het actuele beleid opnieuw gecontroleerd. De tekst, het voorstel en de bijlagemarkering van het gekozen voorbeeld verdwijnen uit het huidige journaal; de actor, besluiten en wisgebeurtenis blijven bewaard. Back-ups en verificatiebronnen veranderen niet. Zonder leesbaar beleid is wissen geblokkeerd, inzage niet. Dit is een lokale oefening, geen beleidsgoedkeuring.

Houd manifest, beleid en verificatiebron onder beheer van de operator, buiten een openbare webmap. Vervang bronnen atomair onder dezelfde mapvergrendeling. Deze proef met kleine momentopnamen is niet bedoeld als grootschalige internetdienst: één bezoeker kan de gedeelde limiet opgebruiken, het journaal groeit zonder automatische opschoning en het formuliergeheim geldt per proces. Open formulieren opnieuw na een herstart of wisseling van proces. Verzamel geen echte inhoud en stel de dienst niet publiek beschikbaar zonder afzonderlijke operationele maatregelen en goedgekeurd gegevensbeleid.

## Verifiëren

```sh
python3 -m unittest discover -s tests -p test_feedback.py -v
```

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde handeling, zie [het verslag ondersteuning en kennis](support-family.nl.md).
