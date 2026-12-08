# Beheer een noodstop voor automatisering

[English](automation-stop.md) | Nederlands

De noodstop weigert fictieve automatische handelingen binnen één oplossingscope. Inschakelen en opheffen zijn afzonderlijke, bevestigde handelingen, elk met een eigen projectrecht, een getypte bevestiging, opnieuw aanmelden en een vastgelegde reden. De stopstatus is een waarneming met drie toestanden: `active`, `inactive` of `unknown`. Een ontbrekend, beschadigd of vreemd logboek wordt waargenomen als `unknown` en nooit gemeld als veilig gestopt. Dit blok schakelt geen externe uitvoerder in en stopt geen echte automatisering; voor een echte stop moeten dienst- en beheereigenaren eerst het beleid goedkeuren, en die goedkeuring wordt hier niet geleverd.

## Oefening voorbereiden

Kopieer `automation-stop.json` en `automation-stop-journal.json` uit `examples/workshop` en `examples/library` naar afzonderlijke afgeschermde mappen. Elk paar gebruikt het [oplossingscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), een andere `scope` en een leeg gebeurtenislogboek. Het logboek moet naast het manifest staan en dezelfde scope hebben; gebruik geen gedeeld logboek voor verschillende projecten.

Zet in elk gekopieerd manifest de lokale accountnamen in `readers`. Geef elk schrijvend account in `operators` een lijst `grants` en een eigen `credential`-object. Volg de [lokale publicatieoefening](publications.nl.md) om een verificatiewaarde met een wegwerpoefenwachtzin te maken. Geef statuslezers `observe`, de beheerder die de stop mag inschakelen `stop`, een andere beheerder die de stop mag opheffen `resume`, en de uitvoerder van een fictieve handeling `execute`. Lezers zonder deze rechten worden voor elke opdracht geweigerd. Kies verschillende lezers per project om isolatie te toetsen. Stel `AUTOMATION_STOP_LANG=nl` in voor Nederlands.

Geef alleen vertrouwde oefenaccounts toegang tot de bestanden. Gebruik bij meerdere Unix-accounts een afgeschermde setgid-map met een projectspecifieke groep, schrijf- en zoekrecht voor die groep, en een logboek dat de groep kan lezen (bijvoorbeeld modus `2770` voor de map en `0660` voor de bestanden). Wijzigingen vervangen het logboek atomair en behouden de bestandsmodus. Lokale OS-identiteit en herauthenticatie in de terminal gelden alleen voor deze oefening. Ze zijn geen productieaanmelding en beschermen niet tegen accounts met directe schrijfrechten. Commit geen ingevulde manifesten of logboeken.

## Bekijken, stoppen, hervatten, uitvoeren

Zet `project` op het pad van een gekopieerd manifest. Bevestig elke schrijfactie met `BEVESTIG` (`CONFIRM` in het Engels) en voer vervolgens de oefenwachtzin in bij de afgeschermde invoerprompt. Elke schrijfactie noemt de revisie waarover is beslist; is het logboek intussen gewijzigd, dan wordt de handeling geweigerd.

```sh
python3 automation_stop.py "$project" status
# Beheerder: schakel de stop in tegen de zojuist waargenomen revisie.
python3 automation_stop.py "$project" stop --reason "fictieve oefening: weggelopen lus" --revision 0
python3 automation_stop.py "$project" status
# Zolang de stop actief is, wordt elke uitvoering geweigerd vóór de adapter wordt geraadpleegd.
python3 automation_stop.py "$project" run job-ready --revision 1
# Hervatter (apart recht): hef de stop op; dit legt alleen de opheffing vast.
python3 automation_stop.py "$project" resume --reason "fictieve oefening: lus onder controle" --revision 1
# Uitvoerder: voer één fictieve handeling uit tegen de nieuwe revisie.
python3 automation_stop.py "$project" run job-ready --revision 2
python3 automation_stop.py "$project" status
```

`status` toont de stopstatus, de revisie en de vastgelegde geschiedenis van handelingen en redenen, zonder identiteiten van beheerders. Het sluit af met `0` zelfs als het logboek onleesbaar is, en meldt dan `unknown`; beheershandelingen en uitvoeringen sluiten dan af met `1` en een eigen weigering voor de onbekende status. Een hervatting voert nooit vanzelf een handeling uit.

De uitvoeringscases komen uit de lokale testadapter: `job-ready` legt een voltooide fictieve handeling vast, terwijl `job-stale` en `job-unavailable` met eigen meldingen worden geweigerd en niets vastleggen. De adapter is een zuivere in-proces fixture; hij voert geen commando's uit en de diagnostiek bereikt nooit de uitvoer of het logboek.

Het afgeschermde logboek bewaart de identiteiten van beheerders en redenen, maar nooit wachtzinnen, verificatiewaarden of adapterdiagnostiek. Er is geen productieuitvoerder configureerbaar. Inschakeling vereist afzonderlijke goedkeuring voor uitvoering en beheersbeleid.

Afsluitcode `0` betekent dat de gevraagde waarneming of vastgelegde handeling is afgerond. `1` betekent geweigerd of niet beschikbaar; `2` betekent ongeldige argumenten of projectconfiguratie. Toets lokaal met `python3 -m unittest discover -s tests -p test_automation_stop.py -v`.
