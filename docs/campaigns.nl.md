# Beoordeel een fictieve campagne of doorverwijzing

[Nederlands] | [English](campaigns.md)

Beoordeel de tekst en doelgroep vóór een lokale afleverpoging. De oefening kan niets buiten de oplossing versturen, geen beloningen uitgeven en geen gegevens verwijderen. Goedkeuring geldt alleen voor de oefening. Bevestig producteigenaarschap, bewaartermijn en communicatiebeleid afzonderlijk voordat activering wordt overwogen.

## Richt een afgeschermde oplossing in

Maak in één afgeschermde map een oplossingsbestand, logboek, gegevensrechtenbeleid en eventueel een meetexport. Gebruik het [toegangscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1): `version`, `name`, `readers`, en de volgende campagnevelden:

| Veld | Voorbeeld of regel |
| --- | --- |
| `mode`, `scope` | `synthetic-test-only`, `workshop` (een unieke sleutel voor de oplossing) |
| `journal` | `journal.json`; begin eenmalig met `{"scope":"workshop","events":[]}`. Maak het niet leeg om een aflevering opnieuw te proberen. |
| `erasure_policy` | `rights.json`; dezelfde indeling voor toegestane fictieve gevallen als bij feedback, bijvoorbeeld `{"synthetic_erasures":["test-river"]}`. Dit staat een lokale overdracht toe, geen verwijdering of goedkeuring van bewaartermijnen. |
| `measurements` | `measurements.json`; het veld is verplicht en noemt het exportbestand, maar het bestand zelf hoeft nog niet te bestaan zolang er geen geaggregeerde export is. Een ontbrekend bestand wordt gemeld als "meting ontbreekt", nooit als nul. |
| `confirmation_seconds` | Bevestigingstermijn van 1–86.400 seconden. |
| `operators` | Koppel elke lokale accountnaam van een beheerder aan `{"grants":[...],"credential":{...}}`. Neem de accounts op in `readers`. Rechten: `preview`, `author`, `review`, `deliver`, `results`, `audit` en `rights`. Auteur en goedkeurder gebruiken verschillende accounts. |
| `recipients` | Koppel elk fictief ID met voorvoegsel `test-` aan `{"actor":"exercise-user","language":"nl","credential":{...}}`. Elk ID heeft een eigen lokaal account nodig dat niet in `readers` staat. Gebruik `en` of `nl`. Voer geen contactadressen of echte ontvangersgegevens in. |
| `campaigns` | Koppel een vast campagne-ID aan een definitie zoals hieronder. |

Genereer afzonderlijke toegangsgegevens voor de oefenaccounts zoals in [de lokale publicatieoefening](publications.nl.md#oefenen-met-fictieve-inhoud). Scherm het oplossingsbestand, het logboek en de toegangsgegevens af. Applicatierechten beschermen niet tegen directe bestandstoegang; geef die alleen aan vertrouwde oefenaccounts.

Voorbeeld van `campaigns` (vervang `writer` door de beheerder met het recht `author`):

```json
{
  "open-evening": {
    "kind": "referral",
    "author": "writer",
    "channel": "notice-board",
    "copy": {
      "en": {"title": "Open evening", "body": "Join our practice open evening."},
      "nl": {"title": "Open avond", "body": "Doe mee aan onze fictieve open avond."}
    },
    "audience": ["test-river", "test-orchard"],
    "provider": {"type": "local-test", "behavior": "accept"}
  }
}
```

Gebruik `kind: campaign` voor een campagne zonder doorverwijzingen. Stel `behavior: refuse` of `fail` in om lokale weigering of uitval van de aanbieder te oefenen. Adressen van aanbieders, hun toegangsgegevens en externe aflevering worden niet aanvaard.

## Bekijk het voorbeeld, meld je aan en beoordeel

Stel `solution` in op het absolute pad van het afgeschermde oplossingsbestand. Voer elke stap uit als het aangegeven lokale account. Stel voor Nederlandse meldingen `CAMPAIGNS_LANG=nl` in. Typ voor elke wijziging `BEVESTIG` (`CONFIRM` in het Engels), en voer de afgeschermde oefenwachtzin opnieuw in.

```sh
python3 campaigns.py "$solution" preview open-evening                         # beheerder met voorbeeldrecht
python3 campaigns.py "$solution" submit open-evening --revision "$revision"  # ingestelde auteur
python3 campaigns.py "$solution" approve open-evening --revision "$revision" # onafhankelijke beoordelaar
python3 campaigns.py "$solution" subscribe open-evening                     # ontvanger
python3 campaigns.py "$solution" confirm open-evening                       # dezelfde ontvanger
python3 campaigns.py "$solution" dispatch open-evening --revision "$revision" # beheerder met afleverrecht
python3 campaigns.py "$solution" results open-evening                       # beheerder met resultaatrecht
```

Stel `revision` in op de revisiecode uit het voorbeeld. Dat bevat beide vertalingen en het aantal ontvangers met toestemming, geen ontvangerslijst. Als de definitie of de ingestelde ontvangers veranderen, zijn beoordeling en toestemming voor de nieuwe revisie nodig. Goedkeuring verstuurt niets. Gebruik voor bevestiging de kort geldige code die na `subscribe` in de terminal van de ontvanger verschijnt. Een openstaande of verlopen bevestiging geldt niet als toestemming. De ontvanger kan `subscription` of `opt-out CAMPAGNE` gebruiken; alleen een nieuwe bevestigde aanmelding herstelt toestemming.

Bij doorverwijzingen kan een bevestigde ontvanger `referral-code CAMPAGNE` uitvoeren en de code delen. De andere ontvanger gebruikt het eigen account en `subscribe CAMPAGNE --referral CODE`, en bevestigt daarna. De toestemming en code van de doorverwijzer moeten op dat moment nog geldig zijn. Een ontvanger telt per campagne maximaal één keer mee als bevestigde doorverwijzing. Niemand kan via dit proces iemand anders aanmelden of aanspraak maken op een financiële beloning.

Gebruik `erase` zonder campagne-ID voor overdracht van een verzoek voor het ingelogde fictieve account, voor zover toegestaan door het fictieve beleid. Dit blokkeert aflevering binnen de hele oplossing. Het verzoek staat daarna in `rights` voor de beheerder van gegevensrechten. Overdracht is geen uitvoering: het campagneprogramma verwijdert geen gegevens, stelt geen bewaartermijnen in en keurt geen werkelijk beleid goed.

## Bekijk aflevering en resultaten

Na herauthenticatie controleert aflevering opnieuw op toestemming en blokkades. Ontvangers die tijdens het autoriseren toestemming geven, worden niet toegevoegd. Per campagne-ID wordt per ontvanger maximaal één aanbiederspoging vastgelegd, ook over revisies heen. Een geaccepteerde poging is een lokaal aanbiedersresultaat, geen bewijs dat een persoon een bericht heeft ontvangen. Weigering en uitval worden afzonderlijk vastgelegd en niet opnieuw geprobeerd. Lijsten en aantallen zijn alleen bedoeld voor fictieve oefeningen.

`results` toont aflever- en doorverwijsaantallen uit de logboeken over alle revisies. Conversies komen uitsluitend uit de optionele fictieve meetexport. Deze bevat `mode`, `scope` en een tabel `campaigns`; elke vermelding heeft `revision`, `observed_at` (tijdstip in UTC, zoals `2030-01-01T10:00:00Z`, niet in de toekomst) en `conversions` (niet-negatief geheel getal). Ontbrekende, afwijkende en ongeldige metingen zijn iets anders dan een gemeten nul. `audit` exporteert de standaard auditregels zonder codes, campagnetekst, ontvanger-ID's of meetgegevens.

Afsluitcode `0` betekent geslaagd; `1` betekent geweigerd, lokale aflevering mislukt of een verplichte bron niet beschikbaar; `2` betekent ongeldige argumenten of instellingen. Voer de fictieve controles uit met `python3 -m unittest discover -s tests -p test_campaigns.py -v`.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde communicatie- en moderatiehandeling, zie [het groepsverslag communicatie en moderatie](communication-family.nl.md).
