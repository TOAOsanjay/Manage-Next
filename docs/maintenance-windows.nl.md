# Beheer een onderhoudsvenster

[English](maintenance-windows.md) | Nederlands

Reserveer een venster, leg gemelde voortgang vast of annuleer het venster in een besloten register. Geen van deze handelingen geeft toestemming voor onderhoud of voert het uit. Voor openbare meldingen is een apart publicatiebesluit nodig.

## Voer een fictieve oefening uit

Kopieer `examples/workshop` of `examples/library` naar een besloten map. Stel `solution` in op het pad naar `maintenance-windows.json` in de kopie. Voeg de exacte lokale systeemaccountnaam toe aan `readers`. Voeg voor een account met schrijfrechten in `operators` een vermelding met `grants` en een `credential` toe. Gebruik de [instructies voor een lokale oefenwachtzin](publications.nl.md#oefenen-met-fictieve-inhoud). De beschikbare rechten zijn `create`, `progress` en `cancel`. Geef alleen vertrouwde beheerders toegang tot de oefenbestanden. Leg het gewijzigde manifest niet vast in Git.

Kies voor `start` en `end` toekomstige UTC-tijdstippen in de indeling `JJJJ-MM-DDTHH:MM:SSZ`. Workshop gebruikt `booking-window` voor het doel `bookings`. Gebruik in Library `search-window` en `catalog-search`. Stel `MAINTENANCE_WINDOWS_LANG=nl` in voor Nederlandse meldingen. Bevestig een wijziging bij het voorbeeld met `BEVESTIG` (`CONFIRM` in het Engels) en voer de oefenwachtzin opnieuw in zonder dat die op het scherm verschijnt.

```sh
python3 maintenance_windows.py "$solution" create search-window --target catalog-search \
  --start "$start" --end "$end" --reason exercise
python3 maintenance_windows.py "$solution" list
python3 maintenance_windows.py "$solution" progress search-window --revision 1 \
  --state in-progress --reason observation
python3 maintenance_windows.py "$solution" show search-window
python3 maintenance_windows.py "$solution" cancel search-window --revision 2 \
  --reason capacity-unavailable
```

Een venster begint in revisie 1 met de status **Gepland**. Voortgangsmeldingen zetten het op **Bezig (gemeld)** en daarna op **Afgerond (gemeld)**. De klok verandert die statussen niet. Een voortgangsmelding bewijst niet dat het werk is toegestaan of uitgevoerd. Je kunt een gepland of lopend venster annuleren, maar niet een afgerond of al geannuleerd venster. Annulering bewaart de geschiedenis en geeft de reservering vrij. Gebruik een nieuw ID om het tijdvak opnieuw te reserveren. Niet-geannuleerde vensters voor hetzelfde doel mogen elkaar niet overlappen, maar het ene mag beginnen zodra het andere eindigt. Voer bij een revisieconflict `show` uit, controleer de huidige registratie en bevestig opnieuw.

## Beoordeel een melding apart

Hebben lezers een update nodig? Schrijf openbare tekst in beide talen in het bestaande `status-proposals.json` van de oplossing. Gebruik `public.kind: maintenance` en de velden voor titel en tekst in `public.en` en `public.nl` uit het [dienststatuscontract](service-status.nl.md#bestanden-en-vertrouwensgrens). Gebruik hetzelfde venster-ID om de handmatige overdracht makkelijk terug te vinden. Workshop heeft al een fictief voorstel met ID `booking-window`; pas de tijden in de openbare tekst vóór de beoordeling aan de oefening aan. Voeg in Library een onderhoudsvoorstel met ID `search-window` toe. Neem geen interne redenen of auditgeschiedenis over in openbare velden.

Een bevoegde statuspubliceerder beoordeelt beide vertalingen en publiceert ze lokaal, of houdt ze tegen. Een mislukte of geslaagde publicatie verandert niets aan het venster. Annulering trekt een gepubliceerde melding niet in: de publiceerder moet een aangepaste tekst apart beoordelen of de melding expliciet intrekken. Het vensterregister leest of wijzigt de meldingsbestanden niet.

## Opslag en lokale controles

Het manifest gebruikt het [toegangscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), `mode: synthetic-test-only`, een unieke `scope`, ingestelde `targets` en een apart lokaal `events`-journaal per oplossing. `readers` geeft alleen toegang tot het besloten register. Geen enkel vensterrecht geeft toestemming om een melding goed te keuren. Het meegeleverde journaal begint met `[]`. Vervang verloren geschiedenis nooit door een leeg bestand: een onbeschikbaar of inconsistent journaal blokkeert lezen en schrijven totdat het is hersteld. Een bevestigde wijziging legt de uitvoerder, UTC-tijd, handeling en uitkomst vast, samen met de revisie en besloten besluitgegevens. Wie alleen auditvelden wil inzien kan de auditweergave instellen met eigen lezers en dit journaal als `events`.

Voer `python3 -m unittest discover -s tests -p test_maintenance_windows.py -v` uit. De controles gebruiken tijdelijke kopieën van beide oplossingen, lokale wachtzinnen en het bestaande dienststatusproces. Er vindt geen echt onderhoud, bezorging of uitrol plaats.

Voor het groepbrede acceptatiepad en de bestemming van elke vastgelegde handeling, zie [het groepsverslag monitoring](monitoring-family.nl.md).
