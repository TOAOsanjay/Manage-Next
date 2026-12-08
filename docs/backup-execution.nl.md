# Back-upuitvoering en herstelproeven

[English](backup-execution.md) | Nederlands

Voer een fictieve back-up uit van een dataset van de oplossing en oefen het herstel in een nieuwe geïsoleerde bestemming. Een back-up legt de records **en toegangsrechten** van de dataset vast in een geauthenticeerd, versleuteld artefact in de opslag van de oplossing zelf. Een herstelproef bouwt de dataset opnieuw op in een lege bestemmingsmap en verifieert dat zowel de records als de toegangsrechten overeenkomen met het beschermde snapshot voordat iets wordt aanvaard. Runuitkomsten worden gepubliceerd in het bestaande contract voor [back-up- en herstelstatus](recovery-status.nl.md), zodat de statuspagina de dekking en het proefbewijs toont die dit blok produceert. Dit blok voegt geen tweede herstopslag toe.

Alles hier is een lokale fictieve oefening. Het raakt geen live systemen, echte gegevens of externe opslag, en fictief proefbewijs is geen operationele aanvaarding. Back-up en herstel zijn aparte bevoegdheden: een operator met `backup` kan niet herstellen, en een operator met `restore` kan geen back-ups maken.

## Draai een van beide oplossingen

Kopieer `examples/workshop` of `examples/library` naar een privédirectory. Stel in de kopie `solution` in op het pad naar `backup.json`. Voeg de exacte lokale OS-accountnaam toe aan `readers`. Voeg voor een schrijvend account een `operators`-vermelding toe met `grants` (`backup`, `restore` of beide) en een `credential` die is gegenereerd met de [instructies voor de lokale oefenwachtzin](publications.nl.md#exercise-with-synthetic-content). Geef alleen vertrouwde operators toegang tot de oefenbestanden. Commit het bewerkte manifest niet.

```sh
python3 backup.py "$solution" prepare-store
python3 backup.py "$solution" run --reason exercise
python3 backup.py "$solution" restore run-0001 --target restore-drill
python3 backup.py "$solution" list
python3 backup.py "$solution" show run-0001
```

Bevestig een schrijfactie door `BEVESTIG` te typen bij het voorbeeld en de oefenwachtzin opnieuw in te voeren zonder echo. Stel `BACKUP_LANG=nl` in voor Nederlandse prompts (`BEVESTIG`). De herstelbestemming moet een nieuwe kleine naam zijn zonder punten of schuine strepen; deze wordt aangemaakt in de oplossingsdirectory en mag nog niet bestaan.

## Oplossingscontract (versie 1)

Elke oplossing gebruikt een eigen manifest, dataset, journaal en opslag, met dezelfde versie, naam, lezerstoegang en directorygrens als het [auditblok](audit-log.nl.md#audit-block-contract-version-1).

| Veld | Waarde |
| --- | --- |
| `dataset` | Relatief pad naar de dataset-JSON in de manifestdirectory. |
| `journal` | Relatief pad naar het append-only uitvoeringsjournaal. |
| `store` | Relatief pad naar de back-upopslagdirectory, aangemaakt door `prepare-store`. |
| `scope` | Unieke scope-identifier voor deze oplossing; gebonden in elk artefact en journaalgebeurtenis. |
| `scenario` | Herstelscenario-ID waarnaar een geslaagde herstelproef publiceert. |
| `publish` | `status` en `drills`: relatieve paden naar de herstelstatussnapshot en proefobservatiebestanden die `recovery.py` leest. Gebruik dezelfde paden als het herstelmanifest. |
| `operators` | Per account `grants` en `credential`; elk account moet ook een lezer zijn. |

Een pad is geen sandbox tegen lokale gebruikers die het bestandssysteem kunnen wijzigen. Houd het manifest, de dataset, het journaal en de opslag alleen beschrijfbaar voor vertrouwde operators.

## Datasetcontract

De dataset is een JSON-object met precies `scope`, `records` en `access`:

- `scope` moet gelijk zijn aan de manifestscope.
- `records` is een niet-leeg object met kleine identifiers als sleutels; elke waarde is willekeurige JSON. Dit zijn de representatieve bedrijfsgegevens.
- `access` is een niet-leeg object dat een subject afbeeldt op een niet-lege lijst van unieke toestemmingsstrings. Dit zijn de toegangsrechten van de dataset, die een herstel ongewijzigd bewaart.

De back-up authenticeert een SHA-256-digest van de records en van de toegangsmap. Een herstel herberekent beide digests uit de tijdelijke uitvoer en weigert alles wat afwijkt.

## Beschermde opslag

`prepare-store` maakt de opslagdirectory (modus `0700`) en een willekeurig 32-byte beschermingssleutelbestand (modus `0600`). De opslag wordt nooit overschreven; draai `prepare-store` één keer per oplossing. Elke run schrijft één onveranderlijk artefact met de run-ID als naam (modus `0600`).

De artefactpayload wordt versleuteld met een SHAKE256-keystream en geauthenticeerd met HMAC-SHA256 (encrypt-then-MAC), uitsluitend met de Python-standaardbibliotheek. **Dit is een lokale fictieve beschermingsadapter, geen productieversleuteling.** Een productieversleutelings- en sleutelbeheerbeleid blijft een goedgekeurd dienstbesluit; niets hier vestigt dat. Het verliezen van het sleutelbestand maakt bestaande back-ups onleesbaar, gemeld als een sleutelfout in plaats van stille corruptie.

## Herstelproeven en publicatie

Een herstel leest het artefact, controleert de scope, authenticeert het en zet de dataset tijdelijk op in een tijdelijke directory. Het verifieert de tijdelijke record- en toegangsdigests tegen het geauthenticeerde snapshot en hernoemt de tijdelijke directory dan atomair naar de bestemming. Een weigering of fout verwijdert de tijdelijke directory en laat geen aanvaarde bestemming achter.

Bij succes legt het blok de run vast in het journaal, publiceert het een proefobservatie (met tweetalig rapport en nul hersteltijd en gegevensverlies voor de lokale fictieve proef) naar het geconfigureerde scenario en stelt het de `recovery_test`-observatie in op `passed`. Een geslaagde back-uprun stelt `backup_coverage` in op het beschermde en verwachte recordaantal. Het alleen-lezen herstelblok toont de proef vervolgens tegen de goedgekeurde doelen van de diensteigenaar.

## Foutgedrag

- Weigeringen vóór uitvoering (geweigerde bevoegdheid, onbekende run, bestaande bestemming, vreemde scope, ontbrekende opslag) veranderen niets en worden niet vastgelegd.
- Een onderbroken, gedeeltelijke of mislukte herstel wordt vastgelegd met uitkomst en reden, verwijdert de tijdelijke directory en stelt `recovery_test` in op `failed`. Het laatste geslaagde proefbewijs wordt niet gewist door een latere mislukte poging.
- Een mislukte back-uprun wordt vastgelegd en getoond in `list`; deze publiceert geen dekking, zodat de laatste geslaagde dekking zichtbaar blijft.
- Gewijzigde artefacten, verkeerde sleutels en back-ups met een vreemde scope worden geweigerd met aparte redenen.

## Lokaal verifiëren

```sh
python3 -m unittest discover -s tests -p test_backup.py -v
```

De tests gebruiken wegwerpkopieën van beide onafhankelijke oplossingen en dekken de tweetalige levenscyclus, record- en toegangsrechtintegriteit, onderbroken, gedeeltelijke en mislukte herstels, gewijzigde artefacten, verkeerde sleutels, weigering tussen oplossingen, aparte back-up- en herstelbevoegdheid, rapportage van runfouten en dat het bestaande herstelblok de gepubliceerde proef consumeert. Er is geen live back-up, herstel of uitrol bij betrokken.