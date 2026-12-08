# Liduitnodigingen, toegang en sessies

[English](member-access.md)

Een oplossingsgebonden bouwsteen voor de levenscyclus van medewerkertoegang: nodig een fictieve identiteit uit, laat die identiteit de uitnodiging verzilveren, beperk de toegang die daaruit ontstaat en bekijk of trek sessies in. Elk besluit wordt vastgelegd in een logboek van de oplossing. De bouwsteen bewaart geen inloggegevens: authenticatie blijft bij de lokale gateway en de pagina vertrouwt alleen de `REMOTE_USER` van de gateway en diens herauthenticatiehaak.

Dit is een synthetische mogelijkheid voor lokale oefening. Het is geen productie-identiteitsgrens en geen service-eigenaar heeft een bestemming of beleid aanvaard. Het [afstemmingsverslag van de functiegroep](identity-reconciliation.nl.md) beschrijft wat deze bouwsteen dekt en welke gekoppelde issue de rest bezit.

## Probeer Workshop en Library lokaal

Kopieer vanuit de repositoryroot een voorbeeld naar een private tijdelijke map. De voorbeelden bevatten fictieve identiteiten en geen adressen. Herhaal met `library` en `catalog-owner` voor het onafhankelijke Nederlandse voorbeeld, dat andere rollen, vervaltermijnen en beheerdersrechten gebruikt.

```sh
solution=workshop
operator=workshop-owner
scratch=$(mktemp -d)
cp "examples/$solution/"{member-access,access-members,access-invitations,access-sessions,access-journal}.json "$scratch/"
python3 member_access.py "$scratch/member-access.json" --user "$operator"
```

Kies een tijdelijk lokaal wachtwoord wanneer daarom wordt gevraagd. Open het afgedrukte loopback-adres en meld je aan. Kies voor Nederlands **Nederlands** of start met `MEMBER_ACCESS_LANG=nl`. De `readers` van de oplossing geven toegang tot de pagina; alleen identiteiten in `operators` hebben het recht `invite`, `restrict` of `revoke`. Elke wijziging vereist een bevestiging, en het verlenen of intrekken van toegang vereist ook het huidige wachtwoord. Een verouderd formulier kan een later besluit niet overschrijven.

De launcher meldt een identiteit aan. Loop het hele pad in een browser door, start dan een tweede proces voor de uitgenodigde identiteit tegen dezelfde gekopieerde map op een andere poort, bijvoorbeeld `python3 member_access.py "$scratch/member-access.json" --user workshop-newcomer --port 8081`. Beide processen delen de momentopnames van de oplossing en vergrendelen dezelfde map; elk vertrouwt alleen zijn eigen geauthenticeerde identiteit.

## Het acceptatiepad

1. Start als beheerder een sessie. De sessie-identificatie verschijnt in het adres en is gebonden aan je geauthenticeerde identiteit; het is een selector, geen inloggegeven.
2. Nodig een lid uit: kies een identiteit die de oplossing al kent en een begrensde rol. Het uitnodigingstoken wordt eenmalig getoond. Kopieer het en geef het aan de uitgenodigde identiteit via een kanaal dat je vertrouwt. Alleen een digest wordt bewaard, dus het token kan niet opnieuw worden getoond.
3. Open als de uitgenodigde identiteit **Uitnodiging verzilveren** en voer het token in. Verzilveren werkt eenmalig, alleen voor de uitgenodigde identiteit en alleen voordat de uitnodiging verloopt. Het maakt het lidmaatschap aan met de uitgenodigde rol.
4. Start als het nieuwe lid een sessie en bekijk je rol en je sessies.
5. Beperk als beheerder de toegang: wijzig de rol van het lid om begrensde toegang te verlenen of te ontnemen, of blokkeer het lid. Blokkeren beëindigt de sessies van dat lid en weigert nieuwe. Deblokkeren herstelt de toegang zonder beëindigde sessies te herstellen. Je kunt je eigen toegang niet beperken en de laatste actieve eigenaar kan niet worden gedegradeerd of geblokkeerd.
6. Trek als beheerder een sessie in: beëindig een sessie of beëindig alle sessies van een identiteit. Je huidige sessie is uitgesloten; gebruik daarvoor **Afmelden**. Als lid kun je je eigen andere sessies beëindigen zonder beheerdersrecht.
7. Gebruik de ingetrokken sessie opnieuw: het volgende verzoek wordt geweigerd en de pagina biedt een nieuwe sessie aan. Een sessie van een andere oplossing, een andere identiteit of een verlopen sessie wordt op dezelfde manier geweigerd.

Bekijk `access-journal.json` in de kopie voor actor, UTC-tijd, actie, uitkomst en doelwit. Mislukte verzilverpogingen worden vastgelegd zonder het token. Stop het lokale proces wanneer je klaar bent.

## Wat elke oplossing bezit

- `members`, `invitations`, `sessions` en `journal` zijn afzonderlijke relatieve paden binnen de oplossingsmap. Ze moeten van elkaar en van de configuratie verschillen.
- `roles` somt twee tot acht begrensde rollen op; `owner_role` benoemt de rol die ten minste een actief lid moet houden.
- `operators` koppelt lezeridentiteiten aan rechten. Een beheerder met alleen `revoke` kan sessies beëindigen maar niet uitnodigen of beperken.
- `invitation_hours` en `session_hours` stellen de vervaltermijnen in, van 1 tot 720 uur. Elke oplossing kiest zijn eigen waarden.
- Lid- en uitgenodigde identiteiten moeten in `readers` voorkomen. Een identiteit uit een andere oplossing is hier onbekend en wordt geweigerd.

## Grenzen en beperkingen

- Verval wordt afgedwongen wanneer een pagina wordt gelezen en wanneer een besluit wordt genomen. Er is geen achtergrondtaak voor opschoning; verlopen uitnodigingen en sessies blijven in de momentopnames staan tot een goedgekeurde bewaartaak ze verwijdert.
- Uitnodigingen worden buiten de band overhandigd. Er is geen opnieuw verzenden, geen berichtenadapter en geen bezorgclaim.
- Het in een keer beëindigen van een selectie van meerdere sessies, administratief aanmaken en opzoeken van accounts, apparaatinzage en -intrekking, administratieve roltoekenning en het bijhouden van sessieactiviteit maken geen deel uit van deze bouwsteen. Het [afstemmingsverslag](identity-reconciliation.nl.md) koppelt elk daarvan aan de opleverissue.
- Alle toestand leeft in een oplossingsmap, dus een wijziging is atomair. Gedeeltelijke mislukking over afzonderlijke bovenstroomse sessieopslagen wordt hier niet gemodelleerd.
- Sessie-identificaties zijn willekeurig en gebonden aan de geauthenticeerde identiteit. Het zijn geen dragersreferenties: de gateway moet elk verzoek authenticeren en een ingetrokken, verlopen, onbekende of vreemde sessie wordt geweigerd, ook met geldige gatewayreferenties.
- Host `member_access.create_app(config_path)` op de origin-root achter een vertrouwde TLS- en authenticatiegateway die WSGI `REMOTE_USER` en `manage_next.reauthenticate` zet. Houd de momentopnames buiten openbare bestandsroutes; alleen de toepassing heeft schrijftoegang nodig.

## Lokaal verifiëren

```sh
python3 -m unittest discover -s tests -p test_member_access.py
```

De tests oefenen beide onafhankelijke oplossingen in het Engels en Nederlands: het volledige acceptatiepad, verval van uitnodigingen, misvormde, onbekende, herhaalde en vreemde tokens, eenmalig gebruik, intrekking, sessieweigering over oplossingen en identiteiten heen, hergebruik van ingetrokken sessies, bescherming van de huidige sessie, afmelden, minst-privilegerechten, zelfbeperking en bescherming van de laatste eigenaar, CSRF, bevestiging, recente authenticatie via de echte lokale gateway, verouderde formulieren, onbeschikbare en ongeldige momentopnames en ongeldige configuratie. Er zijn geen echte identiteiten, echte gegevens, VM of cloud nodig.
