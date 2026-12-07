# Uitnodigingenregister en herinneringen

[English](invitation-register.md) | Nederlands

Het register toont de uitnodigingsstatus en de volgende ingestelde herinnering die de lokale ontvanger nog niet heeft bevestigd. Een beheerder kan herinneringen voor **één oplossing** pauzeren of hervatten. Na bevestiging van een pauze stopt de overdracht van nieuwe herinneringen; al geaccepteerde herinneringen worden niet teruggehaald. Hervatten verstuurt niets vanuit de browser. Bij de volgende geplande uitvoering controleert de taak welke herinneringen nog aan de voorwaarden voldoen en haalt die zo nodig in.

## Probeer Workshop en Library lokaal

Kopieer vanuit de hoofdmap één voorbeeld naar een besloten tijdelijke map. De voorbeelden bevatten fictieve omschrijvingen en geen adressen van genodigden. Herhaal dit met `workshop` en `workshop-operator` voor het onafhankelijke Engelse voorbeeld.

```sh
solution=library
operator=library-operator
scratch=$(mktemp -d)
cp "examples/$solution/"{invitation-register,invitations,reminder-journal}.json "$scratch/"
config="$scratch/invitation-register.json"
python3 - "$config" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
config = json.loads(path.read_text(encoding='utf-8'))
config['scheduler_user'] = sys.argv[2]
path.write_text(json.dumps(config), encoding='utf-8')
PY
INVITATIONS_LANG=nl python3 invitation_register.py "$config" --user "$operator"
```

Kies een tijdelijk lokaal wachtwoord wanneer daarom wordt gevraagd. Open het getoonde loopbackadres en meld je aan. Kies **English** om naar het Engels te wisselen. De lijst `readers` bepaalt wie het register kan lezen; alleen `operators` kunnen de instelling wijzigen. Het formulier vraagt om bevestiging en het huidige wachtwoord. Een verouderd formulier kan een nieuwer besluit niet overschrijven.

Start in een andere terminal `INVITATIONS_LANG=nl python3 reminder_receiver.py "$config"`, met `config` ingesteld op dezelfde kopie. Deze ontvanger schrijft uitsluitend naar een lokale SQLite-uitbak; niets wordt naar genodigden verzonden.

1. Pauzeer herinneringen in het register. Voer in een derde terminal `INVITATIONS_LANG=nl python3 invitations.py "$config" --as-of 2026-07-05` uit. De taak meldt dat herinneringen zijn gepauzeerd en maakt geen verbinding met de ontvanger.
2. Hervat herinneringen en herhaal de taak: de ontvanger accepteert de herinnering van Library na vier dagen of de eerste herinnering van Workshop na twee dagen. Herhaal dezelfde opdracht: er staat niets meer klaar. De herinnering van Workshop na zeven dagen is een aparte regel en staat pas op 8 juli klaar.
3. Bekijk in `reminder-journal.json` van de kopie wie welke actie uitvoerde, op welk UTC-tijdstip en met welke uitkomst. Stop de ontvanger en voer de taak voor Workshop op 8 juli uit om een mislukte overdracht in het logboek en het register te zien. Start de ontvanger opnieuw en voer de taak nogmaals uit om de overdracht te herstellen. Stop beide lokale processen na afloop.

Gebruik een wegwerpkopie om de bronstatussen te bekijken: `null` in `invitations.json` betekent niet gemeten, `{}` betekent gemeten zonder records, en een ontbrekend of ongeldig bestand betekent niet beschikbaar. Een ontbrekend of onleesbaar herinneringslogboek blokkeert wijzigingen en overdracht; de pagina doet geen uitspraak over de instelling. Een mislukte overdracht betekent dat geen bevestiging is ontvangen, niet noodzakelijk dat de ontvanger niets heeft gedaan.

## Grenzen van planning en berichtenverkeer

- Gebruik een bestaande planner op de host, zoals voor [operationele rapporten](operational-reports.nl.md). Voer `python3 /pad/naar/invitations.py /pad/naar/invitation-register.json` uit onder het ingestelde account `scheduler_user`. De taak gebruikt de huidige UTC-datum, tenzij je voor een lokale proef `--as-of` instelt. Elke oplossing bepaalt haar statuscodes, de toegestane statussen per regel en het minimumaantal dagen na uitnodiging. Hergebruik geen uitnodigings- of regel-ID voor een andere uitnodiging of herinnering.
- De geplande taak en de beheerhandeling gebruiken dezelfde lokale vergrendeling en hetzelfde logboek, dat in één keer wordt vervangen. Een pauze gaat pas in nadat een lopende uitvoering klaar is. Gebruik besloten opslag voor de oplossing op een lokaal bestandssysteem. Initialiseer een nieuw logboek slechts eenmaal met `[]`; het bewaart beheerbesluiten én geaccepteerde overdrachten.
- [De lokale berichtengrens](../messaging.py) gebruikt dezelfde Unix-socket binnen de oplossing en dezelfde bevestiging via JSON en `OK` als operationele rapporten. Voor herinneringen mag de ontvanger een vaste sleutel `uitnodiging/regel` per oplossing maar eenmaal opslaan en pas daarna bevestigen. [De fictieve ontvanger](../reminder_receiver.py) slaat de herinnering vóór bevestiging op in een aparte SQLite-uitbak per oplossing. Gaat de bevestiging verloren, dan probeert de planner dezelfde sleutel opnieuw. De ontvanger bevestigt die zonder een tweede item toe te voegen. Bewaar logboek en uitbak bij herstarts. Dit bewijst geen externe bezorging.

Lokaal bewijs: `python3 -m unittest discover -s tests -p 'test_invitation_register.py' -v` controleert beide configuraties, rechten en verouderde formulieren, pauzeren en hervatten, verschillende tijdschema’s, niet-beschikbare en niet-gemeten bronnen en een herhaalde overdracht na verloren bevestiging via de lokale uitbak. `python3 -m unittest discover -s tests -p 'test_reports.py' -v` controleert de bestaande rapporten die hetzelfde transport gebruiken.
