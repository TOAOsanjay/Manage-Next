# Herstel vastgelopen uploads veilig

[English](upload-recovery.md) | Nederlands

Deze tool bekijkt de vastgelopen fictieve uploads van één oplossing en biedt precies twee bevoegde handelingen: `recover` zet een vastgelopen upload opnieuw in de wachtrij voor een lokaal fictief hervatting, en `dispose` voert een upload onomkeerbaar af onder een goedgekeurd gegevensbewaarbeleid. Herstellen is nooit afvoeren en afvoer volgt nooit impliciet uit herstel; de twee gebruiken afzonderlijke rechten, afzonderlijke bevestigingen en afzonderlijke logboekgebeurtenissen. De tool herhaalt geen algemene achtergrondtaken, raakt geen naburige oplossingen aan en kan geen externe opslag bereiken.

## Oefening voorbereiden

Kopieer `upload-recovery.json` en `upload-journal.json` uit `examples/workshop` en `examples/library` naar afzonderlijke afgeschermde mappen. Elk paar gebruikt het [oplossingscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een andere `scope` en een logboek met vooraf geregistreerde fictieve vastgelopen uploads. Het logboek moet naast het manifest staan en dezelfde scope hebben; gebruik geen gedeeld logboek voor verschillende oplossingen.

Zet in elk gekopieerd manifest de lokale accountnamen in `readers`. Geef elk schrijvend account in `operators` een lijst `grants` (`recover` en/of `dispose`) en een eigen `credential`-object. Volg de [lokale publicatieoefening](publications.nl.md) om een verificatiewaarde met een wegwerpoefenwachtzin te maken. Lezers zonder deze rechten kunnen alleen lijsten en details bekijken. Kies verschillende lezers per oplossing om isolatie te toetsen. Stel `UPLOAD_RECOVERY_LANG=nl` in voor Nederlands.

Afvoer vereist bovendien een goedgekeurd bewaarbeleid in het manifest:

```json
"retention": {"scope": "workshop", "approval": "synthetic-test-only", "days": 30}
```

De `scope` van het beleid moet overeenkomen met de oplossing, `approval` moet `synthetic-test-only` zijn en `days` moet een positief geheel getal zijn. Alleen uploads die minstens `days` vastgelopen zijn, kunnen worden afgevoerd; zonder geldig beleid wordt elke afvoer geweigerd terwijl herstel beschikbaar blijft. Een ingesteld maar ongeldig beleid maakt de hele oplossingsconfiguratie ongeldig. Het workshopvoorbeeld heeft een goedgekeurd beleid; het libraryvoorbeeld heeft er bewust geen.

Geef alleen vertrouwde oefenaccounts toegang tot de bestanden. Gebruik bij meerdere Unix-accounts een afgeschermde setgid-map met een oplossingspecifieke groep, schrijf- en zoekrecht voor die groep, en een logboek dat de groep kan lezen (bijvoorbeeld modus `2770` voor de map en `0660` voor de bestanden). Wijzigingen vervangen het logboek atomair en behouden de bestandsmodus. Lokale OS-identiteit en herauthenticatie in de terminal gelden alleen voor deze oefening. Ze zijn geen productieaanmelding en beschermen niet tegen accounts met directe schrijfrechten. Commit geen ingevulde manifesten of logboeken.

## Bekijken, herstellen, afvoeren

Zet `solution` op het pad van een gekopieerd manifest. Elk `recover`- en `dispose`-doel wordt vastgelegd als `ID:REVISIE`, met de revisie die `list` of `show` zojuist toonde, en vereist een `--reason` die het logboek voor audit vastlegt. Bevestig elke schrijfactie met `BEVESTIG` (`CONFIRM` in het Engels) en voer vervolgens de oefenwachtzin in bij de afgeschermde invoerprompt.

```sh
python3 upload_recovery.py "$solution" list
python3 upload_recovery.py "$solution" show "$id"
# Herstellen: zet één of meer vastgelopen uploads opnieuw in de wachtrij op de zojuist bekeken revisies.
python3 upload_recovery.py "$solution" recover "$id:1" --reason "Backupvenster gesloten; nu opnieuw in de wachtrij."
# Afvoeren: onomkeerbaar, alleen met een goedgekeurd bewaarbeleid en alleen voor lang genoeg vastgelopen uploads.
python3 upload_recovery.py "$solution" dispose "$id:2" --reason "Bewaartermijn verstreken; maak capaciteit vrij."
```

Een bulkopdracht bevestigt je één keer en beoordeelt daarna elk doel onafhankelijk, zodat gedeeltelijke resultaten nauwkeurig worden gemeld: elk doel eindigt als `recovered` of `disposed`, `failed` (het fictieve hervatten mislukte en de upload blijft vastgelopen, vastgelegd met een mislukt resultaat), `unchanged` (al in de eindstatus - een voltooide opdracht herhalen is een veilige no-op), `changed` (de revisie komt niet meer overeen - bekijk opnieuw) of geweigerd (`deze upload bestaat niet`, `niet vastgelopen`, `onomkeerbaar`, `bewaartermijn niet verstreken`). Afsluitcode `0` betekent dat elk doel zijn beoogde status bereikte of al had; `1` betekent dat minstens één doel mislukte, geweigerd werd of opnieuw bekeken moet worden; `2` betekent ongeldige argumenten of oplossingsconfiguratie.

`show` toont de status, vastgelopen-sinds, het fictieve scenario, vastgelegde handelingen en redenen, maar geen identiteiten van beheerders of adapterdiagnostiek. Het afgeschermde logboek bewaart de identiteiten van beheerders en redenen, maar nooit wachtzinnen of adapterdiagnostiek. Een mislukt hervatten laat de upload vastgelopen en hij kan opnieuw worden hersteld; een vastgelegde afvoer is definitief en verder herstel wordt geweigerd als onomkeerbaar. Als de status, revisie of projectconfiguratie verandert terwijl je bevestigt, wordt de handeling na herauthenticatie geweigerd; bekijk opnieuw en probeer het nog eens.

Toets lokaal met `python3 -m unittest discover -s tests -p test_upload_recovery.py -v`.
