# Een lokale publicatie plannen en beoordelen

Nederlands | [English](publications.md)

Stel een tweetalige tekst op, laat deze door een andere beheerder beoordelen en plan de publicatie voor een lokaal testkanaal. Een publiceerder biedt de tekst vanaf het geplande tijdstip uitdrukkelijk aan. Er draait geen achtergrondtaak en ook bij een geslaagde publicatie wordt niets buiten de oplossing verstuurd.

## Oefenen met fictieve inhoud

Kopieer `examples/workshop` of `examples/library` naar een afgeschermde oefenmap. Elk voorbeeld bevat een leeg journaal, eigen kanalen en een voorbeeldtekst. Gebruik twee verschillende lokale OS-accounts voor de auteur en de beoordelaar. Laat de beoordelaar of een derde account de planning en de publicatie verzorgen. Het proces gebruikt de identiteit van het besturingssysteem, geen opdrachtregeloptie of omgevingsvariabele. Geef alleen deze vertrouwde oefenaccounts toegang tot de map; de toepassingsrechten houden iemand die de bestanden rechtstreeks bewerkt niet tegen.

Voeg de accountnamen toe aan `readers` in het gekopieerde `publications.json`. Voeg elk account dat wijzigingen mag doen toe aan `operators`, met `grants` en een `credential`-object. Gebruik `author` voor de auteur, `review` voor de beoordelaar en waar nodig `schedule` en `publish` voor de planning en de publicatie. Genereer elke `credential` met het volgende voorbeeld in een afgeschermde terminal. Gebruik een unieke tijdelijke oefenwachtzin, niet je OS-wachtwoord:

```sh
python3 - <<'PY'
import getpass, hashlib, json, secrets
phrase = getpass.getpass('Nieuwe oefenwachtzin: ')
if not phrase or len(phrase) > 1024:
    raise SystemExit('Gebruik een niet-lege wachtzin van maximaal 1024 tekens.')
salt = secrets.token_bytes(16)
verifier = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
print(json.dumps({'salt': salt.hex(), 'verifier': verifier.hex()}))
PY
```

Bewaar de verificatiewaarde alleen in het afgeschermde manifest en commit het aangepaste manifest niet. Stel in elke terminal `solution` en `copy` in op de paden naar de gekopieerde bestanden `publications.json` en `publication-copy.json`. Stel `PUBLICATIONS_LANG=nl` in voor Nederlandse meldingen. Bevestig elke wijziging met `BEVESTIG` (`CONFIRM` in het Engels) en voer de oefenwachtzin in; deze verschijnt niet op het scherm.

```sh
# Auteur (Workshop)
python3 publications.py "$solution" draft practice --channel notice-board --copy "$copy"
python3 publications.py "$solution" submit practice --revision 1
# Beoordelaar, een ander account
python3 publications.py "$solution" show practice
python3 publications.py "$solution" approve practice --revision 2
# Planner: stel due in op een toekomstig UTC-tijdstip, bijvoorbeeld 2030-01-01T11:00:00Z
python3 publications.py "$solution" schedule practice --revision 3 --at "$due"
# Publiceerder: voer uit op of na due; te vroeg aanbieden wordt geweigerd
python3 publications.py "$solution" dispatch practice --revision 4
python3 publications.py "$solution" show practice
```

Library gebruikt `catalog-board`. Alleen de auteur kan een concept bewerken of indienen. Gebruik `edit ID --revision N --copy BESTAND` voordat je het concept indient. Bij de beoordeling zijn beide vertalingen te zien. Een afwijzing beëindigt het proces voor die ID. Bij een verouderde revisie of een wijziging tijdens het bevestigen zijn `show` en een nieuwe bevestiging nodig. Gebruik `JJJJ-MM-DDTUU:MM:SSZ` voor het tijdstip; dit moet nog in de toekomst liggen wanneer de planning wordt vastgelegd.

## Grens naar de aanbieder en vastgelegde uitkomsten

Elk manifest gebruikt het [toegangscontract versie 1](audit-log.nl.md#contract-voor-de-auditbouwsteen-versie-1), `mode: synthetic-test-only`, een unieke `scope`, een `journal` in de oplossingsmap en benoemde `channels`. Alleen `provider: local-test` is toegestaan. `behavior: accept` legt een lokaal ontvangstbewijs vast; gebruik bij Workshop `closed-board` (`refuse`) en `offline-board` (`fail`) om een weigering en fout te oefenen. Beide uitkomsten beëindigen het proces voor die ID, zonder ontvangstbewijs. Lezers met toegang tot de oplossing kunnen `list` en `show` gebruiken. Er is geen ondersteuning voor inloggegevens van een aanbieder, externe eindpunten of verzending buiten de oplossing.

De lokale aanbieder wijzigt niets buiten het journaal. Onder één slot controleert het proces de revisie, het geplande tijdstip, een eerdere aanbieding en of dezelfde tweetalige tekst al op dat kanaal is gepubliceerd. Vervolgens legt het de uitkomst vast. Het lokale ontvangstbewijs verwijst naar de beoordeelde tekst in hetzelfde journaal. Het journaal moet bestaan, dezelfde `scope` hebben en afgeschermd blijven. Een ontbrekend of ongeldig journaal blokkeert wijzigingen in plaats van opnieuw te beginnen. Gebruik alleen fictieve inhoud: het journaal bewaart beide vertalingen en de handelingen, niet de inloggegevens van beheerders.

Exitcode `0` betekent geslaagd; `1` betekent geweigerd, mislukt, niet beschikbaar of niet vastgelegd; `2` betekent ongeldige argumenten, tekst of configuratie. Voer de fictieve beheertests uit met `python3 -m unittest discover -s tests -p test_publications.py -v`.

Voor het acceptatiepad van de hele groep en de bestemming van elke vastgelegde communicatie- en moderatiehandeling, zie [het groepsverslag communicatie en moderatie](communication-family.nl.md).
