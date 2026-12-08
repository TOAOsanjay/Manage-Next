# Notificatie-inbox

[English](notification-inbox.md) | Nederlands

Open een notificatie via de titel. Alleen het openen van de details verandert de leesstatus niet. Kies **Markeren als gelezen** op de detailpagina of **Alle notificaties als gelezen markeren (alle pagina’s)** in de inbox. Beide acties gelden alleen voor jouw inbox in deze oplossing. Geen van beide bevestigt een incident, keurt een wijziging goed of verstuurt een bericht.

## Lokaal proberen

De voorbeelden bevatten fictieve accounts en momentopnamen met een vaste datum. Kopieer een voorbeeld naar een tijdelijke map en zet het tijdstip van de gekopieerde waarneming op nu. Zo probeer je een actuele inbox zonder de ingecheckte momentopnamen te wijzigen:

```sh
sample=workshop # of library
scratch=$(mktemp -d)
cp "examples/$sample/notification-inbox.json" "examples/$sample/notifications.json" "$scratch/"
python3 - "$scratch/notifications.json" <<'PY'
import json, sys
from datetime import datetime, timezone
from pathlib import Path
path = Path(sys.argv[1])
source = json.loads(path.read_text(encoding='utf-8'))
source['observed_at'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
path.write_text(json.dumps(source), encoding='utf-8')
PY
NOTIFICATIONS_LANG=nl python3 notifications.py "$scratch/notification-inbox.json" --user workshop-member --port 0
```

Gebruik voor Library `--user catalog-member`. Voer een tijdelijk lokaal wachtwoord in. Open daarna het getoonde loopbackadres en meld je aan. Wissel van taal via de link onderaan de pagina. `workshop-guest` heeft een andere inbox; voor `catalog-guest` is een lege inbox gemeten. Stop de server voordat je de tijdelijke kopie verwijdert.

## Bronstatus lezen

- **Geen notificaties gevonden:** de bron is actueel en meldt voor dit account uitdrukkelijk een lege inbox.
- **Laatste inboxcontrole verouderd:** de bronwaarneming is ouder dan de limiet van de oplossing. Het tijdstip blijft zichtbaar, maar notificaties en leesacties worden verborgen.
- **Inbox niet beschikbaar:** de bron was niet leesbaar, bevatte geen geldige waarneming voor het account of een wijziging kon niet worden opgeslagen. Dit betekent niet dat er nul notificaties zijn of dat een wijziging is opgeslagen.

## Oplossingsconfiguratie

Elke oplossingsmap bevat `notification-inbox.json` en een afzonderlijke `notifications`-momentopname. Configuratieversie 1 bevat `name`, `readers`, een relatief `notifications`-pad en `max_age_hours`. Elk toegelaten account heeft een eigen object in `accounts`; `{}` staat voor een gemeten lege inbox. Notificatiesleutels blijven stabiel binnen het account (1–64 ASCII-letters, cijfers, koppeltekens of underscores). Een notificatie bevat `created_at`, tweetalige objecten `title` en `detail` met `en` en `nl`, en de booleaanse waarde `read`. `observed_at` en `created_at` gebruiken UTC-tijdstempels in de vorm `YYYY-MM-DDTHH:MM:SSZ`. De bron is een normaal, niet-gedeeld bestand binnen de oplossingsmap.

De lokale starter gebruikt de bestaande aanmelding via loopback. Een WSGI-gateway moet een betrouwbare `REMOTE_USER` aanleveren. Zowel de toegang tot de oplossing als het aangemelde account bepaalt de toegang. Vernieuw in deze fictieve opstelling een momentopname alleen als de inboxserver stilstaat en behoud de leesstatus van bestaande notificatiesleutels. Leesacties werken de momentopname bij zonder het waarnemingstijdstip te vernieuwen.

Voer de gerichte controles uit in de hoofdmap van de repository:

```sh
python3 -m unittest discover -s tests -p test_notifications.py
```

Voor het groepbrede acceptatiepad en de bestemming van elke vastgelegde handeling, zie [het groepsverslag monitoring](monitoring-family.nl.md).
