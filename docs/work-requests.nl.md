# Lokale opdrachten indienen en beoordelen

[English](work-requests.md) | Nederlands

Een opdracht indienen geeft geen uitvoertoestemming. Een andere beheerder keurt de genoemde fictieve controle voor die opdracht expliciet goed. Daarna kan een beheerder met het uitvoerrecht alleen die controle lokaal uitvoeren. Het register neemt geen commando’s aan, schakelt geen externe werker in, rolt niets uit en beheert geen infrastructuur.

## Oefening voorbereiden

Kopieer `work-requests.json` en `work-request-journal.json` uit `examples/workshop` en `examples/library` naar afzonderlijke afgeschermde mappen. Elk paar gebruikt het [oplossingscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een andere `scope` en een leeg logboek. Het logboek moet naast het manifest staan en dezelfde scope hebben; gebruik geen gedeeld logboek voor verschillende projecten.

Zet in elk gekopieerd manifest de lokale accountnamen in `readers`. Geef elk schrijvend account in `operators` een lijst `grants` en een eigen `credential`-object. Volg de [lokale publicatieoefening](publications.nl.md) om een verificatiewaarde met een wegwerpoefenwachtzin te maken. Geef de aanvrager `request`, een andere beheerder `approve` en de uitvoerder `execute`. Lezers zonder deze rechten kunnen alleen lijsten en details bekijken. Kies verschillende lezers per project om isolatie te toetsen. Stel `WORK_REQUESTS_LANG=nl` in voor Nederlands.

Geef alleen vertrouwde oefenaccounts toegang tot de bestanden. Gebruik bij meerdere Unix-accounts een afgeschermde setgid-map met een projectspecifieke groep, schrijf- en zoekrecht voor die groep, en een logboek dat de groep kan lezen (bijvoorbeeld modus `2770` voor de map en `0660` voor de bestanden). Wijzigingen vervangen het logboek atomair en behouden de bestandsmodus. Lokale OS-identiteit en herauthenticatie in de terminal gelden alleen voor deze oefening. Ze zijn geen productieaanmelding en beschermen niet tegen accounts met directe schrijfrechten. Commit geen ingevulde manifesten of logboeken.

## Indienen, bekijken, goedkeuren en uitvoeren

Zet `project` op het pad van een gekopieerd manifest. Maak één willekeurig token per bedoelde indiening; gebruik het opnieuw alleen om diezelfde indiening te herhalen. Bevestig elke nieuwe schrijfactie met `BEVESTIG` (`CONFIRM` in het Engels) en voer vervolgens de oefenwachtzin in bij de afgeschermde invoerprompt.

```sh
export WORK_REQUESTS_LANG=nl
token=$(python3 -c 'from uuid import uuid4; print(uuid4().hex)')
# Aanvrager: gebruik de getoonde openbare opdracht-ID als $id, niet het token.
python3 work_requests.py "$project" submit sample-complete --token "$token"
python3 work_requests.py "$project" list
python3 work_requests.py "$project" show "$id"
# Onafhankelijke goedkeurder: gebruik de zojuist bekeken revisie.
python3 work_requests.py "$project" approve "$id" --revision 1
# Uitvoerder: bevestig vóór uitvoering de goedgekeurde revisie.
python3 work_requests.py "$project" run "$id" --revision 2
python3 work_requests.py "$project" show "$id"
```

Een herhaling door dezelfde aanvrager in hetzelfde project toont de bestaande ID en huidige status, zonder nieuw werk aan te maken of uit te voeren. Hetzelfde token met een ander scenario wordt geweigerd. `sample-partial` en `sample-unavailable` leveren respectievelijk één en nul geverifieerde controles van de twee. Dat zijn eindresultaten, geen geslaagde voltooiing of annulering. Het register probeert deze opdrachten niet opnieuw; gebruik een nieuw token om nieuw werk aan te vragen.

Trek als goedkeurder met `revoke ID --revision N` een nog geldige goedkeuring in. Een opdracht met ingetrokken goedkeuring kan pas worden uitgevoerd na een nieuw expliciet besluit. Verlies van het projectrecht van de oorspronkelijke goedkeurder blokkeert uitvoering zolang dat recht ontbreekt. Annuleer als oorspronkelijke aanvrager vóór uitvoering met `cancel ID --revision N`. Als uitvoering als eerste een resultaat vastlegt, wordt annulering geweigerd en blijft het resultaat staan. Als annulering als eerste wordt vastgelegd, wordt uitvoering geweigerd. Bekijk de opdracht opnieuw als de status of revisie tijdens bevestiging verandert.

`show` toont de status, besluitgeschiedenis en een beperkt resultaat, maar geen identiteiten van beheerders, indieningstokens of adapterdiagnostiek. Het afgeschermde logboek bewaart de identiteiten van beheerders en hashes van tokens, maar geen onbewerkte tokens, wachtzinnen of adapterdiagnostiek. Een externe werker is niet configureerbaar. Inschakeling vereist afzonderlijke goedkeuring voor uitvoering en gegevensbeleid.

Afsluitcode `0` betekent dat de registerhandeling is afgerond, ook als het fictieve resultaat gedeeltelijk of niet beschikbaar is. `1` betekent geweigerd of register niet beschikbaar; `2` betekent ongeldige argumenten of projectconfiguratie. Toets lokaal met `python3 -m unittest discover -s tests -p test_work_requests.py -v`.
