# Dienststatus lokaal beoordelen en publiceren

[English](service-status.md) | Nederlands

De publicatieweergave toont goedgekeurde dienstmeldingen en onderhoudsberichten, niet het incidentregister of een gezondheidscontrole. Een lege weergave betekent dat er niets is gepubliceerd. Deze bouwsteen verstuurt niets naar een externe dienst.

Gebruik het aparte [onderhoudsvensterregister](maintenance-windows.nl.md) om een fictief venster te reserveren, te volgen of te annuleren. Een publicatiebesluit verandert het venster niet en geeft geen toestemming voor onderhoud.

## Uitproberen met fictieve gegevens

Begin met een tijdelijke kopie, zodat het voorbeeld ongewijzigd blijft:

```sh
sample=$(mktemp -d)
cp -r examples/library "$sample/library"
STATUS_LANG=nl python3 service_status.py "$sample/library/service-status.json" --user catalog-publisher --port 0
```

Kies een tijdelijk wachtwoord wanneer daarom wordt gevraagd. Open het getoonde loopbackadres en meld je aan met die identiteit en dat wachtwoord. Open **Publicatiebesluiten beoordelen**. Lees het Engelse en het Nederlandse voorbeeld; een besluit geldt voor beide. Vink alleen bij de gewenste actie de bevestiging aan, voer je lokale wachtwoord opnieuw in en verstuur het formulier. Open **Gepubliceerde dienststatus** om het resultaat te bekijken; kies **English** om van taal te wisselen.

- **Beide vertalingen publiceren** kopieert precies de beoordeelde titel, het type en de tekst naar de lokale publicatieweergave. Een latere bronwijziging verandert de gepubliceerde tekst pas na goedkeuring.
- **Dit voorstel onderdrukken** houdt deze versie tegen. Een eerder gepubliceerde versie blijft zichtbaar. Als de voorgestelde openbare inhoud verandert, kan de nieuwe versie opnieuw worden beoordeeld.
- **Deze publicatie intrekken** verwijdert beide vertalingen uit de weergave, zonder auditgeschiedenis te wissen of het incident te wijzigen. Een resterend voorstel wordt alleen na expliciete goedkeuring opnieuw zichtbaar.

Herhaal dit met `examples/workshop`, `workshop-publisher` en het onderhoudsvoorstel. Start opnieuw met `catalog-reader` of `workshop-reader` in het bijbehorende voorbeeld om alleen de gepubliceerde tekst te bekijken. Stel `STATUS_LANG=nl` in voor Nederlandse meldingen van de starter. Stel deze werkstationstarter met tijdelijk wachtwoord niet beschikbaar via een netwerk.

## Bestanden en vertrouwensgrens

Gebruik per oplossing één map. Het manifest van versie 1 noemt het bestand `proposals` en de lezers (`readers`); elke identiteit in `publishers` moet ook lezer zijn. De publicatieroute (`/`) laat lezers toe; `/review` en alle besluiten vereisen publicatierechten voor de oplossing. De gateway levert `REMOTE_USER` en per aanvraag een wachtwoordcontrole `manage_next.reauthenticate` voor diezelfde identiteit. Een identiteitsheader via HTTP of alleen een opgeslagen Basic-aanmelding kan geen wijziging autoriseren. De lokale starter is een fictieve gateway, geen identiteitsprovider voor ingebruikname.

`status-proposals.json` is een privébron voor alleen-lezen met een lokale verwijzing als sleutel. Alleen `public.kind` (`notice` of `maintenance`) en `public.en` / `public.nl` (`title` en `body`) komen voor publicatie in aanmerking. Schrijf deze velden voor de lezer; plak geen interne toelichting in openbare tekst. Privévelden zoals `incident` en `reason` dienen nooit als vervangende tekst. Vervang steeds een volledige bron in één keer. Laat samenwerkende schrijvers de manifestmap tijdens het vervangen vergrendelen met `flock`.

Het bestand `status-journal.json` in dezelfde map begint als `[]`. Elke bevestigde wijziging registreert een UTC-tijdstip, actor, actie en resultaat, met voor een publicatie een kopie van de goedgekeurde tekst of voor een onderdrukking een vingerafdruk. Het journaal en de publicatieweergave kunnen niet uiteenlopen: de weergave is afgeleid van de besluiten. Geef alleen vertrouwde lokale beheerders toegang tot bestanden en map. Bekijk auditgebeurtenissen met `python3 auditlog.py "$sample/library/status-audit.json" --user catalog-auditor --port 0` (werkplaats: `workshop-auditor`). Stel het journaal zelf niet beschikbaar als openbare inhoud.

Bij een gewijzigd voorstel of journaal ontstaat een conflict: open de beoordeling opnieuw en controleer de nieuwe tekst. Bij een onleesbare bron stoppen nieuwe goedkeuringen en onderdrukkingen; de laatst gepubliceerde tekst blijft zichtbaar en kan nog worden ingetrokken. Een ontbrekend, ongeldig of onbeschrijfbaar journaal blokkeert wijzigingen in plaats van met een lege geschiedenis te beginnen. Herstel een vertrouwd journaal voordat je het opnieuw probeert. Deze bouwsteen biedt geen anoniem interneteindpunt, verstuurt geen meldingen en wijzigt geen incidenten.

Voor het groepbrede acceptatiepad en de bestemming van elke vastgelegde handeling, zie [het groepsverslag monitoring](monitoring-family.nl.md).
