# Register voor operationele signalen

[English](operational-signals.md) | Nederlands

Erken een fictief signaal om vast te leggen wie het heeft gezien en wanneer. Alleen het register openen wijzigt niets. Een erkenning markeert geen notificatie als gelezen, lost geen incident op, dempt geen alarm en roept geen monitoring aan.

## Probeer beide voorbeeldoplossingen lokaal

Kopieer vanuit de hoofdmap van de repository een van de voorbeelden naar een tijdelijke map. Vernieuw de oefenmomentopname in de **kopie**: de opgeslagen datums staan vast, zodat het ingecheckte voorbeeld ook verouderde gegevens kan tonen. De opdracht verschuift alle vervaltijden evenveel als de waarnemingstijd.

```sh
solution=library                  # of workshop
sample=$(mktemp -d)
cp "examples/$solution/"signal-*.json "$sample/"
python3 - "$sample/signal-source.json" <<'PY'
import json, sys
from datetime import datetime, timezone
from pathlib import Path

path = Path(sys.argv[1])
snapshot = json.loads(path.read_text(encoding='utf-8'))
now = datetime.now(timezone.utc).replace(microsecond=0)
shift = now - datetime.fromisoformat(snapshot['observed_at'].replace('Z', '+00:00'))
snapshot['observed_at'] = now.strftime('%Y-%m-%dT%H:%M:%SZ')
for signal in snapshot['signals']:
    expiry = datetime.fromisoformat(signal['expires_at'].replace('Z', '+00:00')) + shift
    signal['expires_at'] = expiry.strftime('%Y-%m-%dT%H:%M:%SZ')
path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
PY
SIGNALS_LANG=nl python3 signal_register.py "$sample/signal-register.json" --user "$solution-operator" --port 0
```

Kies op verzoek een tijdelijk wachtwoord. Open het getoonde loopbackadres en meld je met dat wachtwoord aan als `workshop-operator` of `library-operator`. Kies **Erken signaal** naast een actueel en niet-verlopen signaal. Controleer na het herladen welke operator en tijd zijn vastgelegd. Wissel onderaan tussen **English** en **Nederlands**. Gebruik voor alleen-lezen toegang de `-reader`-identiteit. Stop de lokale server met Ctrl+C.

## Lees de registerstatus

- **Actueel:** de momentopname valt binnen de ingestelde geldigheidsduur. Een lege momentopname meldt geen signalen in die opname, niet dat de dienst gezond is.
- **Onbekend:** de bron meldt expliciet dat er geen bekende waarneming is; erkennen is niet mogelijk.
- **Verouderd:** de laatst gemelde signalen zijn nog zichtbaar ter inzage, maar kunnen niet worden erkend.
- **Niet beschikbaar:** een ontbrekende, ongeldige of verkeerd begrensde bron kan niet worden gelezen. Dit geldt niet als een lege momentopname.
- Een nog niet erkend signaal verloopt op de opgegeven UTC-tijd. Verval blokkeert erkenning, maar verwijdert geen logboekhistorie. Een tweede verzoek legt geen extra erkenning voor hetzelfde signaal vast, ook niet als een andere operator het indient.

## Stel een oplossing samen

Geef elke oplossing een eigen map, `scope`, lezers, expliciete `acknowledge`-rechten, bron en erkenningslogboek. Beide voorbeelden gebruiken bewust dezelfde signaal-ID, maar delen geen identiteiten of status. Gebruik vaste ID's voor afzonderlijke signalen en gebruik een ID nooit opnieuw voor een nieuw signaal. Een beschikbare momentopname bevat `observed_at`, een lijst `signals` met `id`, `en`, `nl` en `expires_at`, en de bijpassende `mode` (`synthetic-test-only`) en `scope`. Een onbekende momentopname bevat alleen `mode`, `scope` en `status` (`unknown`). Gebruik UTC-tijdstempels in vast formaat met `Z` aan het eind. Publiceer momentopnamen door het bestand in één keer te vervangen.

Begin met een apart `signal-events.json` met `[]` als inhoud. Een geslaagde erkenning schrijft één regel met actor, UTC-tijd, scope, het betreffende signaal (in `signals.acknowledge:<id>`) en resultaat. De bestaande [auditweergave](audit-log.nl.md) kan hetzelfde bestand met de lezers uit die scope weergeven; deel het logboek niet met notificatie- of incidentwerkstromen. De lokale startopdracht is alleen voor oefeningen; een WSGI-installatie moet `REMOTE_USER` via een vertrouwde toegangspoort authenticeren. Er is geen ondersteuning voor live bronnen.

Lokale controles: `python3 -m unittest discover -s tests -p test_signal_register.py -v`.

Voor het groepbrede acceptatiepad en de bestemming van elke vastgelegde handeling, zie [het groepsverslag monitoring](monitoring-family.nl.md).
